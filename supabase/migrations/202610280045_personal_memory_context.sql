-- P2: only owner-confirmed questionnaire preferences enter personal services.
begin;
create table private.memory_context_snapshots (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users on delete cascade,
 relationship_id uuid references public.relationships on delete cascade,
 scene text not null check(scene in ('personal_chat','memo_review','emotion_review')),
 items jsonb not null, expires_at timestamptz not null, created_at timestamptz not null default clock_timestamp()
);
alter table private.memory_context_snapshots enable row level security;
revoke all on private.memory_context_snapshots from public,anon,authenticated,service_role;
alter table private.review_input_snapshots add column memory_snapshot uuid;
alter table private.chat_input_snapshots add column memory_snapshot uuid;
alter table private.chat_input_snapshots add column result_user uuid;
alter table private.chat_input_snapshots add column result_assistant uuid;

create function private.capture_personal_memory(p_owner uuid,p_relationship uuid,p_scene text,p_expires timestamptz) returns jsonb
language plpgsql security definer set search_path='' as $$
declare payload jsonb; refs jsonb; sid uuid;
begin
 if p_scene not in ('personal_chat','memo_review','emotion_review') then raise exception 'FORBIDDEN'; end if;
 -- Check metadata first. An off/missing grant never queries memory bodies.
 if exists(select 1 from public.deletion_requests where user_id=p_owner) then raise exception 'FORBIDDEN'; end if;
 if not exists(select 1 from private.memory_consents where owner_id=p_owner and relationship_id is null
  and purpose='profile_memory' and enabled and 'profile_entries'=any(source_tables)) then
  return jsonb_build_object('snapshot_id',null,'memories','[]'::jsonb);
 end if;
 select coalesce(jsonb_agg(jsonb_build_object('id',q.id,'version',q.version,'field',q.field,'content',q.content) order by q.field),'[]'),
  coalesce(jsonb_agg(jsonb_build_object('id',q.id,'version',q.version)),'[]') into payload,refs
 from (select distinct m.id,m.version,m.content,e.field from private.memory_units m
  join private.memory_sources s on s.memory_id=m.id and s.source_table='profile_entries'
  join private.profile_entries e on e.id=s.source_id and e.owner_id=p_owner
  where m.owner_id=p_owner and m.relationship_id is null and m.scope_type='personal'
   and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id)
   and not exists(select 1 from private.memory_sources other where other.memory_id=m.id and other.source_table<>'profile_entries')
   and (p_scene='personal_chat' or (p_scene='memo_review' and e.field in ('focus','tone','avoid'))
    or (p_scene='emotion_review' and e.field in ('care','tone','avoid')))
  order by e.field,m.id limit 5) q;
 if jsonb_array_length(payload)=0 then return jsonb_build_object('snapshot_id',null,'memories',payload); end if;
 insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at)
 values(p_owner,p_relationship,p_scene,refs,p_expires) returning id into sid;
 return jsonb_build_object('snapshot_id',sid,'memories',payload);
end $$;
create function private.memory_context_valid(p_snapshot uuid,p_owner uuid) returns boolean
language sql security definer set search_path='' stable as $$
 select p_snapshot is null or exists(select 1 from private.memory_context_snapshots s
  where s.id=p_snapshot and s.owner_id=p_owner and s.expires_at>clock_timestamp()
  and not exists(select 1 from public.deletion_requests where user_id=p_owner)
  and not exists(select 1 from jsonb_array_elements(s.items) x where not exists(select 1 from private.memory_units m
   where m.id=(x->>'id')::uuid and m.owner_id=p_owner and m.version=(x->>'version')::bigint
    and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id))));
$$;
create function private.attach_memory_context(p_kind text,p_artifact uuid,p_snapshot uuid) returns void
language sql security definer set search_path='' as $$
 insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
 select p_kind,p_artifact,'memory','memory_units',(x->>'id')::uuid,(x->>'version')::bigint
 from private.memory_context_snapshots s cross join jsonb_array_elements(s.items) x where s.id=p_snapshot;
$$;

alter function public.review_job_context(uuid,uuid) rename to review_job_context_p0b;
alter function public.review_job_context_p0b(uuid,uuid) set schema private;
create function public.review_job_context(jid uuid,token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare result jsonb; j public.review_jobs; memories jsonb;
begin
 perform private.lock_ai_state();
 result:=private.review_job_context_p0b(jid,token);
 select * into j from public.review_jobs where id=jid;
 memories:=private.capture_personal_memory(j.owner_id,null,j.scope||'_review',j.lease_until);
 update private.review_input_snapshots set memory_snapshot=(memories->>'snapshot_id')::uuid where job_id=jid;
 return result||jsonb_build_object('confirmed_memories',memories->'memories');
end $$;
create or replace function public.finish_review_job(jid uuid,token uuid,result jsonb,item_count integer,rids uuid[]) returns void
language plpgsql security definer set search_path='' as $$
declare s private.review_input_snapshots; j public.review_jobs; mid uuid;
begin
 perform private.lock_ai_state();
 select * into j from public.review_jobs where id=jid;
 select * into s from private.review_input_snapshots where job_id=jid and review_input_snapshots.token=$2;
 if not found or exists(select 1 from public.deletion_requests where user_id=j.owner_id)
  or private.memory_context_valid(s.memory_snapshot,j.owner_id) is not true
  or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=j.owner_id),0)
  or exists(select 1 from jsonb_each_text(s.memberships) x where not exists(select 1 from private.membership_epochs e where e.relationship_id=x.key::uuid and e.epoch=x.value::bigint))
  or exists(select 1 from jsonb_array_elements(s.sources) x where not exists(select 1 from private.source_revisions v where v.source_table=x->>'table'
   and v.source_id=(x->>'id')::uuid and v.revision=(x->>'revision')::bigint and not v.deleted))
  or (s.previous_review is not null and private.context_allowed('personal_review',s.previous_review,j.owner_id,j.scope||'_review') is not true)
 then raise exception 'STALE_CONTEXT'; end if;
 perform private.finish_review_job_pre_p0(jid,token,result,item_count,rids);
 select id into mid from public.personal_reviews where job_id=jid;
 if mid is not null then
  if s.previous_review is not null then insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,legacy_scene)
   values('personal_review',s.previous_review,j.owner_id,j.scope||'_review') on conflict do nothing; end if;
  perform private.record_context('personal_review',mid,j.owner_id,null,s.sources,case when s.previous_review is null then '{}'::uuid[] else array[s.previous_review] end);
  perform private.attach_memory_context('personal_review',mid,s.memory_snapshot);
 end if;
end $$;

-- The legacy streaming branch has a null memory snapshot. Only the request protocol
-- added next can attach confirmed preferences before generation.
create or replace function public.save_chat_with_context(p_snapshot uuid,p_user_text text,p_assistant_text text) returns uuid
language plpgsql security definer set search_path='' as $$
declare s private.chat_input_snapshots; tid uuid; u uuid:=gen_random_uuid(); a uuid:=gen_random_uuid(); t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();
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
  or exists(select 1 from unnest(s.history_ids) mid where not exists(select 1 from public.agent_messages where id=mid
    and owner_id=s.owner_id and relationship_id=s.relationship_id and private.context_allowed('agent_message',id,s.owner_id,'personal_chat')))
 then raise exception 'STALE_CONTEXT'; end if;
 tid:=s.thread_id;
 if tid is null then insert into public.agent_threads(relationship_id,owner_id) values(s.relationship_id,s.owner_id) returning id into tid;
 elsif not exists(select 1 from public.agent_threads where id=tid and owner_id=s.owner_id and relationship_id=s.relationship_id) then raise exception 'FORBIDDEN'; end if;
 insert into public.agent_messages(id,thread_id,relationship_id,owner_id,role,content,created_at) values
  (u,tid,s.relationship_id,s.owner_id,'user',p_user_text,t),(a,tid,s.relationship_id,s.owner_id,'assistant',p_assistant_text,t+interval '1 microsecond');
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id,legacy_scene)
 select 'agent_message',id,s.owner_id,s.relationship_id,'personal_chat' from public.agent_messages where id=any(s.history_ids) on conflict do nothing;
 perform private.record_context('agent_message',u,s.owner_id,s.relationship_id,'[]');
 perform private.record_context('agent_message',a,s.owner_id,s.relationship_id,'[]',s.history_ids||array[u]);
 perform private.attach_memory_context('agent_message',a,s.memory_snapshot);
 update private.chat_input_snapshots set result_thread=tid,result_user=u,result_assistant=a where id=s.id;
 return tid;
end $$;
alter function public.purge_memory_batch(integer) rename to purge_memory_batch_p0b;
alter function public.purge_memory_batch_p0b(integer) set schema private;
create function public.purge_memory_batch(p_limit integer default 100) returns integer language plpgsql security definer set search_path='' as $$
declare n integer;
begin
 perform private.lock_ai_state(); n:=private.purge_memory_batch_p0b(p_limit);
 delete from private.memory_context_snapshots where id in(select id from private.memory_context_snapshots where expires_at<now()-interval '7 days' limit 500);
 return n;
end $$;
revoke all on function private.capture_personal_memory(uuid,uuid,text,timestamptz),private.memory_context_valid(uuid,uuid),
 private.attach_memory_context(text,uuid,uuid),private.review_job_context_p0b(uuid,uuid),
 private.purge_memory_batch_p0b(integer) from public,anon,authenticated,service_role;
revoke all on function public.review_job_context(uuid,uuid),public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]),public.purge_memory_batch(integer) from public,anon,authenticated;
grant execute on function public.review_job_context(uuid,uuid),public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]),public.purge_memory_batch(integer) to service_role;
commit;
