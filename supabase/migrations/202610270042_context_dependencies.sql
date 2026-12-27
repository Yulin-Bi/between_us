-- P0b: stop deleted input re-entering through generated reviews or chat history.
begin;
alter table private.context_artifacts add column legacy_scene text;
do $$ declare t text; begin
 foreach t in array array['agent_threads','agent_messages','personal_reviews'] loop
  execute format('create trigger context_write_gate before insert or update or delete on public.%I for each statement execute function private.ai_write_gate()',t);
 end loop;
end $$;
create table private.review_input_snapshots (
 job_id uuid primary key references public.review_jobs on delete cascade, token uuid not null,
 sources jsonb not null, memberships jsonb not null, processing_epoch bigint not null, previous_review uuid
);
create table private.chat_input_snapshots (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users on delete cascade,
 relationship_id uuid not null references public.relationships on delete cascade, thread_id uuid,
 history_ids uuid[] not null, membership_epoch bigint not null, processing_epoch bigint not null,
 expires_at timestamptz not null default now()+interval '5 minutes', result_thread uuid,
 created_at timestamptz not null default clock_timestamp()
);
alter table private.review_input_snapshots enable row level security;
alter table private.chat_input_snapshots enable row level security;
revoke all on private.review_input_snapshots,private.chat_input_snapshots from public,anon,authenticated,service_role;

create function private.context_artifact_valid(p_kind text,p_id uuid) returns boolean
language sql security definer set search_path='' stable as $$
 with recursive edges as (
  select * from private.context_dependencies where artifact_kind=p_kind and artifact_id=p_id
  union
  select d.* from private.context_dependencies d join edges e
   on e.dependency_kind='artifact' and d.artifact_kind=e.dependency_table and d.artifact_id=e.dependency_id
 ) select exists(select 1 from private.context_artifacts c where artifact_kind=p_kind and artifact_id=p_id and context_allowed
  and not exists(select 1 from private.legacy_context_blocks b where b.owner_id=c.owner_id and b.scene=c.legacy_scene))
 and not exists(select 1 from edges e where
  (e.dependency_kind='source' and not exists(select 1 from private.source_revisions v where v.source_table=e.dependency_table and v.source_id=e.dependency_id and v.revision=e.dependency_version and not v.deleted))
  or (e.dependency_kind='memory' and (private.memory_unit_valid(e.dependency_id) is not true or not exists(select 1 from private.memory_units m where m.id=e.dependency_id and m.version=e.dependency_version)))
  or (e.dependency_kind='artifact' and not exists(select 1 from private.context_artifacts c where c.artifact_kind=e.dependency_table and c.artifact_id=e.dependency_id and c.context_allowed
   and not exists(select 1 from private.legacy_context_blocks b where b.owner_id=c.owner_id and b.scene=c.legacy_scene))));
$$;
create function private.context_allowed(p_kind text,p_id uuid,p_owner uuid,p_scene text) returns boolean
language sql security definer set search_path='' stable as $$
 select case when exists(select 1 from private.context_artifacts where artifact_kind=p_kind and artifact_id=p_id)
 then private.context_artifact_valid(p_kind,p_id)
 else not exists(select 1 from private.legacy_context_blocks where owner_id=p_owner and scene=p_scene) end;
$$;
create function private.record_context(p_kind text,p_id uuid,p_owner uuid,p_relationship uuid,p_sources jsonb,p_parents uuid[] default '{}') returns void
language plpgsql security definer set search_path='' as $$
declare x jsonb; parent uuid;
begin
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id) values(p_kind,p_id,p_owner,p_relationship) on conflict do nothing;
 for x in select * from jsonb_array_elements(p_sources) loop
  insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
   values(p_kind,p_id,'source',x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint);
 end loop;
 foreach parent in array p_parents loop
  insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
  values(p_kind,p_id,'artifact',p_kind,parent);
 end loop;
end $$;

create or replace function public.review_job_context(jid uuid,token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare j public.review_jobs; result jsonb; refs jsonb; epochs jsonb; prev uuid;
begin
 perform private.lock_ai_state();
 select * into j from public.review_jobs where id=jid;
 if not found or exists(select 1 from public.deletion_requests where user_id=j.owner_id) then raise exception 'FORBIDDEN'; end if;
 result:=private.review_job_context_pre_p0(jid,token);
 if j.scope='memo' then
  select coalesce(jsonb_agg(jsonb_build_object('table','personal_items','id',id,'revision',revision)),'[]') into refs
   from public.personal_items where owner_id=j.owner_id and updated_at>=(result->>'period_start')::timestamptz and updated_at<j.period_end;
 else
  select coalesce(jsonb_agg(jsonb_build_object('table','private_notes','id',n.id,'revision',n.revision)),'[]') into refs
  from public.private_notes n join public.relationships r on r.id=n.relationship_id and r.status='active'
  where n.owner_id=j.owner_id and n.updated_at>=(result->>'period_start')::timestamptz and n.updated_at<j.period_end
   and exists(select 1 from public.relationship_members where relationship_id=n.relationship_id and user_id=j.owner_id);
 end if;
 if result->'previous_review'<>'null'::jsonb then
  select r.id into prev from public.personal_reviews r where r.owner_id=j.owner_id and r.scope=j.scope and r.period_end<=j.period_start
   and not exists(select 1 from unnest(r.relationship_ids) rid where not exists(select 1 from public.relationships rel join public.relationship_members m
   on m.relationship_id=rel.id where rel.id=rid and rel.status='active' and m.user_id=j.owner_id))
   order by r.period_end desc,r.created_at desc,r.id desc limit 1;
  if prev is not null and private.context_allowed('personal_review',prev,j.owner_id,j.scope||'_review') is not true then
   prev:=null; result:=jsonb_set(result,'{previous_review}','null');
  end if;
 end if;
 select coalesce(jsonb_object_agg(v.relationship_id::text,v.epoch),'{}') into epochs from private.membership_epochs v
 where v.relationship_id in(select value::uuid from jsonb_array_elements_text(result->'relationship_ids'));
 insert into private.review_input_snapshots values(jid,token,refs,epochs,
  coalesce((select epoch from private.processing_epochs where user_id=j.owner_id),0),prev)
 on conflict(job_id) do update set token=excluded.token,sources=excluded.sources,memberships=excluded.memberships,
  processing_epoch=excluded.processing_epoch,previous_review=excluded.previous_review;
 return result;
end $$;
create or replace function public.finish_review_job(jid uuid,token uuid,result jsonb,item_count integer,rids uuid[]) returns void
language plpgsql security definer set search_path='' as $$
declare s private.review_input_snapshots; j public.review_jobs; mid uuid;
begin
 perform private.lock_ai_state();
 select * into j from public.review_jobs where id=jid;
 select * into s from private.review_input_snapshots where job_id=jid and review_input_snapshots.token=finish_review_job.token;
 if not found or exists(select 1 from public.deletion_requests where user_id=j.owner_id)
 or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=j.owner_id),0)
 or exists(select 1 from jsonb_each_text(s.memberships) x where not exists(select 1 from private.membership_epochs e where e.relationship_id=x.key::uuid and e.epoch=x.value::bigint))
 or exists(select 1 from jsonb_array_elements(s.sources) x where not exists(select 1 from private.source_revisions v
  where v.source_table=x->>'table' and v.source_id=(x->>'id')::uuid and v.revision=(x->>'revision')::bigint and not v.deleted))
 or (s.previous_review is not null and private.context_allowed('personal_review',s.previous_review,j.owner_id,j.scope||'_review') is not true)
 then raise exception 'STALE_CONTEXT'; end if;
 perform private.finish_review_job_pre_p0(jid,token,result,item_count,rids);
 select id into mid from public.personal_reviews where job_id=jid;
 if mid is not null then
  if s.previous_review is not null then
   insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,legacy_scene)
   values('personal_review',s.previous_review,j.owner_id,j.scope||'_review') on conflict do nothing;
  end if;
  perform private.record_context('personal_review',mid,j.owner_id,null,s.sources,
   case when s.previous_review is null then '{}'::uuid[] else array[s.previous_review] end);
 end if;
end $$;

alter function public.publish_relationship_advice(uuid,uuid,text,text) rename to publish_relationship_advice_p0a;
alter function public.publish_relationship_advice_p0a(uuid,uuid,text,text) set schema private;
create function public.publish_relationship_advice(p_job uuid,p_token uuid,p_title text,p_body text) returns boolean
language plpgsql security definer set search_path='' as $$
declare ok boolean; j private.advice_jobs; refs jsonb;
begin
 perform private.lock_ai_state();
 ok:=private.publish_relationship_advice_p0a(p_job,p_token,p_title,p_body);
 select * into j from private.advice_jobs where id=p_job and token=p_token;
 if ok and j.result_id is not null and not exists(select 1 from private.context_artifacts where artifact_kind='relationship_advice' and artifact_id=j.result_id) then
  select jsonb_agg(x||jsonb_build_object('table','private_notes')) into refs from jsonb_array_elements(j.sources) x;
  perform private.record_context('relationship_advice',j.result_id,j.target_id,j.relationship_id,refs);
 end if;
 return ok;
end $$;

create function public.chat_context_history(p_relationship uuid,p_thread uuid default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); snap private.chat_input_snapshots; messages jsonb; ids uuid[];
begin
 perform private.lock_ai_state();
 if uid is null or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id=uid)
  or (p_thread is not null and not exists(select 1 from public.agent_threads where id=p_thread and relationship_id=p_relationship and owner_id=uid)) then raise exception 'FORBIDDEN'; end if;
 select coalesce(jsonb_agg(jsonb_build_object('id',x.id,'role',x.role,'content',x.content) order by x.created_at,x.id),'[]'),coalesce(array_agg(x.id),'{}') into messages,ids
 from (select * from public.agent_messages where thread_id=p_thread and owner_id=uid and relationship_id=p_relationship
  and private.context_allowed('agent_message',id,uid,'personal_chat') order by created_at desc,id desc limit 10) x;
 insert into private.chat_input_snapshots(owner_id,relationship_id,thread_id,history_ids,membership_epoch,processing_epoch)
 values(uid,p_relationship,p_thread,ids,(select epoch from private.membership_epochs where relationship_id=p_relationship),
  coalesce((select epoch from private.processing_epochs where user_id=uid),0)) returning * into snap;
 return jsonb_build_object('messages',messages,'snapshot_id',snap.id);
end $$;
create function public.save_chat_with_context(p_snapshot uuid,p_user_text text,p_assistant_text text) returns uuid
language plpgsql security definer set search_path='' as $$
declare s private.chat_input_snapshots; tid uuid; u uuid:=gen_random_uuid(); a uuid:=gen_random_uuid();
begin
 perform private.lock_ai_state();
 select * into s from private.chat_input_snapshots where id=p_snapshot for update;
 if not found then raise exception 'FORBIDDEN'; end if;
 if s.result_thread is not null then return s.result_thread; end if;
 if s.expires_at<=now() or exists(select 1 from public.deletion_requests where user_id=s.owner_id)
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
 insert into public.agent_messages(id,thread_id,relationship_id,owner_id,role,content) values
  (u,tid,s.relationship_id,s.owner_id,'user',p_user_text),(a,tid,s.relationship_id,s.owner_id,'assistant',p_assistant_text);
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id,legacy_scene)
 select 'agent_message',id,s.owner_id,s.relationship_id,'personal_chat' from public.agent_messages where id=any(s.history_ids)
 on conflict do nothing;
 perform private.record_context('agent_message',u,s.owner_id,s.relationship_id,'[]');
 perform private.record_context('agent_message',a,s.owner_id,s.relationship_id,'[]',s.history_ids||array[u]);
 update private.chat_input_snapshots set result_thread=tid where id=s.id;
 return tid;
end $$;

-- Remove snapshot metadata at erasure as well; it contains identifiers, never bodies.
create function private.cleanup_processing_metadata() returns trigger language plpgsql security definer set search_path='' as $$
begin
 delete from private.chat_input_snapshots where thread_id=old.id or result_thread=old.id;
 return null;
end $$;
create trigger thread_processing_cleanup after delete on public.agent_threads for each row execute function private.cleanup_processing_metadata();
create function private.processing_snapshot_changed() returns trigger language plpgsql security definer set search_path='' as $$
begin delete from private.chat_input_snapshots where owner_id=new.user_id; return null; end $$;
create trigger processing_snapshot_changed after insert or update on private.processing_epochs for each row execute function private.processing_snapshot_changed();

-- Short-lived task metadata is not an indefinite second history store.
alter function public.purge_memory_batch(integer) rename to purge_memory_batch_pre_retention;
alter function public.purge_memory_batch_pre_retention(integer) set schema private;
create function public.purge_memory_batch(p_limit integer default 100) returns integer
language plpgsql security definer set search_path='' as $$
declare n integer;
begin
 perform private.lock_ai_state();
 n:=private.purge_memory_batch_pre_retention(p_limit);
 delete from private.chat_input_snapshots where id in(select id from private.chat_input_snapshots where expires_at<now()-interval '7 days' limit 500);
 delete from private.advice_jobs where id in(select id from private.advice_jobs where status<>'running' and created_at<now()-interval '30 days' limit 500);
 delete from private.advice_source_events where id in(select id from private.advice_source_events where processed_at<now()-interval '30 days' limit 500);
 delete from private.memory_outbox where id in(select id from private.memory_outbox where status in ('done','cancelled','failed') and created_at<now()-interval '30 days' limit 500);
 delete from private.memory_audit where id in(select id from private.memory_audit where created_at<now()-interval '365 days' limit 500);
 return n;
end $$;

create function private.context_body_changed() returns trigger language plpgsql security definer set search_path='' as $$
declare kind text; scene text;
begin
 kind:=case when TG_TABLE_NAME='agent_messages' then 'agent_message' else 'personal_review' end;
 scene:=case when TG_TABLE_NAME='agent_messages' then 'personal_chat' else (to_jsonb(old)->>'scope')||'_review' end;
 update private.context_artifacts set context_allowed=false where artifact_kind=kind and artifact_id=old.id;
 perform private.invalidate_context('artifact',kind,old.id);
 insert into private.legacy_context_blocks values(old.owner_id,scene) on conflict do nothing;
 return null;
end $$;
create trigger chat_body_changed after delete or update on public.agent_messages for each row execute function private.context_body_changed();
create trigger review_body_changed after delete or update on public.personal_reviews for each row execute function private.context_body_changed();

revoke all on function private.context_artifact_valid(text,uuid),private.context_allowed(text,uuid,uuid,text),
 private.record_context(text,uuid,uuid,uuid,jsonb,uuid[]),private.publish_relationship_advice_p0a(uuid,uuid,text,text),
 private.cleanup_processing_metadata(),private.context_body_changed(),private.processing_snapshot_changed(),
 private.purge_memory_batch_pre_retention(integer) from public,anon,authenticated,service_role;
revoke all on function public.chat_context_history(uuid,uuid) from public,anon,service_role;
grant execute on function public.chat_context_history(uuid,uuid) to authenticated;
revoke all on function public.save_chat_with_context(uuid,text,text),public.publish_relationship_advice(uuid,uuid,text,text)
 from public,anon,authenticated;
grant execute on function public.save_chat_with_context(uuid,text,text),public.publish_relationship_advice(uuid,uuid,text,text) to service_role;
revoke all on function public.purge_memory_batch(integer) from public,anon,authenticated;
grant execute on function public.purge_memory_batch(integer) to service_role;
revoke execute on function public.save_chat_admin(uuid,uuid,uuid,text,text) from service_role;
revoke execute on function private.save_chat_admin(uuid,uuid,uuid,text,text) from service_role;
commit;
