begin;

-- Retire legacy daily-outbox queue entries (`personal` and `shared_pattern`) that were
-- previously consumed by removed Edge Functions (`claim_daily_memory_job`).
-- Personal cross-source consolidation is now driven directly by the Python agent-server
-- off-peak worker via `get_memory_consolidation_candidates`, while `private.memory_outbox`
-- remains active only for:
--   1. `event_type = 'purge'` (consumed by `purge_memory_batch`)
--   2. `event_type = 'upsert' AND scope_type = 'shared' AND p3_kind = 'extract'`
--      (deterministic shared-fact indexing consumed by `claim_extraction_job`).

create or replace function private.enqueue_memory_source_p0(p_table text, p_source uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare a jsonb; rev bigint;
begin
 a := private.memory_source_authorization(p_table, p_source);
 if a is null or coalesce(a->>'scope_type', '') <> 'shared' then return; end if;
 select revision into rev from private.source_revisions where source_table = p_table and source_id = p_source;
 if exists(
   select 1 from private.memory_units m
   join private.memory_sources ms on ms.memory_id = m.id
   where m.lifecycle_state = 'active' and m.content is not null and m.authorization_snapshot = a
     and ms.source_table = p_table and ms.source_id = p_source and ms.source_version = rev
 ) then return; end if;
 insert into private.memory_outbox(event_type, source_table, source_id, source_version, generation_key, authorization_snapshot)
 values('upsert', p_table, p_source, rev, p_table || ':' || p_source || ':' || rev || ':' || md5(a::text), a)
 on conflict do nothing;
end $$;

create or replace function private.comparison_memory_changed()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare child record; s record; a jsonb; generation text;
begin
 if TG_OP = 'UPDATE' then
  if new.version = old.version and new.content is not distinct from old.content and new.lifecycle_state = old.lifecycle_state then
   return null;
  end if;
  if new.content is not distinct from old.content and old.lifecycle_state in ('active', 'paused') and new.lifecycle_state in ('active', 'paused') then
   update private.memory_comparison_dependencies set input_version = new.version where input_memory_id = old.id;
   return null;
  end if;
 end if;
 generation := old.id::text || ':' || case when TG_OP = 'DELETE' then 'deleted' else new.version::text end;
 for child in
  select m.id from private.memory_comparison_dependencies d
  join private.memory_units m on m.id = d.memory_id
  where d.input_memory_id = old.id and m.lifecycle_state in ('active', 'paused')
 loop
  perform private.invalidate_memory(child.id);
  for s in
   select ms.*, v.revision from private.memory_sources ms
   join private.source_revisions v on v.source_table = ms.source_table and v.source_id = ms.source_id
   where ms.memory_id = child.id and not v.deleted
  loop
   a := private.memory_source_authorization(s.source_table, s.source_id);
   if a is not null and coalesce(a->>'scope_type', '') = 'shared' then
    insert into private.memory_outbox(event_type, source_table, source_id, source_version, generation_key, authorization_snapshot)
    values('upsert', s.source_table, s.source_id, s.revision, s.source_table || ':' || s.source_id || ':' || s.revision || ':' || md5(a::text) || ':comparison:' || generation, a)
    on conflict do nothing;
   end if;
  end loop;
 end loop;
 if TG_OP = 'DELETE' then return old; end if;
 return null;
end $$;

create or replace function private.queue_memory_survivors()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare v record; a jsonb;
begin
 if TG_OP <> 'UPDATE' then return null; end if;
 for v in
  select distinct r.* from private.memory_sources s
  join private.memory_sources other on other.memory_id = s.memory_id
  join private.source_revisions r on r.source_table = other.source_table and r.source_id = other.source_id
  where s.source_table = new.source_table and s.source_id = new.source_id
    and (r.source_table, r.source_id) <> (new.source_table, new.source_id)
    and not r.deleted
 loop
  a := private.memory_source_authorization(v.source_table, v.source_id);
  if a is not null and coalesce(a->>'scope_type', '') = 'shared' then
   insert into private.memory_outbox(event_type, source_table, source_id, source_version, generation_key, authorization_snapshot)
   values('upsert', v.source_table, v.source_id, v.revision, v.source_table || ':' || v.source_id || ':' || v.revision || ':' || md5(a::text) || ':survivor:' || new.source_id || ':' || new.revision, a)
   on conflict do nothing;
  end if;
 end loop;
 return null;
end $$;

create or replace function public.finish_extraction_job(p_event uuid, p_token uuid, p_plan jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare e private.memory_outbox; s private.extraction_snapshots; data jsonb; basis jsonb; c jsonb; mid uuid; body text;
begin
 perform private.lock_ai_state();
 select * into e from private.memory_outbox where id = p_event and lease_token = p_token for update;
 if not found then raise exception 'FORBIDDEN'; end if;
 if e.authorization_snapshot->>'scope_type' <> 'shared' or e.p3_kind <> 'extract' then raise exception 'DAILY_JOB_REQUIRED'; end if;
 if e.status = 'done' then return e.result_id; end if;
 if e.status <> 'running' or e.lease_until <= clock_timestamp() or private.p3_source_enrolled(e.source_table, e.source_id) is not true
  or private.memory_source_authorization(e.source_table, e.source_id) is distinct from e.authorization_snapshot
  or not exists(select 1 from private.source_revisions where source_table = e.source_table and source_id = e.source_id and revision = e.source_version and not deleted)
 then raise exception 'STALE_CONTEXT'; end if;
 select * into s from private.extraction_snapshots where event_id = p_event and token = p_token;
 if not found then raise exception 'STALE_CONTEXT'; end if;
 data := private.extraction_record(e.source_table, e.source_id);
 body := data->>'content';
 basis := p_plan->'factual_basis';
 if p_plan->>'type' is distinct from 'shared_fact' or p_plan->>'concise_content' is distinct from body then raise exception 'INVALID_MEMORY'; end if;
 if jsonb_typeof(basis) is distinct from 'array' or jsonb_array_length(basis) <> 1 or basis->0->>'source_id' is distinct from e.source_id::text
  or length(btrim(basis->0->>'quote')) not between 1 and 160 or position(basis->0->>'quote' in body) = 0 then raise exception 'INVALID_EVIDENCE'; end if;
 select m.id into mid from private.memory_units m
 join private.memory_sources ms on ms.memory_id = m.id
 where m.memory_type = 'shared_fact'
   and m.authorization_snapshot = e.authorization_snapshot
   and ms.source_table = e.source_table
   and ms.source_id = e.source_id
   and m.content = body
   and private.memory_unit_valid(m.id)
 limit 1;
 if mid is null then
  insert into private.memory_units(scope_type, owner_id, relationship_id, memory_type, content, authorization_snapshot, factual_basis, context_tag, confidence, valid_until, operation, confirmation_state)
  values('shared', null, (e.authorization_snapshot->>'relationship_id')::uuid, 'shared_fact', body, e.authorization_snapshot, basis, 'joint_fact', null,
   case when e.source_table in ('lightweight_agreements', 'proposals') then null else clock_timestamp() + interval '180 days' end, 'ADD', 'confirmed')
  returning id into mid;
  insert into private.memory_sources values(mid, e.source_table, e.source_id, e.source_version);
  for c in select * from jsonb_array_elements(e.authorization_snapshot->'consents') loop
   insert into private.memory_dependencies values(mid, (c->>'id')::uuid, (c->>'version')::bigint);
  end loop;
 end if;
 update private.memory_outbox set status = 'done', result_id = mid where id = p_event;
 insert into private.memory_audit(operation, memory_id, status) values('fact_index', mid, 'done');
 return mid;
end $$;

-- Cancel orphaned legacy daily-consolidation / shared_pattern queue rows without touching user data or memories.
update private.memory_outbox
set status = 'cancelled', lease_token = null, lease_until = null
where status in ('pending', 'running')
  and event_type = 'upsert'
  and (
    coalesce(authorization_snapshot->>'scope_type', '') <> 'shared'
    or p3_kind <> 'extract'
  );

revoke all on function
  private.enqueue_memory_source_p0(text, uuid),
  private.comparison_memory_changed(),
  private.queue_memory_survivors()
from public, anon, authenticated, service_role;

revoke all on function public.finish_extraction_job(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.finish_extraction_job(uuid, uuid, jsonb) to service_role;

commit;
