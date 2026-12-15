begin;
set local lock_timeout='4s';

create or replace function public.begin_chat_request(p_request uuid,p_relationship uuid,p_thread uuid,p_message text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); r private.chat_requests; memory jsonb; sid uuid; until_at timestamptz:=clock_timestamp()+interval '2 minutes';
begin
 perform private.lock_chat_owner(uid);
 if uid is null or p_request is null or p_message is null or length(btrim(p_message)) not between 1 and 2000
  or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 select * into r from private.chat_requests where owner_id=uid and request_id=p_request;
 if found then
  if r.relationship_id<>p_relationship or (r.input_hash is not null and
   (r.input_thread is distinct from p_thread or r.input_hash<>private.chat_input_hash(p_relationship,p_thread,p_message))) then raise exception 'REQUEST_MISMATCH'; end if;
  return public.chat_request_status(p_request,p_relationship)||jsonb_build_object('claimed',false);
 end if;
 -- Do not start another turn from the same tail, even on a second device.
 -- Expired or revoked inputs cannot commit, so release them on contention.
 if p_thread is not null then
   for r in select * from private.chat_requests where owner_id=uid and relationship_id=p_relationship
    and input_thread=p_thread and status='running' and lease_until>clock_timestamp()
   loop
     begin
       perform private.checked_chat_input(uid,r.request_id,r.token);
     exception when raise_exception then
       if sqlerrm not in ('STALE_CONTEXT','FORBIDDEN') then raise; end if;
       update private.chat_requests set status='cancelled',token=null,error_code='STALE_CONTEXT'
         where owner_id=uid and request_id=r.request_id and status='running';
       continue;
     end;
     insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,
       status,mode,lease_until,error_code)
     values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
       'failed','stream',clock_timestamp(),'THREAD_BUSY');
     return private.chat_request_result(uid,p_request)||jsonb_build_object('claimed',false);
   end loop;
 end if;
 -- A larger transport window is reserved for explicit requests to review the full thread.
 sid:=private.snapshot_chat_history(uid,p_relationship,p_thread,
   p_message ~* '((整个|全部|所有|完整|整段|所有的|全部的)(聊天|对话|记录|历史|谈话|过程|会话)|从头(到尾|回顾|总结|梳理|说起)|最开始|最早|最初|一直以来|(entire|whole) (thread|conversation|chat|history)|from the (start|beginning))');
 -- An empty ledger cannot contribute any context. Check indexed metadata
 -- before running the profile, source and shared-consent projections.
 if exists(select from private.memory_units m where m.owner_id=uid and m.scope_type='personal'
    and m.confirmation_state='confirmed' and m.lifecycle_state='active')
    or exists(select from private.memory_units m where m.relationship_id=p_relationship and m.scope_type='shared'
    and m.confirmation_state='confirmed' and m.lifecycle_state='active') then
   memory:=private.capture_personal_memory(uid,p_relationship,'personal_chat',until_at);
 else
   memory:=jsonb_build_object('snapshot_id',null,'memories','[]'::jsonb);
 end if;
 update private.chat_input_snapshots set memory_snapshot=(memory->>'snapshot_id')::uuid,expires_at=until_at where id=sid;
 -- Chat has bounded admission and leaves other features' AI allowance intact.
 insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,mode,token,lease_until,snapshot_id)
 values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
  case when jsonb_array_length(memory->'memories')>0 then 'buffered' else 'stream' end,gen_random_uuid(),until_at,sid) returning * into r;
 return jsonb_build_object('status','running','claimed',true,'mode',r.mode,'token',r.token);
end $$;
alter function public.begin_chat_request(uuid,uuid,uuid,text) set plan_cache_mode=force_generic_plan;

commit;
