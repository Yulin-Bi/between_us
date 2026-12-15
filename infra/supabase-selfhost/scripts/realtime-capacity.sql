-- psql, single self-hosted tenant, Realtime v2.34.47. Stop Realtime first.
-- Keep REALTIME_SEED_SELF_HOST=false. Pass -v rollback_capacity=on to revert.
\set ON_ERROR_STOP on
\if :{?rollback_capacity}
\else
  \set rollback_capacity off
\endif

begin;
set local lock_timeout = '3s';
set local statement_timeout = '10s';
lock table _realtime.tenants, _realtime.extensions in share row exclusive mode;
do $$
begin
  if (select count(*) from _realtime.tenants) <> 1 or not exists (
    select 1 from _realtime.tenants
    where external_id = 'realtime-dev' and max_concurrent_users in (200, 320)
      and max_joins_per_second = 100 and max_events_per_second = 100
  ) then
    raise exception 'Unexpected Realtime tenant or limits';
  end if;
  if (select count(*) from _realtime.extensions where type = 'postgres_cdc_rls') <> 1
    or not exists (
      select 1 from _realtime.extensions
      where tenant_external_id = 'realtime-dev' and type = 'postgres_cdc_rls'
        and settings->>'poll_interval_ms' = '250'
    ) then
    raise exception 'Unexpected Realtime CDC configuration';
  end if;
end $$;

\if :rollback_capacity
  \set target_capacity 200
\else
  \set target_capacity 320
\endif
update _realtime.tenants
   set max_concurrent_users = :target_capacity, updated_at = now() at time zone 'UTC'
 where external_id = 'realtime-dev' and max_concurrent_users <> :target_capacity;
commit;
