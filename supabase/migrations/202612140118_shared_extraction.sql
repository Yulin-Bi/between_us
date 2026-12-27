-- 078 stopped producing daily batches. Shared extraction now has exactly one
-- versioned source per event. Keep proof of context delivery bound to the lease.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();
lock table private.memory_outbox, private.extraction_snapshots,
  private.memory_daily_batches, private.extraction_usage in access exclusive mode;

-- A different installation might still contain charge records or multi-source
-- snapshots. Do not silently discard those or reinterpret them as shared facts.
do $guard$
begin
  if exists (select from private.memory_daily_batches)
    or exists (select from private.extraction_usage)
    or exists (
      select from private.memory_outbox e
      where e.event_type = 'upsert' and e.status in ('pending','running')
        and (e.authorization_snapshot->>'scope_type' is distinct from 'shared'
          or e.p3_kind is distinct from 'extract')
    ) then
    raise exception 'LEGACY_BATCH_HAS_DATA';
  end if;
  if exists (
    select from private.extraction_snapshots s
    left join private.memory_outbox e on e.id = s.event_id
    where e.event_type is distinct from 'upsert'
      or e.authorization_snapshot->>'scope_type' is distinct from 'shared'
      or e.p3_kind is distinct from 'extract'
      or s.charged is distinct from false
      or s.comparisons is distinct from '[]'::jsonb
      or s.sources is distinct from jsonb_build_array(jsonb_build_object(
        'table', e.source_table, 'id', e.source_id, 'revision', e.source_version))
  ) then
    raise exception 'NON_CANONICAL_EXTRACTION_SNAPSHOT';
  end if;
end $guard$;

alter table private.memory_outbox add column context_token uuid;
comment on column private.memory_outbox.context_token is
  'Last lease that successfully read the shared source. A retry must read it again.';
update private.memory_outbox e set context_token = s.token
from private.extraction_snapshots s where s.event_id = e.id;

create or replace function public.extraction_job_context(p_event uuid, p_token uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  e private.memory_outbox;
  records jsonb;
begin
  perform private.lock_ai_state();
  select * into e from private.memory_outbox
  where id = p_event and lease_token = p_token and status = 'running'
    and lease_until > clock_timestamp() for update;
  if not found or e.event_type <> 'upsert'
    or e.authorization_snapshot->>'scope_type' is distinct from 'shared'
    or e.p3_kind is distinct from 'extract'
    or private.p3_source_enrolled(e.source_table,e.source_id) is not true
    or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
    or not exists (select from private.source_revisions v where v.source_table=e.source_table
      and v.source_id=e.source_id and v.revision=e.source_version and not v.deleted)
  then raise exception 'STALE_CONTEXT'; end if;

  records := jsonb_build_array(jsonb_build_object(
    'source_id', e.source_id, 'source_table', e.source_table, 'changed', true
  ) || private.extraction_record(e.source_table,e.source_id));
  if records->0->>'content' is null then raise exception 'STALE_CONTEXT'; end if;
  if octet_length(records::text) + 2 > 65536 then raise exception 'CONTEXT_TOO_LARGE'; end if;
  if e.context_token is distinct from p_token then
    update private.memory_outbox set context_token=p_token where id=e.id;
  end if;
  return jsonb_build_object('scope','shared','can_extract',true,'job_kind','extract',
    'source_table',e.source_table,'root_id',e.source_id,'records',records,'comparisons','[]'::jsonb);
end $$;

create or replace function public.finish_extraction_job(p_event uuid, p_token uuid, p_plan jsonb)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  e private.memory_outbox;
  basis jsonb;
  mid uuid;
  body text;
  excerpt text;
begin
  perform private.lock_ai_state();
  select * into e from private.memory_outbox where id=p_event and lease_token=p_token for update;
  if not found then raise exception 'FORBIDDEN'; end if;
  if e.event_type <> 'upsert' or e.authorization_snapshot->>'scope_type' is distinct from 'shared'
     or e.p3_kind is distinct from 'extract' then raise exception 'STALE_CONTEXT'; end if;
  -- A completed claim remains idempotent after short-lived context evidence expires.
  if e.status='done' then return e.result_id; end if;
  if e.status <> 'running' or e.lease_until is null or e.lease_until <= clock_timestamp()
    or e.context_token is distinct from p_token
    or private.p3_source_enrolled(e.source_table,e.source_id) is not true
    or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
    or not exists (select from private.source_revisions v where v.source_table=e.source_table
      and v.source_id=e.source_id and v.revision=e.source_version and not v.deleted)
  then raise exception 'STALE_CONTEXT'; end if;

  body := private.extraction_record(e.source_table,e.source_id)->>'content';
  if body is null or p_plan->>'type' is distinct from 'shared_fact'
     or p_plan->>'concise_content' is distinct from body then raise exception 'INVALID_MEMORY'; end if;
  basis := p_plan->'factual_basis';
  excerpt := basis->0->>'quote';
  if jsonb_typeof(basis) is distinct from 'array' then raise exception 'INVALID_EVIDENCE'; end if;
  if jsonb_array_length(basis) <> 1 or basis->0->>'source_id' is distinct from e.source_id::text
    or jsonb_typeof(basis->0->'quote') is distinct from 'string'
    or length(btrim(excerpt)) not between 1 and 160 or position(excerpt in body)=0
  then raise exception 'INVALID_EVIDENCE'; end if;

  select m.id into mid from private.memory_units m join private.memory_sources ms on ms.memory_id=m.id
  where m.memory_type='shared_fact' and m.authorization_snapshot=e.authorization_snapshot
    and ms.source_table=e.source_table and ms.source_id=e.source_id and m.content=body
    and private.memory_unit_valid(m.id) limit 1;
  if mid is null then
    insert into private.memory_units(scope_type,owner_id,relationship_id,memory_type,content,
      authorization_snapshot,factual_basis,context_tag,confidence,valid_until,operation,confirmation_state)
    values ('shared',null,(e.authorization_snapshot->>'relationship_id')::uuid,'shared_fact',
      body,e.authorization_snapshot,basis,'joint_fact',null,
      case when e.source_table in ('lightweight_agreements','proposals') then null
           else clock_timestamp()+interval '180 days' end,'ADD','confirmed')
    returning id into mid;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version)
      values(mid,e.source_table,e.source_id,e.source_version);
    insert into private.memory_dependencies(memory_id,consent_id,consent_version)
      select mid,c.id,c.version from jsonb_to_recordset(e.authorization_snapshot->'consents') c(id uuid,version bigint);
  end if;
  update private.memory_outbox set status='done',result_id=mid where id=e.id;
  insert into private.memory_audit(operation,memory_id,status) values('fact_index',mid,'done');
  return mid;
end $$;

revoke all on function public.extraction_job_context(uuid,uuid),
  public.finish_extraction_job(uuid,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.extraction_job_context(uuid,uuid),
  public.finish_extraction_job(uuid,uuid,jsonb) to service_role;

create or replace function private.execute_account_deletion_before_p4(p_user uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
  perform private.lock_ai_state();
  perform private.execute_account_deletion_p2(p_user);
  delete from private.negotiation_memory_snapshots where owner_id=p_user or processing_epochs ? p_user::text;
  delete from private.negotiation_charges where owner_id=p_user;
end $$;

-- Preserve the existing archive and revocation rules. Change only retention of
-- the lease proof, retaining the original seven-day cutoff for terminal jobs.
do $cleanup$
declare
  ddl text := pg_get_functiondef('private.maintain_memory_batch()'::regprocedure);
  prior text := 'delete from private.extraction_snapshots where event_id in(select id from private.memory_outbox where status in (''done'',''failed'',''cancelled'') and created_at<now()-interval ''7 days'');';
  usage_cleanup text := 'delete from private.extraction_usage where day<current_date-30;';
begin
  if strpos(ddl,prior)=0 or strpos(ddl,usage_cleanup)=0 then
    raise exception 'Unexpected memory maintenance definition';
  end if;
  execute replace(replace(ddl,usage_cleanup,''),prior,
    'update private.memory_outbox set context_token=null where context_token is not null
      and status in (''done'',''failed'',''cancelled'') and created_at<now()-interval ''7 days'';');
end $cleanup$;

drop function public.claim_daily_memory_job(), public.finish_daily_memory_job(uuid,uuid,jsonb),
  public.fail_daily_memory_job(uuid,uuid,text),
  private.store_daily_memory_plan(private.memory_outbox,private.extraction_snapshots,jsonb),
  private.daily_memory_refs(private.memory_outbox,timestamptz),
  private.memory_daily_cutoff(timestamptz), private.memory_daily_scope(jsonb) restrict;

do $check$
begin
  if exists (select from pg_proc where pronamespace in ('public'::regnamespace,'private'::regnamespace)
    and prosrc ~* '\m(memory_daily_batches|extraction_usage|extraction_snapshots|claim_daily_memory_job|finish_daily_memory_job|fail_daily_memory_job|store_daily_memory_plan|daily_memory_refs|memory_daily_cutoff|memory_daily_scope)\M')
  then raise exception 'Retired daily memory path is still referenced'; end if;
end $check$;
drop table private.memory_daily_batches, private.extraction_usage, private.extraction_snapshots restrict;
notify pgrst,'reload schema';
commit;
