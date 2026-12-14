-- Fast polls should never scan advice or recap inputs. The general poll
-- uses the same readiness conditions as the two memory consumers.
begin;
set local lock_timeout = '5s';

create or replace function public.memory_worker_due()
returns jsonb language sql stable security definer set search_path='' as $$
  select jsonb_build_object(
    'vectors', exists(select from private.vector_changes where available_at<=now()),
    'extract', exists(
      select from private.memory_outbox
      where event_type='upsert' and p3_kind='extract'
        and authorization_snapshot->>'scope_type'='shared'
        and ((status='pending' and attempts<3 and retry_at<=now())
          or (status='running' and lease_until<=now()))
    )
  );
$$;
revoke all on function public.memory_worker_due() from public,anon,authenticated;
grant execute on function public.memory_worker_due() to service_role;

create or replace function public.worker_due()
returns jsonb language sql stable security definer set search_path='' as $$
  select public.memory_worker_due() || jsonb_build_object(
    'deletion',exists(select from public.deletion_requests where scheduled_at<=now()),
    'recap',exists(select from public.ai_permissions where enabled and auto_enabled and next_run_at<=now())
      or exists(select from public.review_jobs where (status='pending' and retry_at<=now())
        or (status='running' and lease_until<=now())),
    'advice_oldest_pending_seconds',(select greatest(0,extract(epoch from now()-created_at)::bigint)
      from private.advice_source_events where processed_at is null order by created_at limit 1),
    'advice',exists(select from private.advice_jobs j where j.status='running' and j.lease_until<=now())
      or exists(select from private.next_advice_candidate(50,now()))
  );
$$;
revoke all on function public.worker_due() from public,anon,authenticated;
grant execute on function public.worker_due() to service_role;
notify pgrst,'reload schema';
commit;
