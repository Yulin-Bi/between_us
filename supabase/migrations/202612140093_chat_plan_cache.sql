-- Use reusable SPI plans for the repeated recursive and snapshot checks.
-- Keep owner locks, source validity, expiry and membership checks unchanged.
begin;
set local lock_timeout='3s';
create or replace function private.chat_edges(k text, aid uuid)
returns setof private.context_dependencies rows 12
language plpgsql stable security definer set search_path='' as $$
begin
 return query select * from private.context_dependencies where artifact_kind=k and artifact_id=aid;
end
$$;
revoke all on function private.chat_edges(text,uuid) from public,anon,authenticated,service_role;
create or replace function private.chat_history_valid(p_ids uuid[],p_owner uuid,p_rel uuid) returns boolean
language plpgsql stable security definer set search_path='' as $$
begin
 if coalesce(cardinality(p_ids),0)=0 then return true; end if;
 return (
 with recursive roots as (
   select x.id,m.id as found,c.artifact_id,c.context_allowed,c.legacy_scene
   from unnest(p_ids) x(id)
   left join public.agent_messages m on m.id=x.id and m.owner_id=p_owner and m.relationship_id=p_rel
   left join private.context_artifacts c on c.artifact_kind='agent_message' and c.artifact_id=x.id
 ), edges(kind,tbl,id,ver) as (
   select d.dependency_kind,d.dependency_table,d.dependency_id,d.dependency_version
   from roots r cross join lateral private.chat_edges('agent_message',r.artifact_id) d
   union
   select d.dependency_kind,d.dependency_table,d.dependency_id,d.dependency_version
   from edges e cross join lateral private.chat_edges(e.tbl,e.id) d where e.kind='artifact'
 )
 select not exists(select from roots r where r.found is null or context_allowed is false
  or exists(select from private.legacy_context_blocks b where b.owner_id=p_owner
   and b.scene=case when r.artifact_id is null then 'personal_chat' else r.legacy_scene end))
 and not exists(select from edges e where
  (e.kind='source' and not exists(select from private.source_revisions v where v.source_table=e.tbl and v.source_id=e.id and v.revision=e.ver and not v.deleted offset 0))
  or (e.kind='memory' and not exists(select from private.memory_units m where m.id=e.id and m.version=e.ver and private.memory_unit_valid(m.id) offset 0))
  or (e.kind='artifact' and not exists(select from private.context_artifacts c where c.artifact_kind=e.tbl and c.artifact_id=e.id and c.context_allowed
   and not exists(select from private.legacy_context_blocks b where b.owner_id=c.owner_id and b.scene=c.legacy_scene) offset 0))));
end $$;
create or replace function private.memory_context_valid(p_snapshot uuid,p_owner uuid) returns boolean language plpgsql security definer set search_path='' stable as $$
begin
 if p_snapshot is null then return true; end if;
 return exists(select 1 from private.memory_context_snapshots s where id=p_snapshot and owner_id=p_owner and expires_at>clock_timestamp()
  and not exists(select 1 from public.deletion_requests where user_id=p_owner)
  and not exists(select 1 from jsonb_array_elements(s.items) x where not exists(select 1 from private.memory_units m where m.id=(x->>'id')::uuid and m.version=(x->>'version')::bigint and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id)
   and ((m.scope_type='personal' and m.owner_id=p_owner) or (m.scope_type='shared' and m.relationship_id=s.relationship_id and exists(select 1 from public.relationship_members where relationship_id=m.relationship_id and user_id=p_owner))))));
end $$;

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
 sid:=private.snapshot_chat_history(uid,p_relationship,p_thread);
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
 -- Charge exactly once in the same transaction as the first claim. Replays never charge.
 perform private.charge_ai();
 insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,mode,token,lease_until,snapshot_id)
 values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
  case when jsonb_array_length(memory->'memories')>0 then 'buffered' else 'stream' end,gen_random_uuid(),until_at,sid) returning * into r;
 return jsonb_build_object('status','running','claimed',true,'mode',r.mode,'token',r.token);
end $$;

create or replace function public.save_chat_with_context(p_snapshot uuid,p_user_text text,p_assistant_text text) returns uuid
language plpgsql security definer set search_path='' as $$
declare s private.chat_input_snapshots; tid uuid; u uuid:=gen_random_uuid(); a uuid:=gen_random_uuid(); t timestamptz:=clock_timestamp();
begin
 perform private.lock_chat_owner((select owner_id from private.chat_input_snapshots where id=p_snapshot));
 select * into s from private.chat_input_snapshots where id=p_snapshot for update;
 if not found then raise exception 'FORBIDDEN'; end if;
 if s.result_thread is not null then return s.result_thread; end if;
 if p_user_text is null or length(btrim(p_user_text)) not between 1 and 2000
  or p_assistant_text is null or length(btrim(p_assistant_text)) not between 1 and 8000 then raise exception 'INVALID_INPUT'; end if;
 if s.expires_at<=clock_timestamp() or exists(select 1 from public.deletion_requests where user_id=s.owner_id)
  or private.memory_context_valid(s.memory_snapshot,s.owner_id) is not true
  or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=s.owner_id),0)
  or not exists(select 1 from private.membership_epochs where relationship_id=s.relationship_id and epoch=s.membership_epoch)
  or not exists(select 1 from public.relationships r join public.relationship_members m on m.relationship_id=r.id
    where r.id=s.relationship_id and r.status='active' and m.user_id=s.owner_id)
  or private.chat_history_valid(s.history_ids,s.owner_id,s.relationship_id) is not true
 then raise exception 'STALE_CONTEXT'; end if;
 tid:=s.thread_id;
 if tid is null then insert into public.agent_threads(relationship_id,owner_id) values(s.relationship_id,s.owner_id) returning id into tid;
 elsif not exists(select 1 from public.agent_threads where id=tid and owner_id=s.owner_id and relationship_id=s.relationship_id) then raise exception 'FORBIDDEN'; end if;
 insert into public.agent_messages(id,thread_id,relationship_id,owner_id,role,content,created_at) values
  (u,tid,s.relationship_id,s.owner_id,'user',p_user_text,t),(a,tid,s.relationship_id,s.owner_id,'assistant',p_assistant_text,t+interval '1 microsecond');
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id,legacy_scene)
 select 'agent_message',id,s.owner_id,s.relationship_id,'personal_chat' from public.agent_messages where id=any(s.history_ids) on conflict do nothing;
 -- Both messages have no direct sources. Save the exact same parent set
 -- as record_context, using one write per table for the new pair.
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id)
 values ('agent_message',u,s.owner_id,s.relationship_id),('agent_message',a,s.owner_id,s.relationship_id)
 on conflict do nothing;
 insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
 select 'agent_message',a,'artifact','agent_message',parent from unnest(s.history_ids||array[u]) parent;
 if s.memory_snapshot is not null then
   perform private.attach_memory_context('agent_message',a,s.memory_snapshot);
 end if;
 update private.chat_input_snapshots set result_thread=tid,result_user=u,result_assistant=a where id=s.id;
 return tid;
end $$;

-- Only these single-request entry points use generic plans. Their keys are
-- unique, and the per-message dependency lookup is always an indexed point read.
alter function public.begin_chat_request(uuid,uuid,uuid,text) set plan_cache_mode=force_generic_plan;
alter function public.chat_request_context(uuid,uuid,uuid) set plan_cache_mode=force_generic_plan;
alter function public.finish_chat_request(uuid,uuid,uuid,text,text) set plan_cache_mode=force_generic_plan;
commit;
