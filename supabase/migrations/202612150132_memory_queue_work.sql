begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- A sweep visits only pending upserts. Source, consent, revision and lease
-- checks in claim, context and finish remain authoritative at every use.
create table if not exists private.memory_outbox_sweep (
  singleton boolean primary key default true check (singleton),
  next_at timestamptz not null, next_id uuid not null,
  end_at timestamptz not null, end_id uuid not null,
  check ((next_at,next_id) <= (end_at,end_id))
);
alter table private.memory_outbox_sweep enable row level security;
revoke all on private.memory_outbox_sweep from public,anon,authenticated,service_role;

-- One ordered pending queue for the sweep, shared claims and pending purges.
create index if not exists memory_pending_events on private.memory_outbox(event_type,created_at,id)
  where status='pending';
drop index if exists private.shared_extract_pending;

-- Historical rows whose seven-day lease evidence is already cleared stay out.
create index if not exists memory_terminal_context_age on private.memory_outbox(created_at)
  where context_token is not null and status in ('done','failed','cancelled');

create or replace function private.maintain_memory_batch()
returns integer language plpgsql security definer set search_path='' as $$
declare
  n integer;
  sweep private.memory_outbox_sweep;
  e record;
  checked integer:=0;
begin
  perform private.lock_ai_state();
  with expired as(select id from private.memory_units where lifecycle_state='active' and not exists(select 1 from private.memory_sources where memory_id=memory_units.id and source_table='profile_entries')
    and not (memory_type='preference' and confirmation_state='confirmed')
    and not (memory_type='shared_fact' and exists(select 1 from private.memory_sources where memory_id=memory_units.id and source_table in ('lightweight_agreements','proposals')))
    and (valid_until<=now() or updated_at<now()-interval '180 days') order by updated_at limit 100),
  archived as(update private.memory_units set lifecycle_state='archived',version=version+1 where id in(select id from expired) returning id)
  insert into private.memory_audit(operation,memory_id,status) select 'archive',id,'done' from archived;
  get diagnostics n=ROW_COUNT;
  update private.memory_outbox set context_token=null where context_token is not null
    and status in ('done','failed','cancelled') and created_at<now()-interval '7 days';

  -- Freeze the end of a pass so new events cannot indefinitely delay wrap.
  -- A deleted marker still works as a lower bound, including timestamp ties.
  select * into sweep from private.memory_outbox_sweep where singleton;
  if not found then
    select created_at,id into sweep.end_at,sweep.end_id
      from private.memory_outbox where event_type='upsert' and status='pending'
      order by created_at desc,id desc limit 1;
    if not found then return n; end if;
    sweep.next_at:='-infinity';
    sweep.next_id:='00000000-0000-0000-0000-000000000000';
  end if;
  for e in
    select id,created_at,source_table,source_id,authorization_snapshot
    from private.memory_outbox
    where event_type='upsert' and status='pending'
      and (created_at,id)>=(sweep.next_at,sweep.next_id)
      and (created_at,id)<=(sweep.end_at,sweep.end_id)
    order by created_at,id limit 33
  loop
    -- The 33rd row is only the first unread key of the next page.
    if checked=32 then
      insert into private.memory_outbox_sweep(next_at,next_id,end_at,end_id)
        values(e.created_at,e.id,sweep.end_at,sweep.end_id)
      on conflict(singleton) do update
        set next_at=excluded.next_at,next_id=excluded.next_id;
      return n;
    end if;
    if private.memory_source_authorization(e.source_table,e.source_id)
        is distinct from e.authorization_snapshot then
      update private.memory_outbox set status='cancelled' where id=e.id
        and status='pending' and event_type='upsert';
    end if;
    checked:=checked+1;
  end loop;
  if sweep.singleton then delete from private.memory_outbox_sweep where singleton; end if;
  return n;
end $$;
revoke all on function private.maintain_memory_batch() from public,anon,authenticated,service_role;

-- Each RPC releases the global AI lock after at most one page of candidates.
-- Do not expose source data or lease details for skipped rows.
create or replace function public.claim_extraction_job()
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  e private.memory_outbox;
  recovered integer;
  after_at timestamptz:='-infinity';
  after_id uuid:='00000000-0000-0000-0000-000000000000';
begin
  perform private.lock_ai_state();
  with expired as (
    select id from private.memory_outbox
    where status='running' and event_type='upsert'
      and authorization_snapshot->>'scope_type'='shared' and p3_kind='extract'
      and lease_until<=clock_timestamp()
    order by lease_until,id limit 32 for update skip locked
  )
  update private.memory_outbox o
    set status=case when o.attempts>=3 then 'failed' else 'pending' end,
        lease_token=null,lease_until=null
    from expired where o.id=expired.id;
  get diagnostics recovered=ROW_COUNT;

  -- Advance past deferred retries once per transaction. Every selected row
  -- leaves pending before we seek again, so the lower bound can be inclusive.
  for i in 1..32 loop
    select * into e from private.memory_outbox
    where event_type='upsert' and status='pending' and attempts<3 and retry_at<=now()
      and authorization_snapshot->>'scope_type'='shared' and p3_kind='extract'
      and (created_at,id)>=(after_at,after_id)
    order by created_at,id limit 1 for update skip locked;
    if not found then
      -- Exhausted leases can fill a recovery page without a pending retry.
      if recovered=32 then return jsonb_build_object('skipped',32); end if;
      return null;
    end if;
    if private.p3_source_enrolled(e.source_table,e.source_id) is not true
       or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
       or not exists(select from private.source_revisions where source_table=e.source_table
            and source_id=e.source_id and revision=e.source_version and not deleted) then
      update private.memory_outbox set status='cancelled' where id=e.id;
    elsif e.source_table='relationship_wish_cards' and exists(
        select from public.relationship_wish_cards c join public.lightweight_agreements a on a.card_id=c.id
        where c.id=e.source_id and c.status='accepted') then
      update private.memory_outbox set status='done' where id=e.id;
    else
      update private.memory_outbox set status='running',attempts=attempts+1,
        lease_token=gen_random_uuid(),lease_until=clock_timestamp()+interval '5 minutes'
        where id=e.id returning * into e;
      return jsonb_build_object('id',e.id,'token',e.lease_token);
    end if;
    after_at:=e.created_at;
    after_id:=e.id;
  end loop;
  return jsonb_build_object('skipped',32);
end $$;
revoke all on function public.claim_extraction_job() from public,anon,authenticated;
grant execute on function public.claim_extraction_job() to service_role;
notify pgrst, 'reload schema';
commit;
