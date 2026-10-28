-- P2 request IDs are owner-scoped idempotency keys, never access credentials.
begin;
create table private.chat_requests (
 owner_id uuid not null references auth.users on delete cascade, request_id uuid not null,
 relationship_id uuid not null references public.relationships on delete cascade, input_thread uuid,
 input_hash text, status text not null default 'running' check(status in ('running','completed','failed','cancelled')),
 mode text not null check(mode in ('stream','buffered')), token uuid, lease_until timestamptz not null,
 snapshot_id uuid references private.chat_input_snapshots on delete set null,
 result_thread uuid references public.agent_threads on delete set null deferrable initially deferred,
 result_user uuid references public.agent_messages on delete set null deferrable initially deferred,
 result_assistant uuid references public.agent_messages on delete set null deferrable initially deferred,
 error_code text, created_at timestamptz not null default clock_timestamp(), primary key(owner_id,request_id)
);
alter table private.chat_requests enable row level security;
revoke all on private.chat_requests from public,anon,authenticated,service_role;
create function private.context_uses_memory(p_kind text,p_id uuid) returns boolean
language sql security definer set search_path='' stable as $$
 with recursive ancestors(kind,id) as (
  select p_kind,p_id union
  select d.dependency_table,d.dependency_id from private.context_dependencies d
  join ancestors a on a.kind=d.artifact_kind and a.id=d.artifact_id where d.dependency_kind='artifact'
 ) select exists(select 1 from ancestors a join private.context_dependencies d
  on d.artifact_kind=a.kind and d.artifact_id=a.id where d.dependency_kind='memory');
$$;
create function public.legacy_chat_context_history(p_relationship uuid,p_thread uuid default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare result jsonb; sid uuid; ids uuid[]; messages jsonb;
begin
 perform private.lock_ai_state();
 result:=public.chat_context_history(p_relationship,p_thread);sid:=(result->>'snapshot_id')::uuid;
 -- Older streaming clients cannot negotiate buffered memory delivery. Exclude
 -- memory-derived history (including descendants), not just direct preferences.
 select coalesce(array_agg(mid),'{}') into ids from private.chat_input_snapshots s cross join unnest(s.history_ids) mid
 where s.id=sid and not private.context_uses_memory('agent_message',mid);
 update private.chat_input_snapshots set history_ids=ids where id=sid;
 select coalesce(jsonb_agg(jsonb_build_object('id',id,'role',role,'content',content) order by created_at,id),'[]') into messages
 from public.agent_messages where id=any(ids);
 return jsonb_build_object('snapshot_id',sid,'messages',messages);
end $$;
create function private.chat_input_hash(p_relationship uuid,p_thread uuid,p_message text) returns text
language sql immutable set search_path='' as $$
 select encode(sha256(convert_to(jsonb_build_array(p_relationship,p_thread,p_message)::text,'UTF8')),'hex');
$$;
create function private.chat_request_result(p_owner uuid,p_request uuid) returns jsonb
language plpgsql security definer set search_path='' stable as $$
declare r private.chat_requests; answer text; message text;
begin
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request;
 if not found then return jsonb_build_object('status','missing'); end if;
 if r.status='completed' then
  select content into answer from public.agent_messages where id=r.result_assistant and owner_id=p_owner and relationship_id=r.relationship_id and role='assistant';
  select content into message from public.agent_messages where id=r.result_user and owner_id=p_owner and relationship_id=r.relationship_id and role='user';
  if answer is null or message is null or r.result_thread is null then return jsonb_build_object('status','unavailable','mode',r.mode); end if;
  return jsonb_build_object('status','completed','mode',r.mode,'threadId',r.result_thread,'answer',answer,'message',message,
   'userMessageId',r.result_user,'assistantMessageId',r.result_assistant);
 end if;
 return jsonb_build_object('status',r.status,'mode',r.mode,'code',r.error_code);
end $$;
create function public.chat_request_status(p_request uuid,p_relationship uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();
 if uid is null or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id=uid)
  or exists(select 1 from private.chat_requests where owner_id=uid and request_id=p_request and relationship_id<>p_relationship) then raise exception 'FORBIDDEN'; end if;
 update private.chat_requests set status='failed',token=null,error_code='REQUEST_EXPIRED'
 where owner_id=uid and request_id=p_request and status='running' and lease_until<=clock_timestamp();
 return private.chat_request_result(uid,p_request);
end $$;
create function public.begin_chat_request(p_request uuid,p_relationship uuid,p_thread uuid,p_message text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); r private.chat_requests; history jsonb; memory jsonb; sid uuid; until_at timestamptz:=clock_timestamp()+interval '2 minutes';
begin
 perform private.lock_ai_state();
 if uid is null or p_request is null or p_message is null or length(btrim(p_message)) not between 1 and 2000
  or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 select * into r from private.chat_requests where owner_id=uid and request_id=p_request;
 if found then
  if r.relationship_id<>p_relationship or (r.input_hash is not null and
   (r.input_thread is distinct from p_thread or r.input_hash<>private.chat_input_hash(p_relationship,p_thread,p_message))) then raise exception 'REQUEST_MISMATCH'; end if;
  return public.chat_request_status(p_request,p_relationship)||jsonb_build_object('claimed',false);
 end if;
 history:=public.chat_context_history(p_relationship,p_thread); sid:=(history->>'snapshot_id')::uuid;
 memory:=private.capture_personal_memory(uid,p_relationship,'personal_chat',until_at);
 update private.chat_input_snapshots set memory_snapshot=(memory->>'snapshot_id')::uuid,expires_at=until_at where id=sid;
 -- Charge exactly once in the same transaction as the first claim. Replays never charge.
 perform private.charge_ai();
 insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,mode,token,lease_until,snapshot_id)
 values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
  case when jsonb_array_length(memory->'memories')>0 then 'buffered' else 'stream' end,gen_random_uuid(),until_at,sid) returning * into r;
 return jsonb_build_object('status','running','claimed',true,'mode',r.mode,'token',r.token);
end $$;
create function public.chat_request_context(p_owner uuid,p_request uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; history jsonb; memories jsonb;
begin
 perform private.lock_ai_state();
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request and token=p_token and status='running' and lease_until>clock_timestamp();
 if not found then raise exception 'FORBIDDEN'; end if;
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 if not found or s.expires_at<=clock_timestamp() or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=p_owner),0)
  or not exists(select 1 from private.membership_epochs where relationship_id=r.relationship_id and epoch=s.membership_epoch)
  or exists(select 1 from public.deletion_requests where user_id=p_owner)
  or not exists(select 1 from public.relationships rel join public.relationship_members m on m.relationship_id=rel.id where rel.id=r.relationship_id and rel.status='active' and m.user_id=p_owner)
  or private.memory_context_valid(s.memory_snapshot,p_owner) is not true
  or exists(select 1 from unnest(s.history_ids) mid where not exists(select 1 from public.agent_messages where id=mid and owner_id=p_owner
   and private.context_allowed('agent_message',mid,p_owner,'personal_chat'))) then raise exception 'STALE_CONTEXT'; end if;
 select coalesce(jsonb_agg(jsonb_build_object('role',role,'content',content) order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner;
 memories:='[]';
 if s.memory_snapshot is not null then
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'field',e.field,'content',m.content) order by e.field),'[]') into memories
  from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x
  join private.memory_units m on m.id=(x->>'id')::uuid
  join private.memory_sources src on src.memory_id=m.id and src.source_table='profile_entries'
  join private.profile_entries e on e.id=src.source_id where snap.id=s.memory_snapshot;
 end if;
 return jsonb_build_object('history',history,'confirmed_memories',memories,'mode',r.mode);
end $$;
create function public.finish_chat_request(p_owner uuid,p_request uuid,p_token uuid,p_message text,p_answer text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; tid uuid;
begin
 perform private.lock_ai_state();
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request for update;
 if not found or r.token is distinct from p_token then raise exception 'FORBIDDEN'; end if;
 if r.status='completed' then return private.chat_request_result(p_owner,p_request); end if;
 if r.status<>'running' or r.lease_until<=clock_timestamp() or r.input_hash<>private.chat_input_hash(r.relationship_id,r.input_thread,p_message) then raise exception 'STALE_CONTEXT'; end if;
 tid:=public.save_chat_with_context(r.snapshot_id,p_message,p_answer);
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 update private.chat_requests set status='completed',result_thread=tid,result_user=s.result_user,result_assistant=s.result_assistant where owner_id=p_owner and request_id=p_request;
 return private.chat_request_result(p_owner,p_request);
end $$;
create function public.fail_chat_request(p_owner uuid,p_request uuid,p_token uuid,p_code text) returns void
language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 update private.chat_requests set status=case when p_code='CANCELLED' then 'cancelled' else 'failed' end,token=null,
 error_code=case when p_code in ('CANCELLED','STALE_CONTEXT','MODEL_UNAVAILABLE','MODEL_NOT_CONFIGURED','RATE_LIMITED','FORBIDDEN') then p_code else 'MODEL_UNAVAILABLE' end
 where owner_id=p_owner and request_id=p_request and token=p_token and status='running';
end $$;
create function public.cancel_chat_request(p_request uuid,p_relationship uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 perform public.chat_request_status(p_request,p_relationship);
 -- A stop can arrive before the original POST/claim. Reserve a cancelled key so
 -- the late POST cannot start or charge. No message body/hash is needed here.
 insert into private.chat_requests(owner_id,request_id,relationship_id,status,mode,lease_until,error_code)
 values(auth.uid(),p_request,p_relationship,'cancelled','stream',clock_timestamp(),'CANCELLED')
 on conflict(owner_id,request_id) do nothing;
 update private.chat_requests set status='cancelled',token=null,error_code='CANCELLED'
 where owner_id=auth.uid() and request_id=p_request and relationship_id=p_relationship and status='running';
 return private.chat_request_result(auth.uid(),p_request);
end $$;
create function private.cancel_processing_chats() returns trigger language plpgsql security definer set search_path='' as $$
begin
 update private.chat_requests set status='cancelled',token=null,error_code='STALE_CONTEXT' where owner_id=new.user_id and status='running';
 return null;
end $$;
create trigger cancel_processing_chats after insert or update on private.processing_epochs for each row execute function private.cancel_processing_chats();
alter function public.execute_account_deletion(uuid) rename to execute_account_deletion_p1;
alter function public.execute_account_deletion_p1(uuid) set schema private;
create function public.execute_account_deletion(p_user uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state(); perform private.execute_account_deletion_p1(p_user);
 delete from private.chat_requests where owner_id=p_user;
 delete from private.memory_context_snapshots where owner_id=p_user;
end $$;
-- Minimum ID/hash tombstones survive erasure/retry; result bodies live only in the
-- existing message tables and vanish with their normal deletion. Never reuse an ID.
revoke all on function private.chat_input_hash(uuid,uuid,text),private.chat_request_result(uuid,uuid),private.cancel_processing_chats(),private.execute_account_deletion_p1(uuid),private.context_uses_memory(text,uuid)
 from public,anon,authenticated,service_role;
revoke all on function public.begin_chat_request(uuid,uuid,uuid,text),public.chat_request_status(uuid,uuid),public.cancel_chat_request(uuid,uuid),public.legacy_chat_context_history(uuid,uuid) from public,anon,service_role;
grant execute on function public.begin_chat_request(uuid,uuid,uuid,text),public.chat_request_status(uuid,uuid),public.cancel_chat_request(uuid,uuid),public.legacy_chat_context_history(uuid,uuid) to authenticated;
revoke all on function public.chat_request_context(uuid,uuid,uuid),public.finish_chat_request(uuid,uuid,uuid,text,text),public.fail_chat_request(uuid,uuid,uuid,text),public.execute_account_deletion(uuid)
 from public,anon,authenticated;
grant execute on function public.chat_request_context(uuid,uuid,uuid),public.finish_chat_request(uuid,uuid,uuid,text,text),public.fail_chat_request(uuid,uuid,uuid,text),public.execute_account_deletion(uuid) to service_role;
-- Keep the checked legacy save RPC service-only for already installed clients.
-- That path uses legacy_chat_context_history without memory-derived history.
commit;
