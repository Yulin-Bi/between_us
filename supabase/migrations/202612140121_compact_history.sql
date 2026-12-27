-- Drop superseded metadata, not user content, grants, replay keys or revocation fences.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- 097 writes previous_ids and returns the previous review directly. Never
-- promote an unverified legacy parent into that verified list.
do $upgrade$
declare
  ddl text := pg_get_functiondef('public.review_job_context(uuid,uuid)'::regprocedure);
  prior text;
begin
  foreach prior in array array[
    'processing_epoch,previous_review,',
    'parents[1],(mem->>''snapshot_id'')::uuid',
    'previous_review=excluded.previous_review,'
  ] loop
    if strpos(ddl,prior)=0 then raise exception 'Unexpected review snapshot writer'; end if;
  end loop;
  ddl := replace(ddl,'processing_epoch,previous_review,','processing_epoch,');
  ddl := replace(ddl,'parents[1],(mem->>''snapshot_id'')::uuid','(mem->>''snapshot_id'')::uuid');
  execute replace(ddl,'previous_review=excluded.previous_review,','');
end $upgrade$;
alter table private.review_input_snapshots drop column previous_review restrict;

-- Current consent decisions live in relationship_advice_settings. Do not
-- discard an older recorded notice on installations still using that policy.
lock table private.memory_consents in access exclusive mode;
do $notice$
begin
  if exists (select from private.memory_consents where advice_notice_version is not null)
    or exists (select from pg_proc where pronamespace in ('public'::regnamespace,'private'::regnamespace)
      and prosrc ~* '\madvice_notice_version\M') then
    raise exception 'Historical advice notice requires separate migration';
  end if;
end $notice$;
alter table private.memory_consents drop column advice_notice_version restrict;

-- Skipped periods still prevent reissuance. Only their input proof expires.
-- The scheduler only reclaims pending or expired running work.
create function private.prune_skipped_review_inputs(p_limit integer)
returns void language sql security definer set search_path = '' as $$
  delete from private.review_input_snapshots s
  where s.job_id in (
    select j.id from public.review_jobs j
    join private.review_input_snapshots i on j.id=i.job_id
    where j.status='skipped' and j.lease_token is null and j.lease_until is null
      and not exists(select from public.personal_reviews r where r.job_id=j.id)
    order by j.created_at,j.id limit least(greatest(p_limit,0),500)
    for update of j skip locked
  );
$$;
revoke all on function private.prune_skipped_review_inputs(integer)
  from public,anon,authenticated,service_role;
select private.prune_skipped_review_inputs(500);

create or replace function public.purge_memory_batch(p_limit integer default 100)
returns integer language plpgsql security definer set search_path = '' as $$
declare n integer;
begin
  n:=private.purge_memory_batch_before_p4(p_limit);
  delete from private.advice_deliveries where delivered_at<now()-interval '30 days';
  perform private.prune_deleted_chat_context(p_limit);
  perform private.prune_skipped_review_inputs(p_limit);
  return n;
end $$;

-- 078 cancelled daily extraction. These terminal rows cannot be claimed by
-- the shared extractor, and their handlers are gone as of 118.
delete from private.memory_outbox
where event_type='upsert' and status='cancelled' and result_id is null
  and lease_token is null and context_token is null
  and (authorization_snapshot->>'scope_type'='personal' or p3_kind='shared_pattern');

-- Only a state transition needs a new row version. No heartbeat uses this flag.
create or replace function public.set_review_runtime_ready(p_ready boolean default true)
returns void language sql security definer set search_path = '' as $$
  insert into public.review_runtime as r(id,ready) values(true,coalesce(p_ready,true))
  on conflict (id) do update set ready=excluded.ready
    where r.ready is distinct from excluded.ready;
$$;
revoke all on function public.purge_memory_batch(integer), public.set_review_runtime_ready(boolean)
  from public,anon,authenticated;
grant execute on function public.purge_memory_batch(integer), public.set_review_runtime_ready(boolean)
  to service_role;

notify pgrst,'reload schema';
commit;
