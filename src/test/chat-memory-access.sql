-- Opt-in, evidence, invalidation and erasure, all in one rollback-only fixture.
do $access$
declare
  owner uuid:=gen_random_uuid();
  peer uuid:=gen_random_uuid();
  space uuid:=gen_random_uuid();
  other uuid:=gen_random_uuid();
  comp uuid:=gen_random_uuid();
  comp_req uuid;
  comp_ticket uuid;
  comp_res jsonb;
  comp_msg uuid;
  comp_mid uuid;
  req uuid;
  ticket uuid;
  msg uuid;
  aid uuid;
  result jsonb;
  mid uuid;
  prior uuid;
  quote_text text;
  body text;
  vec_exists boolean;
  chk_req uuid;
  chk_tok uuid;
  chk_ctx jsonb;
  ep_req uuid;
  ep_tok uuid;
  ep_res jsonb;
  ep_comp_res jsonb;
  cand_batch jsonb;
  derived_id uuid;
  endpoint regprocedure:='public.set_chat_memory_access(uuid,boolean,bigint)'::regprocedure;
  writer regprocedure:='private.record_chat_memory(uuid,uuid,uuid,text)'::regprocedure;
begin
  if not has_function_privilege('authenticated',endpoint,'execute')
    or has_function_privilege('anon',endpoint,'execute')
    or has_function_privilege('service_role',endpoint,'execute')
    or has_function_privilege('authenticated',writer,'execute')
    or has_function_privilege('service_role',writer,'execute')
    or has_table_privilege('authenticated','private.chat_memory_settings','select')
    or has_table_privilege('authenticated','private.chat_memory_keys','select')
  then raise exception 'invalid chat permissions';end if;
  insert into auth.users(id) values(owner),(peer);
  insert into public.relationships(id,created_by,name,type,is_companion)
    values(space,owner,'first','friend',false),(other,owner,'second','friend',false),(comp,owner,'solo','custom',true);
  insert into public.relationship_members(relationship_id,user_id)
    values(space,owner),(space,peer),(other,owner),(comp,owner);
  perform set_config('request.jwt.claim.sub',owner::text,true);
  if public.chat_memory_access()<>'{"enabled":true,"version":1}'::jsonb then raise exception 'expected default on';end if;
  begin
    perform public.set_chat_memory_access(peer,false,1);
    raise exception 'cross account grant';
  exception when others then if sqlerrm<>'FORBIDDEN' then raise;end if;end;
  -- Explicitly opt out first to test pre-re-enable timestamp fence in i=0.
  if public.set_chat_memory_access(owner,false,1)<>'{"enabled":false,"version":2}'::jsonb then
    raise exception 'opt-out failed';
  end if;

  for i in 0..7 loop
    quote_text:='每周末去社区教室练习第 '||i||' 课';
    body:='好的，就选第 '||i||' 课';
    req:=gen_random_uuid();
    ticket:=(public.begin_chat_request(req,space,null,body)->>'token')::uuid;
    result:=public.finish_chat_request(owner,req,ticket,body,'收到。',null);
    aid:=(result->>'assistantMessageId')::uuid;
    select id into strict msg from public.agent_messages
      where thread_id=(result->>'threadId')::uuid and role='user';
    if i=0 then
      if public.set_chat_memory_access(owner,true,2)<>'{"enabled":true,"version":3}'::jsonb then
        raise exception 'grant not re-enabled';
      end if;
      begin
        perform private.record_chat_memory(owner,space,msg,quote_text);
        raise exception 'pre-grant message admitted';
      exception when others then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
      continue;
    end if;
    begin
      perform private.record_chat_memory(owner,space,aid,'收到。');
      raise exception 'assistant saved as user';
    exception when others then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
    begin
      perform private.record_chat_memory(owner,space,msg,'a');
      raise exception 'too-short content accepted';
    exception when others then if sqlerrm<>'FORBIDDEN' then raise;end if;end;
    mid:=private.record_chat_memory(owner,space,msg,quote_text);
    begin
      perform private.record_chat_memory(owner,space,msg,'同消息二次写入 '||i);
      raise exception 'duplicate source message accepted';
    exception when others then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
    if not private.memory_unit_valid(mid) or not private.chat_memory_allowed(mid,owner,space)
      or private.chat_memory_allowed(mid,owner,other) or private.chat_memory_allowed(mid,owner,comp)
      or private.chat_memory_allowed(mid,peer,space)
      or private.portrait_in_scope(mid,owner,space,'personal_chat')
      or private.portrait_in_scope(mid,owner,null,'memo_review')
      or exists(select from private.portrait_changes where owner_id=owner)
      or not exists(select from private.vector_changes where memory_id=mid)
      or public.vector_ledger_page(100,null,owner)::text not like '%'||mid::text||'%'
      or not private.chat_memory_duplicate(owner,space,' '||quote_text||' ')
      or private.chat_memory_duplicate(owner,other,quote_text)
    then raise exception 'broken scope or queue';end if;
    if (public.personal_portraits(false,null,null,mid)#>>'{memories,0,content}') is distinct from quote_text
      or (public.personal_portraits(false,null,null,mid)#>>'{memories,0,chat_space}') is distinct from 'first'
      or private.personal_portrait_count(owner)<>1
      or (public.get_memory_sources(mid)#>>'{0,content}') is distinct from body
      or not (public.export_personal_memory_page()->'memories' @> jsonb_build_array(jsonb_build_object('id',mid)))
    then raise exception 'missing portrait, source or export';end if;
    perform set_config('request.jwt.claim.sub',peer::text,true);
    if (public.personal_portraits(false,null,null,mid)->'memories')<>'[]'::jsonb
      or public.export_personal_memory_page()::text like '%'||mid::text||'%'
    then raise exception 'peer read private chat memory';end if;
    begin
      perform public.get_memory_sources(mid);
      raise exception 'peer read evidence';
    exception when others then if sqlerrm<>'FORBIDDEN' then raise;end if;end;
    perform set_config('request.jwt.claim.sub',owner::text,true);

    if i=1 then
      perform private.retire_chat_memory(owner,mid,1,false);
      if not exists(
           select from private.memory_units
            where id=mid and lifecycle_state='superseded' and operation='SUPERSEDE' and valid_until is not null
         )
        or (public.personal_portraits(true,null,null,mid)->'memories')<>'[]'::jsonb
        or not private.chat_memory_duplicate(owner,space,quote_text) then raise exception 'supersede lost';end if;
      begin
        perform public.manage_memory(mid,'restore');
        raise exception 'superseded memory restored';
      exception when others then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
      prior:=mid;
    elsif i=2 then
      perform public.manage_memory(mid,'forget');
      perform public.purge_memory_batch(10);
      if not private.chat_memory_duplicate(owner,space,quote_text) then raise exception 'purge reset suppression';end if;
    elsif i=3 then
      delete from public.agent_threads where id=(result->>'threadId')::uuid;
    elsif i=4 then
      update public.agent_messages set content='已更新' where id=msg;
    elsif i=5 then
      result:=public.set_chat_memory_access(owner,false,3);
      if result<>'{"enabled":false,"version":4}'::jsonb
        or exists(select from private.memory_units where id in (mid,prior))
        or exists(select from private.chat_memory_keys where owner_id=owner)
        or not exists(select from public.agent_messages where id=msg and content=body)
      then raise exception 'closing did not clear memories selectively';end if;
      begin
        perform public.set_chat_memory_access(owner,true,3);
        raise exception 'stale client re-enabled chat memory';
      exception when others then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
      perform public.set_chat_memory_access(owner,true,4);
      if private.memory_unit_valid(prior) then raise exception 'archive revived';end if;
    elsif i=6 then
      insert into public.deletion_requests(user_id) values(owner);
      if private.memory_unit_valid(mid) then raise exception 'deletion grace leaked';end if;
      delete from public.deletion_requests where user_id=owner;
      if not private.memory_unit_valid(mid) then raise exception 'grace withdrawal lost record';end if;
      perform private.erase_private_data();
      if exists(select from private.chat_memory_keys where owner_id=owner)
        or exists(select from private.chat_memory_settings where owner_id=owner and enabled)
        or exists(select from private.source_revisions where owner_id=owner and source_table='agent_messages')
      then raise exception 'erase left private data';end if;
      perform public.set_chat_memory_access(owner,true,(public.chat_memory_access()->>'version')::bigint);
    else
      insert into public.deletion_requests(user_id,scheduled_at) values(owner,now()-interval '1 day');
      perform public.execute_account_deletion(owner);
      if exists(select from private.chat_memory_settings where owner_id=owner)
        or exists(select from private.chat_memory_keys where owner_id=owner)
        or exists(select from private.source_revisions where owner_id=owner and source_table='agent_messages')
        or exists(select from private.memory_units where owner_id=owner)
      then raise exception 'account deletion left chat data';end if;
    end if;
    if private.memory_unit_valid(mid) or private.chat_memory_allowed(mid,owner,space)
      or exists(select from private.context_artifacts where artifact_kind='agent_message'
          and artifact_id in (aid,msg) and context_allowed)
      or (i<>7 and public.export_personal_memory_page()::text like '%'||mid::text||'%')
      or (i<>7 and public.vector_ledger_page(100,null,owner)::text like '%'||mid::text||'%')
    then raise exception 'retired memory or history still usable at %',i;end if;
    if i=1 then
      -- 2A layered scope check: solo companion-space chat memory is readable by owner across spaces, never by peer.
      comp_req:=gen_random_uuid();
      comp_ticket:=(public.begin_chat_request(comp_req,comp,null,'我平时爱喝纯茶，不爱喝奶茶。')->>'token')::uuid;
      comp_res:=public.finish_chat_request(owner,comp_req,comp_ticket,'我平时爱喝纯茶，不爱喝奶茶。','记住了。',null);
      select id into strict comp_msg from public.agent_messages
        where thread_id=(comp_res->>'threadId')::uuid and role='user';
      comp_mid:=private.record_chat_memory(owner,comp,comp_msg,'我爱喝纯茶，不爱喝奶茶。');
      if not private.chat_memory_allowed(comp_mid,owner,comp)
        or not private.chat_memory_allowed(comp_mid,owner,space)
        or not private.chat_memory_allowed(comp_mid,owner,other)
        or not private.chat_memory_allowed(comp_mid,owner,null)
        or private.chat_memory_allowed(comp_mid,peer,space)
        or private.chat_memory_allowed(comp_mid,peer,comp)
      then raise exception 'broken 2A companion layered scope';end if;
      -- 0191 check: chat_request_context exposes is_companion accurately for solo vs couple spaces.
      chk_req:=gen_random_uuid();
      chk_tok:=(public.begin_chat_request(chk_req,comp,null,'检查陪伴空间标记')->>'token')::uuid;
      chk_ctx:=public.chat_request_context(owner,chk_req,chk_tok);
      if (chk_ctx->>'is_companion')::boolean is distinct from true then
        raise exception 'chat_request_context missing is_companion=true on companion space';
      end if;
      perform public.finish_chat_request(owner,chk_req,chk_tok,'检查陪伴空间标记','好。',null);
      chk_req:=gen_random_uuid();
      chk_tok:=(public.begin_chat_request(chk_req,space,null,'检查双人空间标记')->>'token')::uuid;
      chk_ctx:=public.chat_request_context(owner,chk_req,chk_tok);
      if (chk_ctx->>'is_companion')::boolean is distinct from false then
        raise exception 'chat_request_context missing is_companion=false on two-person space';
      end if;
      perform public.finish_chat_request(owner,chk_req,chk_tok,'检查双人空间标记','好。',null);
      -- 0191 2A consolidation privacy & revocation edge check (rolled back via savepoint so i=2..7 stay untouched).
      begin
        perform public.set_memory_consent('source_memory',true,null,array['personal_items','private_notes'],now()-interval '1 day');
        insert into public.personal_items(owner_id,kind,content) values
          (owner,'memo','每天早上七点起床后会先喝一杯温开水'),
          (owner,'memo','中午饭后习惯在小区里散步十五分钟'),
          (owner,'memo','晚上十点后尽量不看工作消息放松休息');
        -- Couple-space episodic chat memory MUST NOT enter a global memo consolidation batch.
        ep_req:=gen_random_uuid();
        ep_tok:=(public.begin_chat_request(ep_req,space,null,'最近双人空间在规划周末去郊外露营')->>'token')::uuid;
        ep_res:=public.finish_chat_request(owner,ep_req,ep_tok,'最近双人空间在规划周末去郊外露营','记住了。',
          jsonb_build_object('memoryAction',jsonb_build_object(
            'op','remember','content','双人空间最近计划周末郊外露营','horizon','recent','grantVersion',3)));
        -- Solo companion-space episodic chat memory MAY enter a global memo consolidation batch.
        ep_req:=gen_random_uuid();
        ep_tok:=(public.begin_chat_request(ep_req,comp,null,'最近睡前都在听雨声白噪音助眠')->>'token')::uuid;
        ep_comp_res:=public.finish_chat_request(owner,ep_req,ep_tok,'最近睡前都在听雨声白噪音助眠','记住了。',
          jsonb_build_object('memoryAction',jsonb_build_object(
            'op','remember','content','我最近睡前喜欢听雨声白噪音助眠','horizon','recent','grantVersion',3)));
        select item into cand_batch
          from jsonb_array_elements(public.list_cross_source_candidates(72,15,3,20,6)) item
         where item->>'user_id' = owner::text;
        if cand_batch is null
           or jsonb_array_length(cand_batch->'chat_messages') <> 1
           or cand_batch#>>'{chat_messages,0,content}' <> '我最近睡前喜欢听雨声白噪音助眠'
        then
          raise exception 'broken 2A global consolidation chat scope: %', cand_batch->'chat_messages';
        end if;
        if public.finish_cross_source_memory_batch(
             owner,
             jsonb_build_array(jsonb_build_object(
               'memory_type','preference',
               'content','睡前习惯听雨声白噪音来帮助入睡',
               'evidence',jsonb_build_array(jsonb_build_object(
                 'table','chat_memory',
                 'id',cand_batch#>>'{chat_messages,0,id}',
                 'quote','听雨声白噪音助眠'
               ))
             )),
             cand_batch->'source_refs',
             cand_batch->'existing_memory_refs',
             cand_batch->'checkpoint'
           ) <> 1
        then
          raise exception 'failed to promote companion episodic chat memory';
        end if;
        select id into strict derived_id from private.memory_units
         where owner_id=owner and content='睡前习惯听雨声白噪音来帮助入睡';
        if not exists(select 1 from private.memory_sources where memory_id=derived_id and source_table='agent_messages')
           or not private.memory_unit_valid(derived_id)
        then
          raise exception 'derived portrait missing agent_messages revocation edge';
        end if;
        delete from public.agent_threads where id=(ep_comp_res->>'threadId')::uuid;
        if private.memory_unit_valid(derived_id) then
          raise exception 'deleting chat thread did not invalidate derived portrait';
        end if;
        raise sqlstate 'Z0191';
      exception when sqlstate 'Z0191' then
        null;
      end;
      -- 1A maintenance check: recheck_vector_window() must never prune an active confirmed chat vector.
      if to_regclass('private.openjiuwen_memory_vectors') is not null then
        execute $v$
          insert into private.openjiuwen_memory_vectors(
            collection_name, doc_id, scope_id, user_id, unit_id, content, embedding, metadata
          ) values (
            'zhijian_semantic_memories',
            'ledger:' || $1::text,
            'personal:' || $2::text,
            $2::text,
            $1,
            '我爱喝纯茶，不爱喝奶茶。',
            array_fill(0.1::real, array[1024])::extensions.vector,
            jsonb_build_object('ledger_version', '1', 'content_hash', 'test')
          ) on conflict do nothing
        $v$ using comp_mid, owner;
        update private.worker_leases set cursor_id=null, cursor_doc=null where task='vector_cursor';
        perform public.recheck_vector_window();
        execute $v$
          select exists(
            select 1 from private.openjiuwen_memory_vectors
             where collection_name='zhijian_semantic_memories'
               and doc_id='ledger:' || $1::text
          )
        $v$ into vec_exists using comp_mid;
        if not vec_exists then
          raise exception 'recheck_vector_window pruned active confirmed chat memory vector';
        end if;
      end if;
      perform private.retire_chat_memory(owner,comp_mid,1,false);
      if to_regclass('private.openjiuwen_memory_vectors') is not null then
        execute $v$
          select exists(
            select 1 from private.openjiuwen_memory_vectors
             where collection_name='zhijian_semantic_memories'
               and doc_id='ledger:' || $1::text
          )
        $v$ into vec_exists using comp_mid;
        if vec_exists then
          raise exception 'retire_chat_memory did not purge chat memory vector synchronously';
        end if;
      end if;
    end if;
  end loop;
end $access$;
