-- Run inside the rollback-only PostgreSQL/PGlite test transaction.
create temp table tx_actors(owner_id uuid,peer_id uuid,rid uuid,other uuid);
insert into tx_actors values(gen_random_uuid(),gen_random_uuid(),gen_random_uuid(),gen_random_uuid());
insert into auth.users(id) select owner_id from tx_actors union all select peer_id from tx_actors;
insert into public.relationships(id,created_by,name,type)
 select rid,owner_id,'alpha','friend' from tx_actors union all select other,owner_id,'beta','friend' from tx_actors;
insert into public.relationship_members(relationship_id,user_id)
 select rid,owner_id from tx_actors union all select rid,peer_id from tx_actors union all select other,owner_id from tx_actors;

create function pg_temp.chat_setting(uid uuid,flag boolean) returns bigint language plpgsql as $$
declare v bigint;
begin
 perform set_config('request.jwt.claim.sub',uid::text,true);
 set local role authenticated;
 v:=(public.chat_memory_access()->>'version')::bigint;
 perform public.set_chat_memory_access(uid,flag,v);
 v:=(public.chat_memory_access()->>'version')::bigint;
 reset role;
 return v;
end $$;

create function pg_temp.chat_start(uid uuid,rid uuid,msg text,
 ctx jsonb default '{"personal":true,"history":true}'::jsonb,tid uuid default null)
returns jsonb language plpgsql as $$
declare request uuid:=gen_random_uuid(); claim jsonb;
begin
 perform set_config('request.jwt.claim.sub',uid::text,true);
 set local role authenticated;
 claim:=public.begin_chat_request(request,rid,tid,msg,ctx);
 reset role;
 if claim->>'token' is null then raise exception 'Test claim failed %',claim; end if;
 return claim||jsonb_build_object('owner',uid,'request',request,'message',msg,'rid',rid);
end $$;
create function pg_temp.chat_input(q jsonb) returns jsonb language plpgsql as $$
declare result jsonb;
begin
 set local role service_role;
 result:=public.chat_request_context((q->>'owner')::uuid,(q->>'request')::uuid,(q->>'token')::uuid);
 reset role;return result;
end $$;
create function pg_temp.chat_old(q jsonb,terms text[]) returns jsonb language plpgsql as $$
declare result jsonb;
begin
 set local role service_role;
 result:=public.find_chat_memory((q->>'owner')::uuid,(q->>'rid')::uuid,(q->>'request')::uuid,(q->>'token')::uuid,terms);
 reset role;return result;
end $$;
create function pg_temp.chat_commit(q jsonb,op text,content text,ver bigint,target jsonb default null,metadata jsonb default '{}')
returns jsonb language plpgsql as $$
declare result jsonb; act jsonb;
begin
 set local role service_role;
 act:=jsonb_build_object('op',op,'grantVersion',ver,'target',target->'id','version',target->'version');
 if content is not null then act:=act||jsonb_build_object('content',content); end if;
 result:=public.finish_chat_request((q->>'owner')::uuid,(q->>'request')::uuid,(q->>'token')::uuid,
   q->>'message','reply',metadata||jsonb_build_object('memoryAction',act));
 reset role;return result;
end $$;
create function pg_temp.chat_reject(q jsonb,op text,quote text,ver bigint,target jsonb default null) returns void language plpgsql as $$
declare saved integer;
begin
 select count(*) into saved from public.agent_messages where owner_id=(q->>'owner')::uuid;
 begin
   perform pg_temp.chat_commit(q,op,quote,ver,target);
   raise exception 'unexpected commit: %',op;
 exception when raise_exception then
   if sqlerrm not in ('INVALID_INPUT','STALE_CONTEXT','FORBIDDEN') then raise; end if;
 end;
 if saved<>(select count(*) from public.agent_messages where owner_id=(q->>'owner')::uuid)
   or not exists(select from private.chat_requests where request_id=(q->>'request')::uuid and status='running')
 then raise exception 'partial save'; end if;
end $$;

do $$
declare u tx_actors; v bigint; q jsonb; r jsonb; missed jsonb; delayed jsonb; mem jsonb; msg text:='旅行时我习惯选靠窗座位'; saved uuid;
begin
 select * into strict u from tx_actors;
 if has_function_privilege('authenticated','public.find_chat_memory(uuid,uuid,uuid,uuid,text[])','EXECUTE')
   or has_function_privilege('authenticated','public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb)','EXECUTE')
   or has_function_privilege('service_role','private.apply_chat_memory(private.chat_input_snapshots,text,jsonb)','EXECUTE')
 then raise exception 'action RPC permissions'; end if;
 -- Default-on: fresh accounts immediately receive grant version 1.
 q:=pg_temp.chat_start(u.owner_id,u.rid,msg);
 if (pg_temp.chat_input(q)->>'chat_memory_version')::bigint is distinct from 1 then raise exception 'expected default enabled version 1'; end if;
 -- Explicitly opting out must block chat memory on subsequent turns, and a later re-enable must not retroactively admit an opted-out turn.
 perform pg_temp.chat_setting(u.owner_id,false);
 missed:=pg_temp.chat_start(u.owner_id,u.rid,msg);
 if pg_temp.chat_input(missed)->>'chat_memory_version' is not null then raise exception 'still enabled after opt-out'; end if;
 v:=pg_temp.chat_setting(u.owner_id,true);
 perform pg_temp.chat_reject(missed,'remember',msg,v);
 q:=pg_temp.chat_start(u.owner_id,u.rid,msg,'{"shared":true}');
 if pg_temp.chat_input(q)->>'chat_memory_version' is not null then raise exception 'overrode turn scope'; end if;
 perform pg_temp.chat_reject(q,'remember',msg,v);
 q:=pg_temp.chat_start(u.owner_id,u.rid,msg);
 if q->>'mode'<>'stream' or (pg_temp.chat_input(q)->>'chat_memory_version')::bigint is distinct from v then
   raise exception 'missing consent version'; end if;
 perform pg_temp.chat_reject(q,'remember','x',v);
 perform pg_temp.chat_reject(q,'remember',E'含控制符\x07内容',v);
 perform pg_temp.chat_reject(q,'remember',msg,v+1);
 perform pg_temp.chat_reject(q,'unknown',msg,v);
 perform pg_temp.chat_reject(q,'update',msg,v);
 perform pg_temp.chat_reject(q,'forget',msg,v,jsonb_build_object('id',gen_random_uuid(),'version',1));
 r:=pg_temp.chat_commit(q,'remember',msg,v,null,'{"privacyAudit":{"passed":true}}');
 saved:=(r->>'assistantMessageId')::uuid;
 if r->>'status' is distinct from 'completed' or pg_temp.chat_commit(q,'remember',msg,v) is distinct from r
    or (select metadata from public.agent_messages where id=saved) is distinct from '{"privacyAudit":{"passed":true}}'::jsonb
 then raise exception 'failed replay or private data leak'; end if;
 q:=pg_temp.chat_start(u.owner_id,u.rid,msg);
 perform pg_temp.chat_commit(q,'remember',msg,v);
 delayed:=pg_temp.chat_start(u.owner_id,u.rid,'请忘掉这条');
 r:=pg_temp.chat_input(delayed);
 mem:=r->'confirmed_memories'->0;
 if jsonb_array_length(r->'confirmed_memories')<>1 or mem->>'field' is distinct from 'chat'
   or mem->>'content' is distinct from msg or mem->>'scope_type'<>'personal'
   or (mem->>'relationship_id')::uuid is distinct from u.rid or (mem->>'owner_id')::uuid is distinct from u.owner_id
 then raise exception 'missing, duplicate or wrongly scoped memory: %',mem; end if;
 if public.chat_recall_ledger(u.owner_id,u.rid)::text like '%'||msg||'%'
    or private.portrait_in_scope((mem->>'id')::uuid,u.owner_id,u.rid,'personal_chat')
 then raise exception 'disclosed through non-chat API'; end if;
 -- Under 0189 1A, owner+same-space vector ledger & standalone extend_chat_recall
 -- admit confirmed chat memories while strictly blocking peer and other-space access.
 if jsonb_array_length(public.extend_chat_recall(u.owner_id,u.rid,null,null,jsonb_build_array(mem)))<>1
    or public.extend_chat_recall(u.owner_id,u.rid,null,null,jsonb_build_array(mem))->0->>'id' is distinct from mem->>'id'
    or public.extend_chat_recall(u.peer_id,u.rid,null,null,jsonb_build_array(mem))<>'[]'::jsonb
    or public.extend_chat_recall(u.owner_id,u.other,null,null,jsonb_build_array(mem))<>'[]'::jsonb
    or public.vector_ledger_page(100,null,u.owner_id)::text not like '%' || (mem->>'id') || '%'
    or public.vector_ledger_page(100,null,u.peer_id)::text like '%' || (mem->>'id') || '%'
 then raise exception 'broken 0189 1A vector or extend_chat_recall scope'; end if;

 q:=pg_temp.chat_start(u.owner_id,u.other,'请忘掉这条');
 if pg_temp.chat_input(q)->'confirmed_memories'<>'[]'::jsonb then raise exception 'cross relationship'; end if;
 perform pg_temp.chat_reject(q,'forget',q->>'message',v,mem);
 perform pg_temp.chat_setting(u.peer_id,true);
 q:=pg_temp.chat_start(u.peer_id,u.rid,'请忘掉这条');
 if pg_temp.chat_input(q)->'confirmed_memories'<>'[]'::jsonb then raise exception 'cross account'; end if;
 perform pg_temp.chat_reject(q,'forget',q->>'message',(pg_temp.chat_input(q)->>'chat_memory_version')::bigint,mem);
 -- Multi-turn short reply ("过道") can update to a complete self-contained fact.
 q:=pg_temp.chat_start(u.owner_id,u.rid,'过道');
 perform pg_temp.chat_reject(q,'update','如今我在旅行时更喜欢过道座位',v,mem||'{"version":199}'::jsonb);
 r:=pg_temp.chat_commit(q,'update','如今我在旅行时更喜欢过道座位',v,mem,
     jsonb_build_object('recalledMemories',jsonb_build_array(jsonb_build_object('id',mem->'id'))));
 if r->>'status' is distinct from 'completed' or pg_temp.chat_commit(q,'update','如今我在旅行时更喜欢过道座位',v,mem) is distinct from r
    or (select metadata from public.agent_messages where id=(r->>'assistantMessageId')::uuid)
      is distinct from '{"recalledMemories":[]}'::jsonb
 then raise exception 'update could not complete cleanly'; end if;
 perform pg_temp.chat_reject(delayed,'forget',null,v,mem);
 q:=pg_temp.chat_start(u.owner_id,u.rid,'请忘掉这条');
 r:=pg_temp.chat_input(q);
 mem:=r->'confirmed_memories'->0;
 if jsonb_array_length(r->'confirmed_memories')<>1 or mem->>'content' is distinct from '如今我在旅行时更喜欢过道座位'
 then raise exception 'old/new conflict'; end if;
 perform pg_temp.chat_commit(q,'forget',null,v,mem);
 if public.vector_ledger_page(100,null,u.owner_id)::text like '%' || (mem->>'id') || '%'
    or public.extend_chat_recall(u.owner_id,u.rid,null,null,jsonb_build_array(mem))<>'[]'::jsonb
 then raise exception 'forgotten item remained in vector ledger or extend_chat_recall'; end if;
 q:=pg_temp.chat_start(u.owner_id,u.rid,mem->>'content');
 if pg_temp.chat_input(q)->'confirmed_memories'<>'[]'::jsonb then raise exception 'forgotten item returned'; end if;
 perform pg_temp.chat_reject(q,'remember',mem->>'content',v);
 q:=pg_temp.chat_start(u.owner_id,u.rid,'我喜欢热饮');
 perform pg_temp.chat_setting(u.owner_id,false);
 perform pg_temp.chat_setting(u.owner_id,true);
 perform pg_temp.chat_reject(q,'remember',q->>'message',v);
end $$;

do $$
declare u tx_actors; v bigint; q jsonb; mem jsonb; msg text:='我喜欢口琴'; t uuid; d uuid; f uuid; tid uuid; r jsonb;
begin
 select * into strict u from tx_actors;
 select version into v from private.chat_memory_settings where owner_id=u.owner_id;
 q:=pg_temp.chat_start(u.owner_id,u.rid,msg);
 t:=(pg_temp.chat_commit(q,'remember',msg,v)->>'threadId')::uuid;
 q:=pg_temp.chat_start(u.owner_id,u.rid,msg);
 d:=(pg_temp.chat_commit(q,'remember',msg,v)->>'threadId')::uuid;
 q:=pg_temp.chat_start(u.owner_id,u.rid,'请忘掉'||msg);
 mem:=pg_temp.chat_input(q)->'confirmed_memories'->0;
 f:=(pg_temp.chat_commit(q,'forget',msg,v,mem)->>'threadId')::uuid;
 if (select count(*) from public.agent_messages where thread_id in (t,d,f))<>6
 then raise exception 'forget removed the public transcript'; end if;
 foreach tid in array array[t,d,f] loop
   q:=pg_temp.chat_start(u.owner_id,u.rid,'继续聊天',null,tid);
   if pg_temp.chat_input(q)->'history' is distinct from '[]'::jsonb
     or pg_temp.chat_input(q)->'confirmed_memories' is distinct from '[]'::jsonb
   then raise exception 'forgotten value returned to model'; end if;
   set local role service_role;
   r:=public.finish_chat_request(u.owner_id,(q->>'request')::uuid,(q->>'token')::uuid,q->>'message','好的',null);
   reset role;
   q:=pg_temp.chat_start(u.owner_id,u.rid,'继续',tid=>tid);
   if (r->>'threadId')::uuid is distinct from tid or pg_temp.chat_input(q)->'history' is distinct from
      '[{"role":"user","content":"继续聊天"},{"role":"assistant","content":"好的"}]'::jsonb
   then raise exception 'thread did not recover'; end if;
 end loop;
end $$;

-- Exercise a complete late-hit round trip. Same-transaction timestamps may
-- tie, so identify an older record by absence from the first page, not age.
do $$
declare u tx_actors; v bigint; q jsonb; recent jsonb; extra jsonb; hit jsonb; results jsonb;
begin
 select * into strict u from tx_actors;
 select version into strict v from private.chat_memory_settings where owner_id=u.owner_id;
 for i in 1..39 loop
   q:=pg_temp.chat_start(u.owner_id,u.rid,'以前登山的集合地点是第'||i||'号营地');
   perform pg_temp.chat_commit(q,'remember',q->>'message',v);
 end loop;

 q:=pg_temp.chat_start(u.owner_id,u.rid,'请忘记我以前提过的一个集合地点');
 recent:=pg_temp.chat_input(q)->'confirmed_memories';
 if jsonb_array_length(recent) is distinct from 32 then raise exception 'bad first page'; end if;
 begin
   perform pg_temp.chat_old(q,array['登']);
   raise exception 'short query accepted';
 exception when raise_exception then if sqlerrm<>'INVALID_INPUT' then raise; end if; end;
 begin
   perform pg_temp.chat_old(q||jsonb_build_object('token',gen_random_uuid()),array['营地']);
   raise exception 'wrong lease accepted';
 exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise; end if; end;
 begin
   perform pg_temp.chat_old(q||jsonb_build_object('rid',u.other),array['营地']);
   raise exception 'wrong relationship accepted';
 exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise; end if; end;
 if pg_temp.chat_old(q,array['%地','__'])<>'[]'::jsonb then raise exception 'wildcard interpreted'; end if;
 select jsonb_build_object('id',m.id,'version',m.version) into strict hit
   from private.memory_units m where m.owner_id=u.owner_id and m.context_tag='chat'
     and m.lifecycle_state='active' and not recent @>jsonb_build_array(jsonb_build_object('id',m.id)) limit 1;
 perform pg_temp.chat_reject(q,'forget',q->>'message',v,hit);
 extra:=pg_temp.chat_old(q,array['聚会','集合地点','营地']);
 if jsonb_array_length(extra) is distinct from 6
    or exists(select from jsonb_array_elements(extra) x where x->>'field' is distinct from 'chat'
       or (x->>'owner_id')::uuid is distinct from u.owner_id or (x->>'relationship_id')::uuid is distinct from u.rid
       or recent @>jsonb_build_array(jsonb_build_object('id',x->'id')))
 then raise exception 'old hit was missing, duplicated or out of scope'; end if;
 results:=pg_temp.chat_input(q)->'confirmed_memories';
 if jsonb_array_length(results) is distinct from 38 or not results @> extra then raise exception 'missing dependencies'; end if;
 hit:=extra->0;
 perform pg_temp.chat_commit(q,'forget',q->>'message',v,hit);
 if private.memory_unit_valid((hit->>'id')::uuid) then raise exception 'old item still active'; end if;

 q:=pg_temp.chat_start(u.owner_id,u.rid,'帮我看看旧的记录');
 perform pg_temp.chat_setting(u.owner_id,false);
 begin
   perform pg_temp.chat_old(q,array['营地']);
   raise exception 'revoked lease accepted';
 exception when raise_exception then if sqlerrm not in ('STALE_CONTEXT','FORBIDDEN') then raise; end if; end;
end $$;
