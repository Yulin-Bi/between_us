-- Carry only verified evidence and versioned comparison links to user review.
-- Keep the existing RPC, ticket validation, rollback and ACL boundaries.
begin;
set local lock_timeout='4s';

create or replace function private.insert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb,
  p_existing_memory_refs jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_verified_refs jsonb := '[]'::jsonb;
  v_primary_auth jsonb := null;
  v_all_consents jsonb := '[]'::jsonb;
  v_ref jsonb;
  v_ref_table text;
  v_ref_id uuid;
  v_ref_rev bigint;
  v_cur_rev bigint;
  v_cur_auth jsonb;
  v_mem_ref jsonb;
  v_mem_id uuid;
  v_mem_ver bigint;
  v_cur_mem_ver bigint;
  x jsonb;
  c jsonb;
  raw_type text;
  mapped_type text;
  mapped_tag text;
  body text;
  basis jsonb;
  ev jsonb;
  evidence_content text;
  linked_id uuid;
  linked_version bigint;
  op text;
  mid uuid;
  inserted_count integer := 0;
  valid_duplicate boolean := false;
  relevant_relationship uuid;
begin
  if p_owner is null or jsonb_typeof(p_candidates) is distinct from 'array' then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_owner) then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Strictly require a non-empty source snapshot; NO legacy fallback allowed.
  if p_source_refs is null or jsonb_typeof(p_source_refs) is distinct from 'array' or jsonb_array_length(p_source_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  for v_ref in select * from jsonb_array_elements(p_source_refs) loop
    v_ref_table := v_ref->>'table';
    begin
      v_ref_id := (v_ref->>'id')::uuid;
      v_ref_rev := (v_ref->>'revision')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_ref_table not in ('personal_items', 'private_notes') or v_ref_id is null or v_ref_rev is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select s.revision, private.memory_source_authorization(s.source_table, s.source_id)
      into v_cur_rev, v_cur_auth
      from private.source_revisions s
     where s.owner_id = p_owner
       and s.source_table = v_ref_table
       and s.source_id = v_ref_id
       and s.deleted is false;

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null
       or v_cur_auth is distinct from v_ref->'authorization' then
      raise exception 'STALE_CONTEXT';
    end if;

    if v_primary_auth is null then
      v_primary_auth := v_cur_auth;
    end if;
    v_all_consents := v_all_consents || coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := v_verified_refs || jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev, 'authorization', v_cur_auth)
    );
  end loop;

  -- Re-verify EVERY existing memory that entered the LLM prompt (id + version + validity).
  if jsonb_typeof(p_existing_memory_refs) is distinct from 'array' then
    raise exception 'STALE_CONTEXT';
  end if;
  for v_mem_ref in select * from jsonb_array_elements(p_existing_memory_refs) loop
    begin
      v_mem_id := (v_mem_ref->>'id')::uuid;
      v_mem_ver := (v_mem_ref->>'version')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_mem_id is null or v_mem_ver is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select m.version
      into v_cur_mem_ver
      from private.memory_units m
     where m.id = v_mem_id
       and m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state in ('confirmed', 'candidate')
       and private.memory_unit_valid(m.id) is true;

    if not found or v_cur_mem_ver is distinct from v_mem_ver then
      raise exception 'STALE_CONTEXT';
    end if;
  end loop;

  if v_primary_auth is null or jsonb_array_length(v_verified_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  -- A single space can be recorded on the unit. Cross-space conclusions
  -- remain personal and are excluded from any one relationship's chat.
  select case when count(distinct r) = 1 then (array_agg(r) filter(where r is not null))[1] end
    into relevant_relationship
    from (select (ref->'authorization'->>'relationship_id')::uuid r
          from jsonb_array_elements(v_verified_refs) ref) a;

  if jsonb_array_length(p_candidates)>5 then raise exception 'INVALID_MEMORY';end if;
  for x in select * from jsonb_array_elements(p_candidates) loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      raise exception 'INVALID_MEMORY';
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      raise exception 'INVALID_MEMORY';
    end if;

    raw_type := coalesce(x->>'memory_type', 'habit_pattern');
    mapped_type := case raw_type
      when 'life_goal' then 'goal'
      when 'preference' then 'preference'
      else 'pattern'
    end;
    mapped_tag := case raw_type
      when 'life_goal' then 'goal'
      when 'emotional_trigger' then 'emotion_pattern'
      when 'relationship_style' then 'communication'
      when 'preference' then 'care'
      else 'event'
    end;
    -- Legacy callers have no source alias. Never attach their unverified
    -- text to the first record. A proposed replacement always needs evidence.
    basis := '[]'::jsonb;
    if x ? 'evidence' then
      if jsonb_typeof(x->'evidence') is distinct from 'array'
         or jsonb_array_length(x->'evidence') not between 1 and 3 then
        raise exception 'INVALID_MEMORY';
      end if;
      for ev in select * from jsonb_array_elements(x->'evidence') loop
        if jsonb_typeof(ev->'quote') is distinct from 'string'
           or length(btrim(ev->>'quote')) not between 2 and 80
           or not exists (
             select from jsonb_array_elements(v_verified_refs) ref
             where ref->>'table'=ev->>'table' and ref->>'id'=ev->>'id'
           ) then raise exception 'INVALID_MEMORY';
        end if;
        if ev->>'table'='personal_items' then
          select content into evidence_content from public.personal_items
            where id=(ev->>'id')::uuid and owner_id=p_owner;
        else
          select content into evidence_content from public.private_notes
            where id=(ev->>'id')::uuid and owner_id=p_owner;
        end if;
        if coalesce(strpos(evidence_content,ev->>'quote'),0)=0 then
          raise exception 'INVALID_MEMORY';
        end if;
        basis := basis || jsonb_build_object('source_id',ev->>'id','quote',ev->>'quote');
      end loop;
    end if;

    op := 'ADD';
    linked_id := null;
    linked_version := null;
    if x ? 'related_memory' or x ? 'related_memory_version' then
      if basis='[]'::jsonb or not exists (
        select from jsonb_array_elements(p_existing_memory_refs) ref
        where ref->>'id'=x->>'related_memory' and ref->>'version'=x->>'related_memory_version'
      ) then raise exception 'STALE_CONTEXT';end if;
      -- A model can flag a change, never alter the previous entry. Offer the
      -- existing explicit replace action only when manage_memory permits it.
      -- Cross-scope, profile or incompatible comparisons stay independent.
      op := 'REVIEW_REQUIRED';
      select m.id,m.version into linked_id,linked_version
      from private.memory_units m
      where m.id=(x->>'related_memory')::uuid and m.version=(x->>'related_memory_version')::bigint
        and m.owner_id=p_owner and m.scope_type='personal'
        and m.relationship_id is not distinct from relevant_relationship
        and m.memory_type=mapped_type and m.context_tag is not distinct from mapped_tag
        and not exists(select from private.memory_sources ms
                       where ms.memory_id=m.id and ms.source_table='profile_entries');
    end if;

    -- A duplicate is a valid no-op only after validating its references.
    if exists (
      select 1
      from private.memory_units m
      where m.scope_type = 'personal'
        and m.owner_id = p_owner
        and m.lifecycle_state = 'active'
        and m.confirmation_state in ('confirmed', 'candidate')
        and m.content is not null and m.relationship_id is not distinct from relevant_relationship
        and private.portrait_in_scope(m.id,p_owner,relevant_relationship,'personal_chat')
        and lower(btrim(m.content)) = lower(body)
        and private.memory_unit_valid(m.id)
    ) then
      valid_duplicate := true;
      continue;
    end if;

    insert into private.memory_units (
      scope_type,
      owner_id,
      relationship_id,
      memory_type,
      content,
      authorization_snapshot,
      factual_basis,
      context_tag,
      confidence,
      valid_until,
      operation,
      related_memory,
      related_memory_version,
      confirmation_state,
      lifecycle_state
    )
    values (
      'personal',
      p_owner,
      relevant_relationship,
      mapped_type,
      body,
      v_primary_auth,
      basis,
      mapped_tag,
      0.85,
      clock_timestamp() + interval '180 days',
      op,
      linked_id,
      linked_version,
      'candidate',
      'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(v_verified_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version, source_authorization)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint, v_ref->'authorization')
      on conflict do nothing;
    end loop;

    for c in select * from jsonb_array_elements(v_all_consents) loop
      insert into private.memory_dependencies (memory_id, consent_id, dependency_version)
      values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
      on conflict do nothing;
    end loop;

    insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
    select mid, ref.id, ref.version
    from jsonb_to_recordset(p_existing_memory_refs) as ref(id uuid, version bigint)
    on conflict do nothing;

    insert into private.memory_audit (operation, memory_id, status)
    values (op, mid, 'done');

    if private.memory_unit_valid(mid) is not true then raise exception 'STALE_CONTEXT';end if;
    inserted_count := inserted_count + 1;
  end loop;

  -- An explicitly empty or deduplicated result is valid. A malformed
  -- non-empty result must not consume the source cursor in the outer RPC.
  if inserted_count=0 and not valid_duplicate and jsonb_array_length(p_candidates)>0 then
    raise exception 'INVALID_MEMORY';
  end if;
  return inserted_count;
end $$;

-- An approved replacement must survive archiving the comparison entry,
-- but still expire on removal of ANY parent source or consent. A personal
-- memo and a mood note may have different grants even in the same batch.
create or replace function private.materialize_memory_inputs(p_id uuid)
returns void language plpgsql security definer set search_path='' as $$
begin
  with recursive inputs(id) as (
    select input_memory_id from private.memory_comparison_dependencies where memory_id=p_id
    union select e.input_memory_id from private.memory_comparison_dependencies e join inputs i on e.memory_id=i.id
  ), copied as (
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select p_id,s.source_table,s.source_id,s.source_version,coalesce(s.source_authorization,m.authorization_snapshot)
      from inputs i join private.memory_sources s on s.memory_id=i.id
      join private.memory_units m on m.id=i.id
      on conflict do nothing
  )
  insert into private.memory_dependencies(memory_id,consent_id,dependency_version)
    select p_id,d.consent_id,d.dependency_version
    from inputs i join private.memory_dependencies d on d.memory_id=i.id
    where d.consent_id is not null
    on conflict do nothing;
  delete from private.memory_comparison_dependencies where memory_id=p_id;
  if private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
end $$;

revoke all on function private.insert_cross_source_memory_candidates(uuid,jsonb,jsonb,jsonb),
  private.materialize_memory_inputs(uuid) from public,anon,authenticated,service_role;

commit;
