-- For an initialized single-tenant deployment. Stop the Realtime service first.
-- Keep REALTIME_SEED_SELF_HOST=false for subsequent starts to preserve this value.
begin;
set local lock_timeout='3s';
do $$
begin
 if (select count(*) from _realtime.extensions where type='postgres_cdc_rls') <> 1 then
   raise exception 'Expected one CDC extension';
 end if;
 update _realtime.extensions set settings=jsonb_set(settings,'{poll_interval_ms}','250'::jsonb),updated_at=now()
   where type='postgres_cdc_rls' and settings->>'poll_interval_ms' in ('100','250');
 if not found then raise exception 'Unexpected poll interval';end if;
end $$;
commit;
