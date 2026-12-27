begin;
set local lock_timeout='4s';
-- Each shared-only stage already checks that the current source revision is
-- present and not deleted, and compares its live authorization to the non-null
-- shared snapshot. Those checks include the revision and authorization gates
-- from p3_source_enrolled. Keep its shared-source allowlist here and evaluate
-- authorization once per stage, never reuse it across calls or lease retries.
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
    if (e.source_table in ('relationship_wish_cards','lightweight_agreements','proposals')) is not true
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
    or (e.source_table in ('relationship_wish_cards','lightweight_agreements','proposals')) is not true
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
    or (e.source_table in ('relationship_wish_cards','lightweight_agreements','proposals')) is not true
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
    insert into private.memory_dependencies(memory_id,consent_id,dependency_version)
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

notify pgrst,'reload schema';
commit;
