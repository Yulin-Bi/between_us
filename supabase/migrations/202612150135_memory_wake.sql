-- A wake-up is only a hint. Keep work durable in the existing queues and
-- leave future retries, expired leases and missed notifications to polling.
begin;
set local lock_timeout = '5s';

create or replace function private.notify_memory_work()
returns trigger language plpgsql set search_path='' as $$
begin
  -- Only the vector trigger handles updates. Ignore a no-op ticket assignment.
  if tg_op='UPDATE' then
    if new.ticket=old.ticket then return null; end if;
  end if;
  -- Avoid adding pressure if a stalled listener is holding the queue open.
  -- Identical channel/payload pairs coalesce within a committing transaction.
  if pg_catalog.pg_notification_queue_usage()<0.5 then
    perform pg_catalog.pg_notify('zhijian_memory_work','');
  end if;
  return null;
end $$;
revoke all on function private.notify_memory_work() from public,anon,authenticated,service_role;

create or replace trigger wake_memory_extract after insert on private.memory_outbox
  for each row when (
    new.event_type='upsert' and new.p3_kind='extract'
    and new.authorization_snapshot->>'scope_type'='shared'
    and new.status='pending' and new.attempts<3
    and new.retry_at<=pg_catalog.clock_timestamp()
  ) execute function private.notify_memory_work();

-- Enqueue replaces a ticket immediately. Claim also rotates the ticket but
-- moves available_at five minutes ahead and must not wake the worker again.
create or replace trigger wake_memory_vectors after insert or update of ticket on private.vector_changes
  for each row when (new.available_at<=pg_catalog.clock_timestamp())
  execute function private.notify_memory_work();

commit;
