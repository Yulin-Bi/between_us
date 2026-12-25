-- Opt-in, evidence, invalidation and erasure, all in one rollback-only fixture.
do $access$
declare
  owner uuid:=gen_random_uuid();
  peer uuid:=gen_random_uuid();
  space uuid:=gen_random_uuid();
  other uuid:=gen_random_uuid();
  req uuid;
  ticket uuid;
  msg uuid;
  aid uuid;
  result jsonb;
  mid uuid;
  prior uuid;
  quote_text text;
  body text;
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
  insert into public.relationships(id,created_by,name,type)
    values(space,owner,'first','friend'),(other,owner,'second','friend');
  insert into public.relationship_members(relationship_id,user_id)
    values(space,owner),(space,peer),(other,owner);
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
      or private.chat_memory_allowed(mid,owner,other) or private.chat_memory_allowed(mid,peer,space)
      or private.portrait_in_scope(mid,owner,space,'personal_chat')
      or private.portrait_in_scope(mid,owner,null,'memo_review')
      or exists(select from private.portrait_changes where owner_id=owner)
      or exists(select from private.vector_changes where memory_id=mid)
      or public.vector_ledger_page(100,null,owner)::text like '%'||mid::text||'%'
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
    then raise exception 'retired memory or history still usable at %',i;end if;
  end loop;
end $access$;
