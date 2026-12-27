-- Keep the shared-fact proof in PostgreSQL. One request holds the same
-- authorization lock for at most one valid source, never for a whole drain.
begin;
set local lock_timeout = '5s';

create or replace function public.process_shared_extraction()
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  job jsonb;
  event_id uuid;
  token uuid;
  ctx jsonb;
  body text;
begin
  job := public.claim_extraction_job();
  if job is null then return null; end if;
  if job ? 'skipped' then
    return jsonb_build_object('skipped', job->'skipped');
  end if;
  event_id := (job->>'id')::uuid;
  token := (job->>'token')::uuid;

  -- Claim outside the savepoint so an invalid record consumes an attempt.
  -- A failed finish must not leave partial memory, evidence or vector rows.
  begin
    ctx := public.extraction_job_context(event_id, token);
    if ctx->>'scope' is distinct from 'shared'
       or ctx->>'job_kind' is distinct from 'extract' then
      raise exception 'STALE_CONTEXT';
    end if;
    select r->>'content' into body from jsonb_array_elements(ctx->'records') r
      where r->>'source_id'=ctx->>'root_id' limit 1;
    if body is null or body='' then raise exception 'INVALID_MEMORY'; end if;
    perform public.finish_extraction_job(event_id, token, jsonb_build_object(
      'operation','ADD', 'type','shared_fact', 'concise_content',body,
      'factual_basis',jsonb_build_array(jsonb_build_object(
        'source_id',ctx->>'root_id', 'quote',left(body,160))),
      'context_tag','joint_fact', 'confidence',1, 'potential_validity_days',180
    ));
  exception when raise_exception or data_exception or integrity_constraint_violation then
    perform public.fail_extraction_job(event_id, token, 'INVALID_MEMORY');
    return '{"failed":true}'::jsonb;
  end;
  -- Let infrastructure/transaction errors abort the claim and back off the worker.
  return '{"done":true}'::jsonb;
end $$;

revoke all on function public.process_shared_extraction() from public,anon,authenticated;
grant execute on function public.process_shared_extraction() to service_role;

create or replace function public.verify_confirmed_memory_versions(p_items jsonb) returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare valid_ids jsonb;
begin
  perform pg_catalog.pg_advisory_xact_lock_shared(1429627981,0);
  -- Fence off the request before the planner can push the recursive
  -- authorization check down to a scan of unrelated ledger rows.
  with candidates as materialized (
    select distinct m.id, m.owner_id
    from jsonb_to_recordset(coalesce(p_items, '[]'::jsonb)) as req(id uuid, version bigint)
    join private.memory_units m on m.id = req.id and (req.version is null or m.version = req.version)
    where m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active'
  )
  select coalesce(jsonb_agg(distinct m.id::text), '[]'::jsonb) into valid_ids
  from candidates m
  where private.memory_unit_valid(m.id)
    and not exists (select 1 from private.memory_sources s where s.memory_id = m.id and s.source_table = 'profile_entries')
    and not exists (select 1 from public.deletion_requests d where d.user_id = m.owner_id);
  return valid_ids;
end $$;

notify pgrst, 'reload schema';
commit;
