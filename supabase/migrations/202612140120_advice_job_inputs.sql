-- 120. Each suggestion job owns its input snapshot and window reservation.
-- The shared-memory snapshot remains a separate, revocable dependency.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();
lock table private.advice_jobs, private.advice_input_snapshots in access exclusive mode;

alter table private.advice_jobs
  alter column lease_until set default clock_timestamp()+interval '5 minutes',
  add column window_start timestamptz,
  add column window_end timestamptz,
  add column scope_since timestamptz,
  add column recipient_epoch bigint,
  add column policy_version text,
  add column runtime_snapshot jsonb,
  add column policy_hash text,
  add column memory_snapshot uuid;

update private.advice_jobs j
set window_start = s.window_start, window_end = s.window_end,
    scope_since = s.scope_since, recipient_epoch = s.recipient_epoch,
    policy_version = s.policy_version, runtime_snapshot = s.runtime_snapshot,
    policy_hash = s.policy_hash, memory_snapshot = s.memory_snapshot,
    -- 103 removed questionnaires from this pipeline. Never make an older
    -- lease valid by forgetting which preference grant it depended on.
    status = case when j.status='running' and s.preference_version is not null
                  then 'failed' else j.status end
from private.advice_input_snapshots s
where j.id = s.id and j.owner_id = s.owner_id and j.relationship_id = s.relationship_id;

do $verify$
begin
  -- An inconsistent owner or an unexpected extra field must not be dropped.
  if exists (
    select from private.advice_input_snapshots s left join private.advice_jobs j using (id)
    where j.id is null or not (to_jsonb(j) @> (to_jsonb(s)-'preference_version'))
      or (s.preference_version is not null and j.status='running')
  ) then raise exception 'ADVICE_INPUT_MISMATCH'; end if;
end $verify$;

-- Legacy jobs without a snapshot were already ineligible. Keep their
-- history, but never let such a token pass the single-table checks.
update private.advice_jobs set status='invalid'
where status='running' and window_start is null;

-- Older terminal jobs and retried failures can have no snapshot. The
-- historical scope_since value may be null, which cannot authorize a job.
alter table private.advice_jobs add constraint advice_job_inputs_complete check (
  (window_start is not null and window_end is not null and recipient_epoch is not null
    and policy_version is not null and runtime_snapshot is not null and policy_hash is not null)
  or (status <> 'running' and window_start is null and window_end is null and scope_since is null
    and recipient_epoch is null and policy_version is null and runtime_snapshot is null
    and policy_hash is null and memory_snapshot is null)
);
create unique index advice_job_window
  on private.advice_jobs(owner_id, relationship_id, window_start)
  where window_start is not null;
alter table private.advice_jobs enable row level security;
revoke all on private.advice_jobs from public, anon, authenticated, service_role;

create or replace function public.claim_advice_job(p_limit integer default 50)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  cfg private.advice_runtime;
  c record;
  j private.advice_jobs;
  t timestamptz;
begin
  perform private.lock_ai_state();
  t := clock_timestamp();
  with expired as (
    update private.advice_jobs set status='failed'
    where status='running' and lease_until<=t
    returning event_ids
  )
  update private.advice_source_events
     set attempts=attempts+1, retry_at=t+interval '5 minutes'*(attempts+1)
   where processed_at is null and id in (select unnest(event_ids) from expired);

  select * into c from private.next_advice_candidate(p_limit,t);
  if not found then return null; end if;
  select * into strict cfg from private.advice_runtime;

  -- Keep a failed window reserved throughout backoff. Release only this
  -- window after fresh eligibility checks, in the replacement transaction.
  update private.advice_jobs
     set window_start=null, window_end=null, scope_since=null, recipient_epoch=null,
         policy_version=null, runtime_snapshot=null, policy_hash=null,
         memory_snapshot=null
   where owner_id=c.subject and relationship_id=c.space_id
     and window_start=c.window_at and status='failed';

  insert into private.advice_jobs(
    relationship_id, owner_id, target_id, setting_epoch, membership_epoch,
    source_epoch, target_epoch, sources, event_ids, window_start, window_end,
    scope_since, recipient_epoch, policy_version, runtime_snapshot, policy_hash
  ) values (
    c.space_id, c.subject, c.recipient,
    coalesce((select epoch from private.advice_setting_epochs
      where relationship_id=c.space_id and owner_id=c.subject),0),
    (select epoch from private.membership_epochs where relationship_id=c.space_id),
    coalesce((select epoch from private.processing_epochs where user_id=c.subject),0),
    coalesce((select epoch from private.processing_epochs where user_id=c.recipient),0),
    c.sources, c.events, c.window_at, c.window_at+make_interval(mins=>cfg.window_minutes),
    c.since_at, coalesce((select epoch from private.advice_recipient_state
      where user_id=c.recipient and relationship_id=c.space_id),0),
    cfg.policy_version, to_jsonb(cfg),
    (select md5(templates::text) from private.advice_policies where version=cfg.policy_version)
  ) returning * into j;
  return jsonb_build_object('id',j.id,'token',j.token,'relationship_id',j.relationship_id);
end $$;

-- A worker may have waited on the gate past its lease. Only the next claim
-- can expire that job, so a late failure cannot shorten the retry delay.
create or replace function public.fail_advice_job(p_job uuid,p_token uuid)
returns void language plpgsql security definer set search_path='' as $$
declare t timestamptz;
begin
  perform private.lock_ai_state();
  t := clock_timestamp();
  with failed as (
    update private.advice_jobs set status='failed'
    where id=p_job and token=p_token and status='running' and lease_until>t
    returning event_ids
  )
  update private.advice_source_events
     set attempts=attempts+1, retry_at=t+interval '5 minutes'*(attempts+1)
   where processed_at is null and id in (select unnest(event_ids) from failed);
end $$;

-- Keep the original authorization and delivery checks, using current time
-- for the lease. Normalize both sides in case migration files use CRLF.
do $migrate$
declare
  f record;
  ddl text;
begin
  for f in select signature, replace(before_sql,chr(13),'') as before_sql,
    replace(after_sql,chr(13),'') as after_sql from (values
    ('private.advice_job_valid(private.advice_jobs)'::regprocedure,
     'j.lease_until>now()', 'j.lease_until>clock_timestamp()'),
    ('private.next_advice_candidate(integer,timestamptz)'::regprocedure,
     $old$from private.advice_input_snapshots s join private.advice_jobs old on old.id=s.id
     where s.owner_id=uid and s.relationship_id=c.relationship_id and s.window_start=w and old.status<>'failed'$old$,
     $new$from private.advice_jobs s
     where s.owner_id=uid and s.relationship_id=c.relationship_id and s.window_start=w and s.status<>'failed'$new$),
    ('public.worker_due()'::regprocedure,
     'from private.advice_jobs j join private.advice_input_snapshots s on s.id=j.id',
     'from private.advice_jobs j'),
    ('public.advice_job_enrichment(uuid,uuid)'::regprocedure,
     'select memory_snapshot into sid from private.advice_input_snapshots where id=p_job;',
     'sid:=j.memory_snapshot;'),
    ('public.check_advice_dispatch(uuid,uuid)'::regprocedure,
     'from private.advice_input_snapshots s join private.advice_jobs j using(id)
    where s.id=p_job and s.memory_snapshot is not null',
     'from private.advice_jobs j where j.id=p_job and j.memory_snapshot is not null'),
    ('private.advice_input_valid(uuid,uuid)'::regprocedure,
     'from private.advice_jobs j join private.advice_input_snapshots s on s.id=j.id',
     'from private.advice_jobs j'),
    ('public.advice_job_context(uuid,uuid)'::regprocedure,
     'select * into s from private.advice_input_snapshots where id=p_job;', ''),
    ('public.publish_relationship_advice(uuid,uuid,jsonb)'::regprocedure,
     'select * into s from private.advice_input_snapshots where id=p_job;', ''),
    ('public.publish_evolved_relationship_advice(uuid,uuid,text,text,text,text[])'::regprocedure,
     'select * into s from private.advice_input_snapshots where id = p_job;', '')
  ) as patch(signature, before_sql, after_sql) loop
    ddl := replace(pg_get_functiondef(f.signature),chr(13),'');
    if strpos(ddl,f.before_sql)=0 then
      raise exception 'Unexpected definition for %',f.signature;
    end if;
    ddl := replace(ddl,f.before_sql,f.after_sql);
    if f.signature='private.advice_input_valid(uuid,uuid)'::regprocedure then
      ddl := replace(ddl,
        $old$and (s.preference_version is null or s.preference_version=coalesce((select version from private.memory_consents where owner_id=j.owner_id and relationship_id is null and purpose='profile_memory'),0))$old$,
        '');
    end if;
    if f.after_sql='' or f.signature='private.advice_input_valid(uuid,uuid)'::regprocedure then
      ddl := replace(ddl,'s private.advice_input_snapshots;','');
      ddl := replace(ddl,'update private.advice_input_snapshots set memory_snapshot=sid,preference_version=null',
                         'update private.advice_jobs set memory_snapshot=sid');
      ddl := regexp_replace(ddl,
        '\ms\.(window_start|window_end|scope_since|recipient_epoch|policy_version|runtime_snapshot|policy_hash|memory_snapshot)\M',
        'j.\1','g');
      if ddl ~ '\ms\.|\mpreference_version\M' then raise exception 'Unexpected input field in %',f.signature; end if;
    end if;
    execute ddl;
  end loop;
  if exists (
    select from pg_proc where pronamespace in ('private'::regnamespace,'public'::regnamespace)
      and prosrc ~* '\m(advice_input_snapshots|enhanced_advice_jobs)\M'
  ) then raise exception 'A function still reads the old advice inputs'; end if;
end $migrate$;

alter function private.advice_job_valid(private.advice_jobs) volatile;
alter function private.advice_input_valid(uuid,uuid) volatile;

drop table private.advice_input_snapshots restrict;
notify pgrst, 'reload schema';
commit;
