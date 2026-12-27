begin;
set local lock_timeout='4s';

-- Time-based probes must stay cheap even when there is no expired work.
create index if not exists advice_delivery_retention on private.advice_deliveries(delivered_at);
create index if not exists memory_active_age on private.memory_units(updated_at)
  where lifecycle_state='active' and not (memory_type='preference' and confirmation_state='confirmed');
create index if not exists memory_active_expiry on private.memory_units(valid_until)
  where lifecycle_state='active' and valid_until is not null
    and not (memory_type='preference' and confirmation_state='confirmed');

-- Called under the governance fence. Keep the hourly authorization sweep
-- separate so a long retention backlog never accelerates the sweep cursor.
create or replace function private.maintain_retention_page(out archived_count integer, out cleared_count integer)
language plpgsql set search_path='' as $$
begin
  with expired as (
    select m.id from private.memory_units m
    where m.lifecycle_state='active'
      and not (m.memory_type='preference' and m.confirmation_state='confirmed')
      and (m.valid_until<=now() or m.updated_at<now()-interval '180 days')
      and not exists(select from private.memory_sources s where s.memory_id=m.id
        and s.source_table='profile_entries')
      and not (m.memory_type='shared_fact' and exists(select from private.memory_sources s
        where s.memory_id=m.id and s.source_table in ('lightweight_agreements','proposals')))
    order by m.updated_at limit 100
  ), archived as (
    update private.memory_units set lifecycle_state='archived',version=version+1
    where id in(select id from expired) returning id
  )
  insert into private.memory_audit(operation,memory_id,status) select 'archive',id,'done' from archived;
  get diagnostics archived_count=row_count;

  update private.memory_outbox set context_token=null where id in (
    select id from private.memory_outbox where context_token is not null
      and status in ('done','failed','cancelled') and created_at<now()-interval '7 days'
    order by created_at limit 500 for update skip locked
  );
  get diagnostics cleared_count=row_count;
end $$;

create or replace function private.maintain_memory_batch()
returns integer language plpgsql security definer set search_path='' as $$
declare
  n integer;
  sweep private.memory_outbox_sweep;
  e record;
  checked integer:=0;
begin
  perform private.lock_ai_state();
  select archived_count into n from private.maintain_retention_page();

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
end
$$;

-- All seven tables get an independent page so that a busy table cannot
-- starve the others. Snapshot deletion still relies on ON DELETE SET NULL
-- to preserve the replay key of a completed chat.
create or replace function private.prune_history_page()
returns integer language plpgsql set search_path='' as $$
declare total integer:=0; n integer;
begin
  delete from private.chat_input_snapshots where id in (
    select id from private.chat_input_snapshots
    where expires_at<now()-interval '7 days'
    order by expires_at limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  delete from private.memory_context_snapshots where id in (
    select id from private.memory_context_snapshots
    where expires_at<now()-interval '7 days'
    order by expires_at limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  delete from private.advice_jobs where id in (
    select id from private.advice_jobs
    where status<>'running' and created_at<now()-interval '30 days'
    limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  delete from private.advice_source_events where id in (
    select id from private.advice_source_events
    where processed_at<now()-interval '30 days'
    limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  delete from private.memory_outbox where id in (
    select id from private.memory_outbox
    where status in ('done','cancelled','failed') and created_at<now()-interval '30 days'
    limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  delete from private.memory_audit where id in (
    select id from private.memory_audit
    where created_at<now()-interval '365 days'
    limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  delete from private.advice_deliveries where advice_id in (
    select advice_id from private.advice_deliveries
    where delivered_at<now()-interval '30 days'
    order by delivered_at limit 500 for update skip locked
  );
  get diagnostics n=row_count;
  total:=total+n;

  return total;
end $$;

create or replace function public.purge_memory_batch(p_limit integer default 100)
returns integer language plpgsql security definer set search_path='' as $$
declare n integer;
begin
  n:=private.purge_memory_batch_pre_retention(p_limit);
  perform private.prune_history_page();
  perform private.prune_deleted_chat_context(p_limit);
  perform private.prune_skipped_review_inputs(p_limit);
  return n;
end $$;

-- Both old wrappers only added unreported historical deletes around
-- purge_memory_batch_pre_retention. Retire them after replacing their caller.
drop function if exists private.purge_memory_batch_before_p4(integer);
drop function if exists private.purge_memory_batch_p0b(integer);

-- One RPC is one transaction. Count changes, not distinct entities:
-- a token can be cleared on a row that is also eligible for deletion.
create or replace function public.prune_retention_backlog()
returns integer language plpgsql security definer set search_path='' as $$
declare archived integer; cleared integer; purged integer;
begin
  perform private.lock_ai_state();
  select archived_count,cleared_count into archived,cleared from private.maintain_retention_page();
  purged:=private.purge_memory_batch_pre_retention(100);
  return archived+cleared+purged+private.prune_history_page();
end $$;

revoke all on function private.maintain_retention_page(),private.prune_history_page()
  from public,anon,authenticated,service_role;
revoke all on function public.prune_retention_backlog() from public,anon,authenticated;
grant execute on function public.prune_retention_backlog() to service_role;
notify pgrst,'reload schema';
commit;
