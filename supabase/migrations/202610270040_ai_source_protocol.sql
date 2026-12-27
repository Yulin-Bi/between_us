-- P0a: durable per-event acknowledgements; no timestamp/max-id high-water mark.
-- The short DB transactions share a gate. Never hold it during a model/network call.
begin;

create function private.lock_ai_state() returns void
language sql security definer set search_path='' as $$
 select pg_catalog.pg_advisory_xact_lock(1429627981,0);
$$;
create function private.ai_write_gate() returns trigger
language plpgsql security definer set search_path='' as $$
begin perform private.lock_ai_state(); return null; end $$;

-- These existing RPCs take relationship row locks before their first write.
-- Enter the gate at the RPC boundary as well, keeping lock ordering consistent.
alter function private.relationship_action(text,jsonb) rename to relationship_action_pre_p0;
create function private.relationship_action(action text,payload jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
begin perform private.lock_ai_state(); return private.relationship_action_pre_p0(action,payload); end $$;
alter function private.wish_card_action(text,jsonb) rename to wish_card_action_pre_p0;
create function private.wish_card_action(action text,payload jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
begin perform private.lock_ai_state(); return private.wish_card_action_pre_p0(action,payload); end $$;
revoke all on function private.relationship_action(text,jsonb),private.wish_card_action(text,jsonb) from public,anon,service_role;
grant execute on function private.relationship_action(text,jsonb),private.wish_card_action(text,jsonb) to authenticated;

create table private.source_revisions (
 source_table text not null check(source_table in ('private_notes','personal_items','relationship_wish_cards')),
 source_id uuid not null,
 owner_id uuid not null,
 relationship_id uuid,
 revision bigint not null check(revision>0),
 deleted boolean not null default false,
 changed_at timestamptz not null default clock_timestamp(),
 primary key(source_table,source_id)
);
create index on private.source_revisions(owner_id,relationship_id);
create table private.membership_epochs (relationship_id uuid primary key, epoch bigint not null default 1);
create table private.processing_epochs (user_id uuid primary key, epoch bigint not null default 1);
create table private.advice_setting_epochs (
 relationship_id uuid not null, owner_id uuid not null, epoch bigint not null default 1,
 primary key(relationship_id,owner_id)
);
create table private.advice_source_events (
 id bigint generated always as identity primary key,
 relationship_id uuid not null references public.relationships on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,
 source_id uuid not null,
 revision bigint not null,
 event_type text not null check(event_type in ('upsert','delete')),
 attempts integer not null default 0,
 retry_at timestamptz not null default now(),
 processed_at timestamptz,
 created_at timestamptz not null default clock_timestamp(),
 unique(source_id,revision)
);
create index on private.advice_source_events(relationship_id,owner_id,id) where processed_at is null;
create table private.advice_jobs (
 id uuid primary key default gen_random_uuid(),
 token uuid not null default gen_random_uuid(),
 relationship_id uuid not null references public.relationships on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,
 target_id uuid not null references auth.users on delete cascade,
 setting_epoch bigint not null,
 membership_epoch bigint not null,
 source_epoch bigint not null,
 target_epoch bigint not null,
 sources jsonb not null,
 event_ids bigint[] not null,
 result_id uuid,
 status text not null default 'running' check(status in ('running','done','invalid','failed')),
 lease_until timestamptz not null default now()+interval '5 minutes',
 created_at timestamptz not null default clock_timestamp()
);
create index on private.advice_jobs(relationship_id,owner_id,status,lease_until);

-- A statement gate is acquired BEFORE row locks, avoiding gate/row lock inversion.
do $$ declare t text; begin
 foreach t in array array['private_notes','relationship_members','relationships','relationship_advice_settings','deletion_requests','ai_permissions','review_jobs'] loop
  execute format('create trigger ai_state_gate before insert or update or delete on public.%I for each statement execute function private.ai_write_gate()',t);
 end loop;
end $$;

create function private.track_membership_epoch() returns trigger
language plpgsql security definer set search_path='' as $$
declare rid uuid;
begin
 if TG_TABLE_NAME='relationships' then
  if TG_OP='UPDATE' and new.status is not distinct from old.status then return null; end if;
  rid:=case when TG_OP='DELETE' then old.id else new.id end;
 else
  rid:=case when TG_OP='DELETE' then old.relationship_id else new.relationship_id end;
  if TG_OP='UPDATE' and old.relationship_id<>new.relationship_id then raise exception 'IMMUTABLE_MEMBERSHIP_SCOPE'; end if;
 end if;
 insert into private.membership_epochs values(rid,1)
 on conflict(relationship_id) do update set epoch=private.membership_epochs.epoch+1;
 return null;
end $$;
create trigger membership_epoch after insert or update or delete on public.relationship_members
 for each row execute function private.track_membership_epoch();
create trigger relationship_epoch after insert or update or delete on public.relationships
 for each row execute function private.track_membership_epoch();
insert into private.membership_epochs select id,1 from public.relationships on conflict do nothing;

create function private.track_processing_epoch() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 insert into private.processing_epochs values(case when TG_OP='DELETE' then old.user_id else new.user_id end,1)
 on conflict(user_id) do update set epoch=private.processing_epochs.epoch+1;
 return null;
end $$;
create trigger processing_epoch after insert or update or delete on public.deletion_requests
 for each row execute function private.track_processing_epoch();

create function private.track_advice_setting_epoch() returns trigger
language plpgsql security definer set search_path='' as $$
declare rid uuid; uid uuid;
begin
 if TG_OP='UPDATE' and new.enabled is not distinct from old.enabled then return null; end if;
 rid:=case when TG_OP='DELETE' then old.relationship_id else new.relationship_id end;
 uid:=case when TG_OP='DELETE' then old.owner_id else new.owner_id end;
 insert into private.advice_setting_epochs values(rid,uid,1)
 on conflict(relationship_id,owner_id) do update set epoch=private.advice_setting_epochs.epoch+1;
 return null;
end $$;
create trigger advice_setting_epoch after insert or update or delete on public.relationship_advice_settings
 for each row execute function private.track_advice_setting_epoch();

alter table public.private_notes add column revision bigint not null default 1;
-- INSERT grants were table-wide. Restrict them so clients cannot set revision/scope timestamps.
revoke insert on public.private_notes from authenticated;
grant insert(id,relationship_id,owner_id,content,mood,created_at,updated_at) on public.private_notes to authenticated;
insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision)
 select 'private_notes',id,owner_id,relationship_id,revision from public.private_notes;

create function private.source_revision_before() returns trigger
language plpgsql security definer set search_path='' as $$
declare prior bigint;
begin
 if TG_OP='INSERT' then
  if exists(select 1 from private.source_revisions where source_table=TG_TABLE_NAME and source_id=new.id and deleted) then raise exception 'SOURCE_ID_RETIRED'; end if;
  select revision into prior from private.source_revisions where source_table=TG_TABLE_NAME and source_id=new.id;
  new.revision:=coalesce(prior,0)+1;
 elsif TG_OP='UPDATE' then
  if new.id<>old.id or new.owner_id<>old.owner_id or new.relationship_id is distinct from old.relationship_id then
   raise exception 'IMMUTABLE_SOURCE_SCOPE';
  end if;
  new.revision:=old.revision+1;
 end if;
 return new;
end $$;
create function private.note_revision_after() returns trigger
language plpgsql security definer set search_path='' as $$
declare n public.private_notes; rev bigint;
begin
 if TG_OP='DELETE' then n:=old; rev:=old.revision+1; else n:=new; rev:=new.revision; end if;
 insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,deleted)
 values('private_notes',n.id,n.owner_id,n.relationship_id,rev,TG_OP='DELETE')
 on conflict(source_table,source_id) do update set revision=excluded.revision,deleted=excluded.deleted,changed_at=clock_timestamp();
 -- Legacy first-run scope is 24h; edits are events even when the original note is older.
 if TG_OP<>'INSERT' or n.created_at=transaction_timestamp() or n.created_at>clock_timestamp()-interval '24 hours' then
  insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type)
  values(n.relationship_id,n.owner_id,n.id,rev,case when TG_OP='DELETE' then 'delete' else 'upsert' end)
  on conflict do nothing;
 end if;
 return null;
end $$;
create trigger source_revision before insert or update on public.private_notes
 for each row execute function private.source_revision_before();
create trigger note_source_event after insert or update or delete on public.private_notes
 for each row execute function private.note_revision_after();
insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type)
 select n.relationship_id,n.owner_id,n.id,n.revision,'upsert' from public.private_notes n
 left join public.relationship_advice_settings s on s.relationship_id=n.relationship_id and s.owner_id=n.owner_id
 where n.created_at>coalesce(s.last_analyzed_at,now()-interval '24 hours');

create or replace function public.pending_advice_sources(p_limit integer default 2)
returns table(relationship_id uuid,source_user_id uuid,last_analyzed_at timestamptz)
language sql security definer set search_path='' stable as $$
 select m.relationship_id,m.user_id,s.last_analyzed_at
 from public.relationship_members m join public.relationships r on r.id=m.relationship_id and r.status='active'
 left join public.relationship_advice_settings s on s.relationship_id=m.relationship_id and s.owner_id=m.user_id
 where coalesce(s.enabled,true)
 and (s.last_analyzed_at is null or s.last_analyzed_at<now()-interval '24 hours')
 and exists(select 1 from public.relationship_members b where b.relationship_id=m.relationship_id and b.user_id<>m.user_id
   and not exists(select 1 from public.deletion_requests d where d.user_id=b.user_id))
 and not exists(select 1 from public.deletion_requests d where d.user_id=m.user_id)
 and exists(select 1 from private.advice_source_events e join private.source_revisions v
   on v.source_table='private_notes' and v.source_id=e.source_id and v.revision=e.revision and not v.deleted
   where e.relationship_id=m.relationship_id and e.owner_id=m.user_id and e.event_type='upsert'
   and e.processed_at is null and e.attempts<3 and e.retry_at<=now())
 and not exists(select 1 from private.advice_jobs j where j.relationship_id=m.relationship_id and j.owner_id=m.user_id
   and j.status='running' and j.lease_until>now())
 order by coalesce(s.last_analyzed_at,timestamptz '-infinity'),m.relationship_id,m.user_id
 limit least(greatest(coalesce(p_limit,2),0),20);
$$;

create function public.claim_advice_job(p_limit integer default 50) returns jsonb
language plpgsql security definer set search_path='' as $$
declare candidate record; j private.advice_jobs; refs jsonb; ids bigint[]; target uuid;
begin
 perform private.lock_ai_state();
 update private.advice_source_events e set attempts=e.attempts+1
 from private.advice_jobs expired_job where expired_job.status='running' and expired_job.lease_until<=now() and e.id=any(expired_job.event_ids) and e.processed_at is null;
 update private.advice_jobs set status='invalid' where status='running' and lease_until<=now();
 -- Stale and delete events are acknowledged individually, never by max(sequence).
 update private.advice_source_events e set processed_at=clock_timestamp()
 where processed_at is null and (event_type='delete' or not exists(select 1 from private.source_revisions v
  where v.source_table='private_notes' and v.source_id=e.source_id and v.revision=e.revision and not v.deleted));
 select * into candidate from public.pending_advice_sources(1);
 if not found then return null; end if;
 select user_id into target from public.relationship_members
 where relationship_id=candidate.relationship_id and user_id<>candidate.source_user_id order by user_id limit 1;
 select jsonb_agg(jsonb_build_object('id',x.source_id,'revision',x.revision) order by x.id),array_agg(x.id order by x.id)
 into refs,ids from (select * from private.advice_source_events
  where relationship_id=candidate.relationship_id and owner_id=candidate.source_user_id
  and processed_at is null and event_type='upsert' and attempts<3 and retry_at<=now()
  order by id limit least(greatest(coalesce(p_limit,50),1),50)) x;
 if ids is null then return null; end if;
 insert into private.advice_jobs(relationship_id,owner_id,target_id,setting_epoch,membership_epoch,source_epoch,target_epoch,sources,event_ids)
 values(candidate.relationship_id,candidate.source_user_id,target,
  coalesce((select epoch from private.advice_setting_epochs where relationship_id=candidate.relationship_id and owner_id=candidate.source_user_id),0),
  (select epoch from private.membership_epochs where relationship_id=candidate.relationship_id),
  coalesce((select epoch from private.processing_epochs where user_id=candidate.source_user_id),0),
  coalesce((select epoch from private.processing_epochs where user_id=target),0),refs,ids) returning * into j;
 return jsonb_build_object('id',j.id,'token',j.token);
end $$;

create function private.advice_job_valid(j private.advice_jobs) returns boolean
language sql security definer set search_path='' stable as $$
 select j.status='running' and j.lease_until>now()
 and exists(select 1 from public.relationships where id=j.relationship_id and status='active')
 and exists(select 1 from public.relationship_members where relationship_id=j.relationship_id and user_id=j.owner_id)
 and exists(select 1 from public.relationship_members where relationship_id=j.relationship_id and user_id=j.target_id)
 and j.membership_epoch=(select epoch from private.membership_epochs where relationship_id=j.relationship_id)
 and j.setting_epoch=coalesce((select epoch from private.advice_setting_epochs where relationship_id=j.relationship_id and owner_id=j.owner_id),0)
 and coalesce((select enabled from public.relationship_advice_settings where relationship_id=j.relationship_id and owner_id=j.owner_id),true)
 and j.source_epoch=coalesce((select epoch from private.processing_epochs where user_id=j.owner_id),0)
 and j.target_epoch=coalesce((select epoch from private.processing_epochs where user_id=j.target_id),0)
 and not exists(select 1 from public.deletion_requests where user_id in(j.owner_id,j.target_id))
 and not exists(select 1 from jsonb_array_elements(j.sources) x where not exists(
  select 1 from public.private_notes n where n.id=(x->>'id')::uuid and n.revision=(x->>'revision')::bigint
  and n.owner_id=j.owner_id and n.relationship_id=j.relationship_id));
$$;

create function public.advice_job_context(p_job uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs; emotions jsonb;
begin
 perform private.lock_ai_state();
 select * into j from private.advice_jobs where id=p_job and token=p_token for update;
 if not found or private.advice_job_valid(j) is not true then raise exception 'FORBIDDEN'; end if;
 select jsonb_agg(jsonb_build_object('content',n.content,'mood',n.mood) order by e.id) into emotions
 from private.advice_source_events e join public.private_notes n on n.id=e.source_id and n.revision=e.revision
 where e.id=any(j.event_ids);
 return jsonb_build_object('emotions',emotions);
end $$;

-- Supersede the unsafe legacy signature. Old workers fail closed during rollout.
create or replace function public.publish_relationship_advice(p_source uuid,p_relationship uuid,p_target uuid,p_title text,p_body text,p_since timestamptz)
returns boolean language plpgsql security definer set search_path='' as $$
begin
 if length(btrim(p_title)) not between 1 and 40 or length(btrim(p_body)) not between 1 and 500 then raise exception 'INVALID_ADVICE'; end if;
 return false;
end $$;
revoke all on function public.publish_relationship_advice(uuid,uuid,uuid,text,text,timestamptz) from service_role;

create function public.publish_relationship_advice(p_job uuid,p_token uuid,p_title text,p_body text) returns boolean
language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs; v_result_id uuid;
begin
 perform private.lock_ai_state();
 if (p_title is null)<>(p_body is null) or (p_title is not null and
   (length(btrim(p_title)) not between 1 and 40 or length(btrim(p_body)) not between 1 and 500)) then raise exception 'INVALID_ADVICE'; end if;
 select * into j from private.advice_jobs where id=p_job and token=p_token for update;
 if not found then return false; end if;
 -- Replaying a successful commit is idempotent, with no second insert or setting write.
 if j.status='done' then return true; end if;
 if private.advice_job_valid(j) is not true then
  update private.advice_jobs set status='invalid' where id=j.id; return false;
 end if;
 if p_title is not null then
  insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice)
  values(j.relationship_id,j.owner_id,j.target_id,btrim(p_title),btrim(p_body)) returning id into v_result_id;
 end if;
 update private.advice_source_events set processed_at=clock_timestamp() where id=any(j.event_ids);
 -- Insert only when there was no setting. A real existing false can never be overwritten.
 insert into public.relationship_advice_settings(relationship_id,owner_id,enabled,last_analyzed_at)
 values(j.relationship_id,j.owner_id,true,clock_timestamp())
 on conflict(relationship_id,owner_id) do update set last_analyzed_at=excluded.last_analyzed_at;
 update private.advice_jobs set status='done',result_id=v_result_id where id=j.id;
 return true;
end $$;
create function public.fail_advice_job(p_job uuid,p_token uuid) returns void
language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs;
begin
 perform private.lock_ai_state();
 select * into j from private.advice_jobs where id=p_job and token=p_token and status='running' for update;
 if not found or j.lease_until<=now() then return; end if;
 update private.advice_source_events set attempts=attempts+1,retry_at=now()+interval '5 minutes'*(attempts+1)
 where id=any(j.event_ids) and processed_at is null;
 update private.advice_jobs set status='failed' where id=j.id;
end $$;

-- Preserve existing review implementation and cadence; add a serialized deletion gate.
alter function public.claim_review_job() rename to claim_review_job_pre_p0;
alter function public.claim_review_job_pre_p0() set schema private;
alter function public.review_job_context(uuid,uuid) rename to review_job_context_pre_p0;
alter function public.review_job_context_pre_p0(uuid,uuid) set schema private;
alter function public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]) rename to finish_review_job_pre_p0;
alter function public.finish_review_job_pre_p0(uuid,uuid,jsonb,integer,uuid[]) set schema private;
create function public.claim_review_job() returns jsonb language plpgsql security definer set search_path='' as $$
begin perform private.lock_ai_state(); return private.claim_review_job_pre_p0(); end $$;
create function public.review_job_context(jid uuid,token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 if exists(select 1 from public.review_jobs j join public.deletion_requests d on d.user_id=j.owner_id where j.id=jid) then raise exception 'FORBIDDEN'; end if;
 return private.review_job_context_pre_p0(jid,token);
end $$;
create function public.finish_review_job(jid uuid,token uuid,result jsonb,item_count integer,rids uuid[]) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 if exists(select 1 from public.review_jobs j join public.deletion_requests d on d.user_id=j.owner_id where j.id=jid) then raise exception 'FORBIDDEN'; end if;
 perform private.finish_review_job_pre_p0(jid,token,result,item_count,rids);
end $$;

alter function public.execute_account_deletion(uuid) rename to execute_account_deletion_pre_p0;
alter function public.execute_account_deletion_pre_p0(uuid) set schema private;
create function public.execute_account_deletion(p_user uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 perform private.execute_account_deletion_pre_p0(p_user);
 delete from public.contribution_versions where user_id=p_user;
 delete from private.advice_jobs where owner_id=p_user or target_id=p_user;
 delete from private.advice_source_events where owner_id=p_user;
end $$;
alter function private.erase_private_data() rename to erase_private_data_pre_p0;
create function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 perform private.erase_private_data_pre_p0();
 delete from public.contribution_versions where user_id=auth.uid();
 delete from private.advice_jobs where owner_id=auth.uid() or target_id=auth.uid();
 delete from private.advice_source_events where owner_id=auth.uid();
end $$;

-- Private schema is not a security shortcut: revoke default function/table privileges.
revoke all on private.source_revisions,private.membership_epochs,private.processing_epochs,private.advice_setting_epochs,
 private.advice_source_events,private.advice_jobs from public,anon,authenticated,service_role;
-- Old workers must not bypass the checked RPC through their direct upsert/null branch.
revoke insert,update,delete on public.relationship_advice_settings from service_role;
revoke insert,delete on public.relationship_advice from service_role;
do $$ declare f record; begin
 for f in select p.oid::regprocedure as sig from pg_proc p join pg_namespace n on n.oid=p.pronamespace
  where n.nspname='private' and (p.proname in ('lock_ai_state','ai_write_gate','track_membership_epoch','track_processing_epoch',
   'track_advice_setting_epoch','source_revision_before','note_revision_after','advice_job_valid') or p.proname like '%_pre_p0') loop
  execute format('revoke all on function %s from public,anon,authenticated,service_role',f.sig);
 end loop;
end $$;
revoke all on function private.erase_private_data() from public,anon,service_role;
grant execute on function private.erase_private_data() to authenticated;
revoke all on function public.claim_advice_job(integer),public.advice_job_context(uuid,uuid),public.publish_relationship_advice(uuid,uuid,text,text),
 public.fail_advice_job(uuid,uuid),public.claim_review_job(),public.review_job_context(uuid,uuid),public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]),
 public.execute_account_deletion(uuid) from public,anon,authenticated;
grant execute on function public.claim_advice_job(integer),public.advice_job_context(uuid,uuid),public.publish_relationship_advice(uuid,uuid,text,text),
 public.fail_advice_job(uuid,uuid),public.claim_review_job(),public.review_job_context(uuid,uuid),public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]),
 public.execute_account_deletion(uuid) to service_role;
commit;
