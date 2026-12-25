-- Phase 2 memory system upgrade:
-- 1) Cross-domain atomic batch forget (`op='forget_batch'`, up to 6 targets) and
--    cross-category personal forget in `private.apply_chat_memory` + `public.finish_chat_request`
--    + `public.find_chat_memory` (eliminating all 4 ghost-memory blind spots of B3 while
--    strictly blocking `shared` facts and other users' records).
-- 2) Cross-category conflict linking (`related_memory` / `replace`), conflict metadata
--    (`conflict_kind`, `conflict_reason`), and manual-edit protection (`user_authored`)
--    on `private.memory_units`, `public.correct_memory`, `public.manage_memory`,
--    `private.insert_cross_source_memory_candidates`, `public.list_cross_source_candidates`,
--    and `public.personal_portraits` (fixing B5).
-- 3) Unified zero-plaintext PostgreSQL memory & privacy audit schema extension on
--    `private.memory_audit`, automatic chat-memory audit emission, and service-only
--    `public.record_memory_audit` RPC.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- ============================================================================
-- 1. Schema extensions (strictly additive & backward-compatible)
-- ============================================================================
alter table private.memory_units
  add column if not exists conflict_kind text,
  add column if not exists conflict_reason text,
  add column if not exists user_authored boolean not null default false;

do $$
begin
  if not exists (
    select 1 from pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_conflict_kind_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_conflict_kind_check
      check (
        conflict_kind is null
        or conflict_kind in (
          'temporal_correction',
          'factual_conflict',
          'both_valid_different_scope',
          'complementary'
        )
      );
  end if;

  if not exists (
    select 1 from pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_conflict_reason_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_conflict_reason_check
      check (
        conflict_reason is null
        or (
          length(btrim(conflict_reason)) between 1 and 200
          and conflict_reason !~ '[[:cntrl:]]'
        )
      );
  end if;
end $$;

update private.memory_units
   set user_authored = true
 where operation = 'USER_CORRECTION'
   and not user_authored;

alter table private.memory_audit
  add column if not exists scope_type text,
  add column if not exists relationship_id uuid,
  add column if not exists layer text,
  add column if not exists decision text,
  add column if not exists reason_code text,
  add column if not exists request_id uuid,
  add column if not exists detail jsonb not null default '{}'::jsonb;

do $$
begin
  if not exists (
    select 1 from pg_constraint
     where conrelid = 'private.memory_audit'::regclass
       and conname = 'memory_audit_scope_type_check'
  ) then
    alter table private.memory_audit
      add constraint memory_audit_scope_type_check
      check (
        scope_type is null
        or scope_type in ('personal', 'shared', 'all', 'admin', 'system')
      );
  end if;

  if not exists (
    select 1 from pg_constraint
     where conrelid = 'private.memory_audit'::regclass
       and conname = 'memory_audit_decision_check'
  ) then
    alter table private.memory_audit
      add constraint memory_audit_decision_check
      check (
        decision is null
        or decision in ('allow', 'deny', 'block', 'observe', 'degraded')
      );
  end if;

  if not exists (
    select 1 from pg_constraint
     where conrelid = 'private.memory_audit'::regclass
       and conname = 'memory_audit_detail_object_check'
  ) then
    alter table private.memory_audit
      add constraint memory_audit_detail_object_check
      check (jsonb_typeof(detail) = 'object');
  end if;
end $$;

create index if not exists memory_audit_actor_created
  on private.memory_audit(actor_id, created_at desc)
  where actor_id is not null;

-- ============================================================================
-- 2. Service-only unified audit RPC
-- ============================================================================
create or replace function public.record_memory_audit(
  p_actor uuid,
  p_operation text,
  p_memory_id uuid default null,
  p_purpose text default null,
  p_status text default 'ok',
  p_scope_type text default null,
  p_relationship_id uuid default null,
  p_layer text default null,
  p_decision text default null,
  p_reason_code text default null,
  p_request_id uuid default null,
  p_detail jsonb default '{}'::jsonb
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  clean_op text := btrim(coalesce(p_operation, ''));
  clean_status text := btrim(coalesce(p_status, 'ok'));
  clean_purpose text := nullif(btrim(coalesce(p_purpose, '')), '');
  clean_scope text := nullif(btrim(coalesce(p_scope_type, '')), '');
  clean_layer text := nullif(btrim(coalesce(p_layer, '')), '');
  clean_decision text := nullif(btrim(coalesce(p_decision, '')), '');
  clean_reason text := nullif(btrim(coalesce(p_reason_code, '')), '');
  clean_detail jsonb := coalesce(p_detail, '{}'::jsonb);
  aid uuid;
begin
  if length(clean_op) not between 1 and 64 or clean_op ~ '[[:cntrl:]]'
     or length(clean_status) not between 1 and 64 or clean_status ~ '[[:cntrl:]]'
     or (clean_purpose is not null and (length(clean_purpose) > 64 or clean_purpose ~ '[[:cntrl:]]'))
     or (clean_scope is not null and clean_scope not in ('personal', 'shared', 'all', 'admin', 'system'))
     or (clean_layer is not null and (length(clean_layer) > 32 or clean_layer ~ '[[:cntrl:]]'))
     or (clean_decision is not null and clean_decision not in ('allow', 'deny', 'block', 'observe', 'degraded'))
     or (clean_reason is not null and (length(clean_reason) > 64 or clean_reason ~ '[[:cntrl:]]'))
     or jsonb_typeof(clean_detail) is distinct from 'object'
     or pg_catalog.pg_column_size(clean_detail) > 16384
  then
    raise exception 'INVALID_INPUT';
  end if;

  insert into private.memory_audit(
    actor_id,
    operation,
    memory_id,
    purpose,
    status,
    scope_type,
    relationship_id,
    layer,
    decision,
    reason_code,
    request_id,
    detail
  ) values (
    p_actor,
    clean_op,
    p_memory_id,
    clean_purpose,
    clean_status,
    clean_scope,
    p_relationship_id,
    clean_layer,
    clean_decision,
    clean_reason,
    p_request_id,
    clean_detail
  )
  returning id into aid;

  return aid;
end $$;

revoke all on function public.record_memory_audit(
  uuid, text, uuid, text, text, text, uuid, text, text, text, uuid, jsonb
) from public, anon, authenticated;
grant execute on function public.record_memory_audit(
  uuid, text, uuid, text, text, text, uuid, text, text, text, uuid, jsonb
) to service_role;

-- ============================================================================
-- 3. Cross-domain atomic batch forget in apply_chat_memory + finish_chat_request
--    + expanded find_chat_memory beyond 32 rows
-- ============================================================================
create or replace function private.apply_chat_memory(
  s private.chat_input_snapshots,
  p_message text,
  p_action jsonb
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  op text := p_action->>'op';
  raw_body jsonb;
  body text;
  target uuid;
  prior_version bigint;
  matching uuid;
  link private.chat_memory_links;
  raw_targets jsonb;
  elem jsonb;
  elem_id uuid;
  elem_ver bigint;
  forget_ids uuid[] := '{}';
  forget_versions bigint[] := '{}';
  ordered_target record;
  m private.memory_units;
  is_chat_source boolean;
begin
  if jsonb_typeof(p_action) is distinct from 'object'
     or op is null
     or op not in ('remember', 'update', 'forget', 'forget_batch')
     or p_action - array['op', 'content', 'quote', 'target', 'version', 'targets', 'grantVersion', 'subject'] <> '{}'::jsonb
  then
    raise exception 'INVALID_INPUT';
  end if;

  if not s.allow_personal_recall or s.result_user is null then
    raise exception 'STALE_CONTEXT';
  end if;

  if op in ('remember', 'update') then
    if s.chat_memory_version is null
       or not exists (
         select from private.chat_memory_settings g
          where g.owner_id = s.owner_id
            and g.enabled
            and g.version = s.chat_memory_version
       )
       or p_action->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
    then
      raise exception 'STALE_CONTEXT';
    end if;
  else
    -- For forget / forget_batch: if chat memory was enabled at turn start, verify
    -- its grant version did not change; if chat memory was disabled, allow forgetting
    -- offline personal portraits only when grantVersion is null/omitted.
    if s.chat_memory_version is not null then
      if not exists (
           select from private.chat_memory_settings g
            where g.owner_id = s.owner_id
              and g.enabled
              and g.version = s.chat_memory_version
         )
         or p_action->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
      then
        raise exception 'STALE_CONTEXT';
      end if;
    elsif p_action ? 'grantVersion' and jsonb_typeof(p_action->'grantVersion') <> 'null' then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  if p_action ? 'content' and p_action ? 'quote' then
    raise exception 'INVALID_INPUT';
  end if;
  raw_body := case when p_action ? 'content' then p_action->'content' else p_action->'quote' end;

  if op in ('forget', 'forget_batch') then
    if raw_body is not null and jsonb_typeof(raw_body) <> 'null' then
      if jsonb_typeof(raw_body) is distinct from 'string' then
        raise exception 'INVALID_INPUT';
      end if;
      body := btrim(raw_body #>> '{}');
      if length(body) not between 1 and 300
         or body !~ '[^[:space:]]'
         or body ~ '[[:cntrl:]]'
      then
        raise exception 'INVALID_INPUT';
      end if;
    end if;
    if p_action ? 'subject' then
      raise exception 'INVALID_INPUT';
    end if;
  else
    if raw_body is null or jsonb_typeof(raw_body) is distinct from 'string' then
      raise exception 'INVALID_INPUT';
    end if;
    body := btrim(raw_body #>> '{}');
    if length(body) not between 2 and 300
       or body !~ '[^[:space:]]'
       or body ~ '[[:cntrl:]]'
    then
      raise exception 'INVALID_INPUT';
    end if;
  end if;

  if op = 'remember' then
    if p_action->>'target' is not null
       or p_action->>'version' is not null
       or (p_action ? 'targets' and jsonb_typeof(p_action->'targets') <> 'null')
       or p_action ? 'subject'
    then
      raise exception 'INVALID_INPUT';
    end if;
  elsif op = 'update' then
    if (p_action ? 'targets' and jsonb_typeof(p_action->'targets') <> 'null')
       or jsonb_typeof(p_action->'target') is distinct from 'string'
       or jsonb_typeof(p_action->'version') is distinct from 'number'
       or p_action->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       or p_action->>'version' !~ '^[1-9][0-9]{0,17}$'
    then
      raise exception 'INVALID_INPUT';
    end if;
    target := (p_action->>'target')::uuid;
    prior_version := (p_action->>'version')::bigint;
    if not exists (
         select from private.memory_context_snapshots snap
          where snap.id = s.memory_snapshot
            and snap.scene = 'personal_chat'
            and snap.owner_id = s.owner_id
            and snap.relationship_id = s.relationship_id
            and snap.expires_at > clock_timestamp()
            and snap.items @> jsonb_build_array(jsonb_build_object('id', target, 'version', prior_version))
       )
       or not exists (
         select from private.memory_units u
          where u.id = target
            and u.version = prior_version
            and u.context_tag = 'chat'
            and u.owner_id = s.owner_id
            and u.relationship_id = s.relationship_id
            and u.scope_type = 'personal'
            and u.lifecycle_state = 'active'
            and u.confirmation_state = 'confirmed'
            and private.chat_memory_allowed(u.id, s.owner_id, s.relationship_id)
            and private.memory_unit_valid(u.id)
       )
    then
      raise exception 'STALE_CONTEXT';
    end if;
    link := private.prepare_chat_link(s.owner_id, s.relationship_id, target, prior_version, p_action);
  elsif op = 'forget' then
    if (p_action ? 'targets' and jsonb_typeof(p_action->'targets') <> 'null')
       or jsonb_typeof(p_action->'target') is distinct from 'string'
       or jsonb_typeof(p_action->'version') is distinct from 'number'
       or p_action->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       or p_action->>'version' !~ '^[1-9][0-9]{0,17}$'
    then
      raise exception 'INVALID_INPUT';
    end if;
    target := (p_action->>'target')::uuid;
    prior_version := (p_action->>'version')::bigint;
    forget_ids := array[target];
    forget_versions := array[prior_version];
  else
    -- op = 'forget_batch'
    if p_action->>'target' is not null or p_action->>'version' is not null then
      raise exception 'INVALID_INPUT';
    end if;
    raw_targets := p_action->'targets';
    if raw_targets is null
       or jsonb_typeof(raw_targets) is distinct from 'array'
       or jsonb_array_length(raw_targets) not between 1 and 6
    then
      raise exception 'INVALID_INPUT';
    end if;
    for elem in select * from jsonb_array_elements(raw_targets) loop
      if jsonb_typeof(elem) is distinct from 'object'
         or elem - array['id', 'version'] <> '{}'::jsonb
         or jsonb_typeof(elem->'id') is distinct from 'string'
         or jsonb_typeof(elem->'version') is distinct from 'number'
         or elem->>'id' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
         or elem->>'version' !~ '^[1-9][0-9]{0,17}$'
      then
        raise exception 'INVALID_INPUT';
      end if;
      elem_id := (elem->>'id')::uuid;
      elem_ver := (elem->>'version')::bigint;
      if elem_id = any(forget_ids) then
        raise exception 'INVALID_INPUT';
      end if;
      forget_ids := array_append(forget_ids, elem_id);
      forget_versions := array_append(forget_versions, elem_ver);
    end loop;
  end if;

  -- Atomic forget / forget_batch: validate & lock EVERY target in deterministic
  -- order before mutating any row. Strictly forbids shared facts and other users.
  if op in ('forget', 'forget_batch') then
    if s.memory_snapshot is null then
      raise exception 'STALE_CONTEXT';
    end if;

    for ordered_target in
      select t.id as tgt_id, t.ver as tgt_ver
        from unnest(forget_ids, forget_versions) as t(id, ver)
       order by t.id
    loop
      if not exists (
           select from private.memory_context_snapshots snap
            where snap.id = s.memory_snapshot
              and snap.scene = 'personal_chat'
              and snap.owner_id = s.owner_id
              and snap.relationship_id = s.relationship_id
              and snap.expires_at > clock_timestamp()
              and snap.items @> jsonb_build_array(
                jsonb_build_object('id', ordered_target.tgt_id, 'version', ordered_target.tgt_ver)
              )
         )
      then
        raise exception 'STALE_CONTEXT';
      end if;

      select * into m
        from private.memory_units u
       where u.id = ordered_target.tgt_id
         for update;

      if not found
         or m.version is distinct from ordered_target.tgt_ver
         or m.owner_id is distinct from s.owner_id
         or m.scope_type <> 'personal'
         or m.lifecycle_state <> 'active'
         or m.confirmation_state <> 'confirmed'
         or (m.relationship_id is not null and m.relationship_id is distinct from s.relationship_id)
         or exists (
           select from private.memory_sources ms
            where ms.memory_id = m.id
              and ms.source_table = 'profile_entries'
         )
         or private.memory_unit_valid(m.id) is not true
      then
        raise exception 'STALE_CONTEXT';
      end if;

      is_chat_source := (m.context_tag = 'chat')
        or exists (
          select from private.memory_sources ms
           where ms.memory_id = m.id
             and ms.source_table = 'agent_messages'
        );

      if is_chat_source then
        if s.chat_memory_version is null
           or m.relationship_id is distinct from s.relationship_id
           or private.chat_memory_allowed(m.id, s.owner_id, s.relationship_id) is not true
        then
          raise exception 'STALE_CONTEXT';
        end if;
      else
        if private.portrait_in_scope(m.id, s.owner_id, s.relationship_id, 'personal_chat') is not true then
          raise exception 'STALE_CONTEXT';
        end if;
      end if;
    end loop;

    -- All targets verified & locked; now retire each target cleanly.
    for ordered_target in
      select t.id as tgt_id
        from unnest(forget_ids) as t(id)
       order by t.id
    loop
      select * into strict m
        from private.memory_units u
       where u.id = ordered_target.tgt_id;

      is_chat_source := (m.context_tag = 'chat')
        or exists (
          select from private.memory_sources ms
           where ms.memory_id = m.id
             and ms.source_table = 'agent_messages'
        );

      -- Close historical dialogue context_artifacts (and all transitive descendants)
      -- for chat-originated memories to eliminate conversation-context ghosts.
      if is_chat_source then
        with recursive affected(kind, id) as (
          select 'agent_message'::text, ms.source_id
            from private.memory_sources ms
           where ms.memory_id = m.id
             and ms.source_table = 'agent_messages'
          union
          select d.artifact_kind, d.artifact_id
            from private.context_dependencies d
           where d.dependency_kind = 'memory'
             and d.dependency_table = 'memory_units'
             and d.dependency_id = m.id
          union
          select d.artifact_kind, d.artifact_id
            from affected a
            join private.context_dependencies d
              on d.dependency_kind = 'artifact'
             and d.dependency_table = a.kind
             and d.dependency_id = a.id
        )
        update private.context_artifacts c
           set context_allowed = false
          from affected a
         where c.artifact_kind = a.kind
           and c.artifact_id = a.id
           and c.owner_id = s.owner_id
           and c.context_allowed;
      end if;

      -- Suppress originating sources & advance forget_epoch so offline consolidation
      -- cannot resurrect the forgotten memory from the same source records.
      insert into private.memory_suppressions(owner_id, source_table, source_id)
      select s.owner_id, ms.source_table, ms.source_id
        from private.memory_sources ms
       where ms.memory_id = m.id
      on conflict do nothing;

      update private.source_revisions v
         set forget_epoch = v.forget_epoch + 1
        from private.memory_sources ms
       where ms.memory_id = m.id
         and ms.source_table = v.source_table
         and ms.source_id = v.source_id;

      -- Mark explicitly archived/FORGET and advance version (triggers prune_memory_unit_vector_trg).
      update private.memory_units
         set lifecycle_state = 'archived',
             operation = 'FORGET',
             version = version + 1,
             updated_at = clock_timestamp()
       where id = m.id;

      perform private.invalidate_context('memory', 'memory_units', m.id);

      insert into private.memory_outbox(event_type, memory_id, generation_key)
      values ('purge', m.id, m.id::text)
      on conflict do nothing;

      -- Queue an immediate vector-prune ticket for vector-indexed offline personal portraits
      -- (chat memories stay excluded from private.vector_changes).
      if not is_chat_source then
        insert into private.vector_changes(memory_id, route_id, available_at)
        values (m.id, s.owner_id, clock_timestamp())
        on conflict (memory_id) do update
           set ticket = gen_random_uuid(),
               available_at = clock_timestamp(),
               route_id = excluded.route_id;
      end if;
    end loop;

    -- Keep both messages in the visible transcript, but exclude this forget turn
    -- from future model history so forgotten subjects do not re-enter context.
    update private.context_artifacts
       set context_allowed = false
     where artifact_kind = 'agent_message'
       and owner_id = s.owner_id
       and artifact_id in (s.result_user, s.result_assistant);

    insert into private.memory_audit(
      actor_id,
      operation,
      memory_id,
      purpose,
      status,
      scope_type,
      relationship_id,
      layer,
      decision,
      reason_code,
      detail
    ) values (
      s.owner_id,
      op,
      case when op = 'forget' or array_length(forget_ids, 1) = 1 then forget_ids[1] end,
      'personal_chat',
      'done',
      'personal',
      s.relationship_id,
      'chat',
      'allow',
      case when op = 'forget_batch' then 'chat_forget_batch' else 'chat_forget' end,
      case when op = 'forget_batch' then
        jsonb_build_object(
          'op', op,
          'count', array_length(forget_ids, 1),
          'target_ids', to_jsonb(forget_ids)
        )
      else
        jsonb_build_object('op', op, 'count', 1)
      end
    );
    return;
  end if;

  -- op in ('remember', 'update')
  if private.chat_memory_duplicate(s.owner_id, s.relationship_id, body) then
    select u.id into matching
      from private.memory_units u
     where u.owner_id = s.owner_id
       and u.relationship_id = s.relationship_id
       and u.context_tag = 'chat'
       and u.scope_type = 'personal'
       and u.lifecycle_state = 'active'
       and u.confirmation_state = 'confirmed'
       and lower(btrim(u.content)) = lower(body)
       and private.chat_memory_allowed(u.id, s.owner_id, s.relationship_id)
       and private.memory_unit_valid(u.id)
     limit 1;
    if matching is null then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  if target is not null and target is distinct from matching then
    perform private.retire_chat_memory(s.owner_id, target, prior_version, false);
  end if;

  if matching is not null then
    insert into private.context_dependencies(
      artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
    )
    select 'agent_message', s.result_user, 'memory', 'memory_units', id, version
      from private.memory_units
     where id = matching;
  else
    matching := private.record_chat_memory(s.owner_id, s.relationship_id, s.result_user, body);
    if matching is null
       or private.chat_memory_allowed(matching, s.owner_id, s.relationship_id) is not true
       or private.memory_unit_valid(matching) is not true
    then
      raise exception 'STALE_CONTEXT';
    end if;
    if link.subject_key is not null and private.chat_link_valid(link, s.owner_id, s.relationship_id) then
      insert into private.chat_memory_links(memory_id, memory_version, anchor_id, anchor_version, subject_key)
      select id, version, link.anchor_id, link.anchor_version, link.subject_key
        from private.memory_units
       where id = matching;
    end if;
  end if;

  insert into private.memory_audit(
    actor_id,
    operation,
    memory_id,
    purpose,
    status,
    scope_type,
    relationship_id,
    layer,
    decision,
    reason_code,
    detail
  ) values (
    s.owner_id,
    op,
    matching,
    'personal_chat',
    'done',
    'personal',
    s.relationship_id,
    'chat',
    'allow',
    case when op = 'update' then 'chat_update' else 'chat_remember' end,
    jsonb_strip_nulls(
      jsonb_build_object(
        'op', op,
        'superseded_id', case when target is distinct from matching then target end
      )
    )
  );
end $$;

revoke all on function private.apply_chat_memory(private.chat_input_snapshots, text, jsonb)
  from public, anon, authenticated, service_role;

create or replace function public.finish_chat_request(
  p_owner uuid,
  p_request uuid,
  p_token uuid,
  p_message text,
  p_answer text,
  p_metadata jsonb default null
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  r private.chat_requests;
  s private.chat_input_snapshots;
  tid uuid;
  action jsonb := p_metadata->'memoryAction';
begin
  -- Retirement/forgetting can fire the exclusive comparison gate. Take it before
  -- the shared chat lock to prevent lock upgrades.
  if action->>'op' in ('update', 'forget', 'forget_batch') then
    perform private.lock_ai_state();
  end if;
  perform private.lock_chat_owner(p_owner);
  select * into r
    from private.chat_requests
   where owner_id = p_owner
     and request_id = p_request
     for update;
  if not found or r.token is distinct from p_token then
    raise exception 'FORBIDDEN';
  end if;
  if r.status = 'completed' then
    return private.chat_request_result(p_owner, p_request);
  end if;
  if r.status <> 'running'
     or r.lease_until <= clock_timestamp()
     or r.input_hash <> private.chat_input_hash(r.relationship_id, r.input_thread, p_message)
  then
    raise exception 'STALE_CONTEXT';
  end if;
  if p_metadata is not null
     and (jsonb_typeof(p_metadata) <> 'object' or p_metadata ?| array['draftStates', 'draftResultIds'])
  then
    raise exception 'INVALID_INPUT';
  end if;
  -- This is a private service instruction, never part of public metadata.
  if action is not null then
    p_metadata := nullif(p_metadata - 'memoryAction', '{}'::jsonb);
  end if;
  tid := private.save_chat_turn(r.snapshot_id, p_message, p_answer, p_metadata);
  select * into s from private.chat_input_snapshots where id = r.snapshot_id;
  if action is not null then
    perform private.apply_chat_memory(s, p_message, action);
  end if;
  update private.chat_requests
     set status = 'completed',
         result_thread = tid,
         result_user = s.result_user,
         result_assistant = s.result_assistant
   where owner_id = p_owner
     and request_id = p_request;
  return private.chat_request_result(p_owner, p_request);
end $$;

revoke all on function public.finish_chat_request(uuid, uuid, uuid, text, text, jsonb)
  from public, anon, authenticated;
grant execute on function public.finish_chat_request(uuid, uuid, uuid, text, text, jsonb)
  to service_role;
alter function public.finish_chat_request(uuid, uuid, uuid, text, text, jsonb)
  set plan_cache_mode = force_generic_plan;

-- Extend >32 lexical search inside a live chat turn to cover both current-space
-- chat memories (with subject links) and in-scope personal portraits so older
-- forget candidates remain reachable even without vector overlap.
create or replace function public.find_chat_memory(
  p_owner uuid,
  p_relationship uuid,
  p_request uuid,
  p_token uuid,
  p_terms text[]
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  s private.chat_input_snapshots;
  prior jsonb;
  hints jsonb;
  chat_ok boolean := false;
  personal_ok boolean := false;
begin
  s := private.checked_chat_input(p_owner, p_request, p_token);
  if p_owner is distinct from s.owner_id or p_relationship is distinct from s.relationship_id then
    raise exception 'FORBIDDEN';
  end if;
  if p_terms is null
     or array_ndims(p_terms) is distinct from 1
     or cardinality(p_terms) not between 1 and 5
     or exists (
       select from unnest(p_terms) t
        where t is null or length(btrim(t)) not between 2 and 64 or t !~ '[^[:space:]]'
     )
  then
    raise exception 'INVALID_INPUT';
  end if;
  if not s.allow_personal_recall or s.memory_snapshot is null then
    return '[]'::jsonb;
  end if;
  if s.chat_memory_version is not null then
    if not exists (
      select from private.chat_memory_settings g
       where g.owner_id = p_owner
         and g.enabled
         and g.version = s.chat_memory_version
    ) then
      raise exception 'STALE_CONTEXT';
    end if;
    chat_ok := true;
  end if;
  personal_ok := exists (
    select from private.memory_consents c
     where c.owner_id = p_owner
       and c.relationship_id is null
       and c.purpose = 'source_memory'
       and c.enabled
  );
  if not chat_ok and not personal_ok then
    return '[]'::jsonb;
  end if;
  select items into prior
    from private.memory_context_snapshots
   where id = s.memory_snapshot
     and owner_id = p_owner
     and relationship_id = p_relationship
     and scene = 'personal_chat'
     and expires_at > clock_timestamp();
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  with terms as materialized (
    select lower(btrim(term)) keyword,
           min(pos) pos,
           private.chat_fingerprint(p_owner, p_relationship, lower(btrim(term))) key
      from unnest(p_terms) with ordinality t(term, pos)
     group by 1
  ), seen as materialized (
    select (x->>'id')::uuid id
      from jsonb_array_elements(prior) x
  ), matches as (
    select m.id, m.version, m.updated_at, h.first_match, h.hits
      from private.memory_units m
      left join private.chat_memory_links l
        on l.memory_id = m.id
       and l.memory_version = m.version
     cross join lateral (
       select min(pos) first_match, count(*) hits
         from terms
        where strpos(lower(m.content), keyword) > 0
           or (
             m.context_tag = 'chat'
             and l.subject_key = terms.key
             and private.chat_link_valid(l, p_owner, p_relationship)
           )
     ) h
     where m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state = 'confirmed'
       and m.content is not null
       and m.created_at <= s.created_at
       and m.updated_at <= s.created_at
       and (
         (chat_ok and m.context_tag = 'chat' and m.relationship_id = p_relationship)
         or (
           personal_ok
           and m.context_tag is distinct from 'chat'
           and (m.relationship_id is null or m.relationship_id = p_relationship)
           and not exists (
             select from private.memory_sources ms
              where ms.memory_id = m.id
                and ms.source_table in ('profile_entries', 'agent_messages')
           )
         )
       )
       and h.hits > 0
       and not exists (select from seen where seen.id = m.id)
     order by h.first_match, h.hits desc, m.updated_at desc, m.id
     limit 12
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object('id', id, 'version', version)
      order by first_match, hits desc, updated_at desc, id
    ),
    '[]'
  ) into hints
    from matches;

  if hints = '[]'::jsonb then
    return hints;
  end if;
  return public.extend_chat_recall(p_owner, p_relationship, p_request, p_token, hints);
end $$;

revoke all on function public.find_chat_memory(uuid, uuid, uuid, uuid, text[])
  from public, anon, authenticated;
grant execute on function public.find_chat_memory(uuid, uuid, uuid, uuid, text[])
  to service_role;

-- ============================================================================
-- 4. Cross-category conflict linking + user_authored protection (fixing B5)
-- ============================================================================
create or replace function public.correct_memory(
  p_id uuid,
  p_version bigint,
  p_content text
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  rel_id uuid;
begin
  perform private.lock_ai_state();
  if uid is null
     or p_content is null
     or length(btrim(p_content)) not between 1 and 300
     or exists (
       select 1 from private.memory_sources
        where memory_id = p_id and source_table = 'profile_entries'
     )
  then
    raise exception 'FORBIDDEN';
  end if;

  select relationship_id into rel_id
    from private.memory_units
   where id = p_id
     and owner_id = uid
     and scope_type = 'personal'
     and version = p_version
     and private.memory_unit_valid(p_id)
     for update;

  if not found then
    raise exception 'FORBIDDEN';
  end if;

  update private.memory_units
     set content = btrim(p_content),
         confirmation_state = 'confirmed',
         version = version + 1,
         confidence = null,
         operation = 'USER_CORRECTION',
         user_authored = true,
         valid_until = case when memory_type = 'preference' then null else valid_until end,
         updated_at = clock_timestamp()
   where id = p_id;

  perform private.invalidate_context('memory', 'memory_units', p_id);

  insert into private.memory_audit(
    actor_id,
    operation,
    memory_id,
    purpose,
    status,
    scope_type,
    relationship_id,
    layer,
    decision,
    reason_code,
    detail
  ) values (
    uid,
    'correct',
    p_id,
    'personal_portrait',
    'done',
    'personal',
    rel_id,
    'control',
    'allow',
    'user_correction',
    jsonb_build_object('user_authored', true)
  );
end $$;

revoke all on function public.correct_memory(uuid, bigint, text)
  from public, anon, service_role;
grant execute on function public.correct_memory(uuid, bigint, text)
  to authenticated;

create or replace function public.manage_memory(p_id uuid, p_action text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  m private.memory_units;
  previous private.memory_units;
  s record;
  uid uuid := auth.uid();
  effective_action text;
begin
  perform private.lock_ai_state();
  select * into m from private.memory_units where id = p_id for update;
  if uid is null or not found or m.owner_id is distinct from uid or m.scope_type <> 'personal' then
    raise exception 'FORBIDDEN';
  end if;

  if p_action = 'restore' then
    if exists (select 1 from public.deletion_requests where user_id = uid) then
      raise exception 'FORBIDDEN';
    end if;
    if m.lifecycle_state <> 'archived'
      or m.content is null
      or exists (select 1 from private.memory_sources where memory_id = p_id and source_table = 'profile_entries')
    then
      raise exception 'STALE_CONTEXT';
    end if;

    update private.memory_units
       set lifecycle_state = 'active',
           version = version + 1,
           updated_at = clock_timestamp(),
           valid_until = case when valid_until is not null and valid_until <= now() then null else valid_until end
     where id = p_id;

    if private.memory_unit_valid(p_id) is not true then
      raise exception 'STALE_CONTEXT';
    end if;

    perform private.invalidate_context('memory', 'memory_units', p_id);
    insert into private.memory_audit(actor_id, operation, memory_id, status)
    values (uid, 'restore', p_id, 'done');
    return;
  end if;

  if p_action = 'replace' then
    if private.memory_unit_valid(p_id) is not true
      or m.related_memory is null
      or m.related_memory_version is null
      or exists (
        select 1 from private.memory_sources
         where memory_id = p_id
           and source_table in ('profile_entries', 'agent_messages')
      )
    then
      raise exception 'STALE_CONTEXT';
    end if;
    select * into previous from private.memory_units where id = m.related_memory for update;
    -- B5 fix: allow cross-category (memory_type / context_tag) personal portrait
    -- replacement within the same owner & relationship scope while preserving
    -- version matching and forbidding questionnaire/chat source cross-replacement.
    if not found or previous.id = m.id or previous.owner_id is distinct from uid
      or previous.scope_type <> m.scope_type
      or previous.relationship_id is distinct from m.relationship_id
      or previous.version <> m.related_memory_version
      or private.memory_unit_valid(previous.id) is not true
      or exists (
        select 1 from private.memory_sources
         where memory_id = previous.id
           and source_table in ('profile_entries', 'agent_messages')
      )
    then
      raise exception 'STALE_CONTEXT';
    end if;
    perform private.materialize_memory_inputs(p_id);
  end if;

  effective_action := case when p_action = 'replace' then 'confirm' else p_action end;

  if effective_action = 'confirm' then
    if private.memory_unit_valid(p_id) is not true then
      raise exception 'FORBIDDEN';
    end if;
    update private.memory_units
       set confirmation_state = 'confirmed',
           version = version + 1,
           updated_at = clock_timestamp(),
           valid_until = case when memory_type = 'preference' then null else valid_until end
     where id = p_id;
  elsif effective_action = 'archive' then
    update private.memory_units
       set lifecycle_state = 'archived',
           version = version + 1
     where id = p_id;
    perform private.invalidate_context('memory', 'memory_units', p_id);
  elsif effective_action = 'forget' then
    for s in select * from private.memory_sources where memory_id = p_id loop
      insert into private.memory_suppressions(owner_id, source_table, source_id)
      values (uid, s.source_table, s.source_id)
      on conflict do nothing;
      update private.source_revisions
         set forget_epoch = forget_epoch + 1
       where source_table = s.source_table and source_id = s.source_id;
    end loop;
    perform private.invalidate_memory(p_id);
  else
    raise exception 'INVALID_ACTION';
  end if;

  insert into private.memory_audit(actor_id, operation, memory_id, status)
  values (uid, effective_action, p_id, 'done');

  if p_action = 'replace' then
    update private.memory_units
       set lifecycle_state = 'archived',
           version = version + 1,
           operation = 'SUPERSEDE',
           updated_at = clock_timestamp()
     where id = previous.id;
    perform private.invalidate_context('memory', 'memory_units', previous.id);
  end if;
end;
$$;

revoke all on function public.manage_memory(uuid, text) from public, anon, service_role;
grant execute on function public.manage_memory(uuid, text) to authenticated;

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
  req_rel_id uuid;
  req_rel_ver bigint;
  in_existing_refs boolean;
  cand_conflict_kind text;
  cand_conflict_reason text;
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

  -- Re-verify EVERY existing memory that entered the prompt snapshot (id + version + validity).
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

  select case when count(distinct r) = 1 then (array_agg(r) filter(where r is not null))[1] end
    into relevant_relationship
    from (select (ref->'authorization'->>'relationship_id')::uuid r
          from jsonb_array_elements(v_verified_refs) ref) a;

  if jsonb_array_length(p_candidates) > 5 then
    raise exception 'INVALID_MEMORY';
  end if;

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
             where ref->>'table' = ev->>'table' and ref->>'id' = ev->>'id'
           ) then
          raise exception 'INVALID_MEMORY';
        end if;
        if ev->>'table' = 'personal_items' then
          select content into evidence_content from public.personal_items
            where id = (ev->>'id')::uuid and owner_id = p_owner;
        else
          select content into evidence_content from public.private_notes
            where id = (ev->>'id')::uuid and owner_id = p_owner;
        end if;
        if coalesce(strpos(evidence_content, ev->>'quote'), 0) = 0 then
          raise exception 'INVALID_MEMORY';
        end if;
        basis := basis || jsonb_build_object('source_id', ev->>'id', 'quote', ev->>'quote');
      end loop;
    end if;

    cand_conflict_kind := null;
    cand_conflict_reason := null;
    if x ? 'conflict_kind' and jsonb_typeof(x->'conflict_kind') <> 'null' then
      if jsonb_typeof(x->'conflict_kind') is distinct from 'string'
         or x->>'conflict_kind' not in (
           'temporal_correction', 'factual_conflict', 'both_valid_different_scope', 'complementary'
         )
      then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_conflict_kind := x->>'conflict_kind';
    end if;
    if x ? 'conflict_reason' and jsonb_typeof(x->'conflict_reason') <> 'null' then
      if jsonb_typeof(x->'conflict_reason') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_conflict_reason := btrim(x->>'conflict_reason');
      if length(cand_conflict_reason) not between 1 and 200
         or cand_conflict_reason !~ '[^[:space:]]'
         or cand_conflict_reason ~ '[[:cntrl:]]'
      then
        raise exception 'INVALID_MEMORY';
      end if;
    end if;

    op := 'ADD';
    linked_id := null;
    linked_version := null;
    if x ? 'related_memory' or x ? 'related_memory_version' then
      if basis = '[]'::jsonb then
        raise exception 'STALE_CONTEXT';
      end if;
      begin
        req_rel_id := (x->>'related_memory')::uuid;
        req_rel_ver := (x->>'related_memory_version')::bigint;
      exception when others then
        raise exception 'STALE_CONTEXT';
      end;
      if req_rel_id is null or req_rel_ver is null then
        raise exception 'STALE_CONTEXT';
      end if;

      in_existing_refs := exists (
        select from jsonb_array_elements(p_existing_memory_refs) ref
         where ref->>'id' = req_rel_id::text
           and ref->>'version' = req_rel_ver::text
      );

      -- Allow either a comparison ref from the base 25-row snapshot OR a live,
      -- version-verified in-scope confirmed personal memory from the +8 hybrid
      -- retrieval expansion (strictly checked under lock_ai_state).
      if not in_existing_refs then
        if not exists (
          select from private.memory_units m
           where m.id = req_rel_id
             and m.version = req_rel_ver
             and m.owner_id = p_owner
             and m.scope_type = 'personal'
             and m.lifecycle_state = 'active'
             and m.confirmation_state = 'confirmed'
             and private.memory_unit_valid(m.id) is true
             and private.portrait_in_scope(m.id, p_owner, relevant_relationship, 'personal_chat') is true
             and not exists (
               select from private.memory_sources ms
                where ms.memory_id = m.id
                  and ms.source_table in ('profile_entries', 'agent_messages')
             )
        ) then
          raise exception 'STALE_CONTEXT';
        end if;
      end if;

      -- B5 fix: allow cross-category personal portrait comparisons within the
      -- same owner and relationship scope; keep profile_entries & chat excluded.
      op := 'REVIEW_REQUIRED';
      select m.id, m.version into linked_id, linked_version
        from private.memory_units m
       where m.id = req_rel_id
         and m.version = req_rel_ver
         and m.owner_id = p_owner
         and m.scope_type = 'personal'
         and m.relationship_id is not distinct from relevant_relationship
         and not exists (
           select from private.memory_sources ms
            where ms.memory_id = m.id
              and ms.source_table in ('profile_entries', 'agent_messages')
         );
    end if;

    if linked_id is null then
      cand_conflict_kind := null;
      cand_conflict_reason := null;
    end if;

    if exists (
      select 1
        from private.memory_units m
       where m.scope_type = 'personal'
         and m.owner_id = p_owner
         and m.lifecycle_state = 'active'
         and m.confirmation_state in ('confirmed', 'candidate')
         and m.content is not null
         and m.relationship_id is not distinct from relevant_relationship
         and private.portrait_in_scope(m.id, p_owner, relevant_relationship, 'personal_chat')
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
      conflict_kind,
      conflict_reason,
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
      cand_conflict_kind,
      cand_conflict_reason,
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

    if linked_id is not null and linked_version is not null then
      insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
      values (mid, linked_id, linked_version)
      on conflict do nothing;
    end if;

    insert into private.memory_audit (operation, memory_id, status)
    values (op, mid, 'done');

    if private.memory_unit_valid(mid) is not true then
      raise exception 'STALE_CONTEXT';
    end if;
    inserted_count := inserted_count + 1;
  end loop;

  if inserted_count = 0 and not valid_duplicate and jsonb_array_length(p_candidates) > 0 then
    raise exception 'INVALID_MEMORY';
  end if;
  return inserted_count;
end $$;

revoke all on function private.insert_cross_source_memory_candidates(uuid, jsonb, jsonb, jsonb)
  from public, anon, authenticated, service_role;

-- Expose user_authored on existing_memories for conflict_resolver caution hints.
create or replace function public.list_cross_source_candidates(
  p_hours integer default 72, p_limit integer default 15, p_min_items integer default 3,
  p_min_chars integer default 60, p_max_pending_candidates integer default 6
) returns jsonb language sql stable security definer set search_path='' as $$
  with grouped as materialized (
    select q.owner_id,q.relationship_id, count(*) n,sum(q.chars) chars,
           min(q.queued_at) oldest, bool_or(q.continuation) continuation
    from private.portrait_changes q
    where q.relationship_id is null or exists(
      select from public.relationship_members rm join public.relationships r on r.id=rm.relationship_id
      where rm.relationship_id=q.relationship_id and rm.user_id=q.owner_id and r.status='active')
    group by q.owner_id,q.relationship_id
  ), choice as (
    select distinct on (g.owner_id) g.owner_id,g.relationship_id,
           w.last_memory_consolidated_at,w.last_memory_source_at,
           w.last_memory_source_table,w.last_memory_source_id,
           least(g.oldest,m.oldest) oldest
    from grouped g left join grouped m on m.owner_id=g.owner_id
      and g.relationship_id is not null and m.relationship_id is null
    left join private.user_worker_state w on w.user_id=g.owner_id
    where (w.memory_retry_at is null or w.memory_retry_at<=now())
      and not exists(select from public.deletion_requests d where d.user_id=g.owner_id)
      and (g.continuation or m.continuation or (
        (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at<=now()-
          make_interval(hours=>least(greatest(coalesce(p_hours,72),1),720)))
        and g.n+coalesce(m.n,0)>=least(greatest(coalesce(p_min_items,3),1),50)
        and g.chars+coalesce(m.chars,0)>=least(greatest(coalesce(p_min_chars,60),0),5000)
      ))
    order by g.owner_id,g.continuation desc,g.oldest,g.relationship_id nulls first
  ), ordered as (
    select * from choice
    order by last_memory_consolidated_at asc nulls first,oldest,owner_id
    offset 0
  ), activity as materialized (
    select * from ordered c
    where (select count(*) from (select 1 from private.memory_units m
           where m.owner_id=c.owner_id and m.scope_type='personal' and m.content is not null
             and m.confirmation_state='candidate' and m.lifecycle_state='active'
             and private.memory_unit_valid(m.id)
           limit least(greatest(coalesce(p_max_pending_candidates,6),1),50)) capped)
           < least(greatest(coalesce(p_max_pending_candidates,6),1),50)
    order by last_memory_consolidated_at asc nulls first,oldest,owner_id
    limit least(greatest(coalesce(p_limit,15),1),50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id',u.owner_id,
    'new_item_count',batch.n,'new_total_chars',batch.chars,
    'memos',batch.memos,'emotions',batch.emotions,'chat_messages','[]'::jsonb,
    'source_refs',batch.refs,'existing_memories',existing.memories,'existing_memory_refs',existing.refs,
    'checkpoint',jsonb_build_object(
      'previous_at',u.last_memory_source_at,'previous_table',u.last_memory_source_table,
      'previous_id',u.last_memory_source_id,'has_more',batch.n>15,
      'pending_through',case when batch.n>15 then batch.through end,
      'scope',batch.scope_id,'pending_scope',u.relationship_id,
      'inputs_hash',md5(jsonb_build_array(batch.refs,existing.refs,batch.scope_id,u.relationship_id,
        batch.n>15,case when batch.n>15 then extract(epoch from batch.through) end)::text)
    )
  ) order by u.last_memory_consolidated_at asc nulls first,u.oldest,u.owner_id),'[]')
  from activity u
  cross join lateral (
    with authorized as materialized (
      select q.*,private.memory_source_authorization(q.source_table,q.source_id) as auth
      from private.portrait_changes q
      where q.owner_id=u.owner_id and (q.relationship_id is null or q.relationship_id=u.relationship_id)
    ), ranked as (
      select a.*,count(*) over () n,sum(a.chars) over () total,
        max(a.queued_at) over () through,bool_or(a.continuation) over () carry
      from authorized a where a.auth is not null
      order by a.continuation desc,a.origin_at,a.source_table,a.source_id limit 15
    )
    select max(q.n) n,max(q.total) chars,max(q.through) through,
      (array_agg(q.relationship_id) filter(where q.relationship_id is not null))[1] scope_id,
      coalesce(jsonb_agg(jsonb_build_object('id',p.id,'kind',p.kind,'content',p.content,
        'created_at',p.created_at,'revision',q.revision) order by q.origin_at,q.source_id)
        filter(where p.id is not null),'[]') memos,
      coalesce(jsonb_agg(jsonb_build_object('id',n.id,'mood',n.mood,'content',n.content,
        'created_at',n.created_at,'revision',q.revision) order by q.origin_at,q.source_id)
        filter(where n.id is not null),'[]') emotions,
      jsonb_agg(jsonb_build_object('table',q.source_table,'id',q.source_id,
        'revision',q.revision,'authorization',q.auth,'ticket',q.ticket)
        order by q.origin_at,q.source_table,q.source_id) refs
    from ranked q
    left join public.personal_items p on q.source_table='personal_items' and p.id=q.source_id
    left join public.private_notes n on q.source_table='private_notes' and n.id=q.source_id
    having bool_or(q.carry) or (max(q.n)>=least(greatest(coalesce(p_min_items,3),1),50)
        and max(q.total)>=least(greatest(coalesce(p_min_chars,60),0),5000))
  ) batch
  cross join lateral (
    with history as not materialized (
      select id,version,content,memory_type,confirmation_state,created_at,updated_at,user_authored
      from private.memory_units
      where owner_id=u.owner_id and scope_type='personal'
        and content is not null and confirmation_state in ('confirmed','candidate') and lifecycle_state='active'
        and (relationship_id is null or relationship_id=batch.scope_id)
    ), head as materialized (
      select * from history order by updated_at desc,id limit 25
    ), visible as materialized (
      select * from head m where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
    ), recent as materialized (
      select * from visible
      union all
      (select m.* from (select * from history order by updated_at desc,id offset 25) m
       where private.memory_unit_valid(m.id)
         and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
       order by m.updated_at desc,m.id
       limit (case when (select count(*) from head)=25 then 25-(select count(*) from visible) else 0 end))
    ), corrections as materialized (
      select fragment[1] body,max(item->>'created_at') newest
      from jsonb_array_elements(case when (select count(*) from recent)=25
        then batch.memos||batch.emotions else '[]'::jsonb end) item
      cross join lateral regexp_matches(item->>'content',
        '(.{0,32}(?:不再|再也不|不喜欢|不想|不爱|不喝|不吃|不去|而是|取消|停止|戒掉|改为|改成|改到|改在|换成|换到|变成|变为|更正|调整为|调整到|推迟|提前|减少到|增加到).{0,40})') fragment
      group by fragment[1] order by newest desc,body limit 3
    ), topics as materialized (
      select regexp_replace(body,
        '之前|以前|原来|现在|最近|以后|不再|喜欢|习惯|每天|每周|每月|早上|上午|中午|下午|晚上|调整|改为|改成|变成|改到|换成|更正|还是|开始|已经|一起|自己|真的|一个|这个|第[0-9]+', ' ', 'g') cleaned,
        substring(body from '(喜欢|习惯|偏爱|偏好|喜爱|爱好)') verb,
        case when body ~ '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])' then '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])'
          else '[0-9一二三四五六七八九十百两零]+ *'||
            substring(body from '[0-9一二三四五六七八九十百两零]+ *(次|杯|份|圈|元|块|斤|公里|千米|分钟|小时|毫升|公斤|克)') end unit_pattern
      from corrections
    ), hints as materialized (
      select array_agg(distinct term) terms, array_agg(distinct '%'||term||'%') patterns, unit_pattern,verb
      from topics
      cross join lateral generate_series(1,length(cleaned)-1) i
      cross join lateral (select substr(cleaned,i,2) term) t
      where term collate "C" ~ '^[一-龥a-zA-Z]{2}$' and term !~ '[我的你了是在把将不想个]'
      group by cleaned,unit_pattern,verb
    ), scored as (
      select h.id,h.updated_at,max(h.score) score
      from hints c cross join lateral (
        select m.id,m.updated_at,
          (select count(*) + coalesce(bool_or(strpos(split_part(m.content,c.verb,2),t)>0)::int,0)
             from unnest(c.terms) t where strpos(m.content,t)>0) score
        from history m
        where m.confirmation_state='confirmed'
          and m.id not in (select id from recent order by updated_at desc,id limit 22)
          and m.content like any (c.patterns)
          and (c.unit_pattern is null or m.content ~ c.unit_pattern)
        offset 0
      ) h
      where h.score>=case when c.unit_pattern is not null or cardinality(c.terms)=1 then 1 else 2 end
      group by h.id,h.updated_at
    ), compared as materialized (
      select m.id from (select * from scored order by score desc,updated_at desc,id offset 0) m
      where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
      order by m.score desc,m.updated_at desc,m.id limit 3
    ), chosen as (
      select id,version,content,memory_type,confirmation_state,created_at,updated_at,user_authored
      from private.memory_units where id in (select id from compared)
      union all
      (select * from recent where id not in (select id from compared)
       order by updated_at desc,id limit (25-(select count(*) from compared)))
    )
    select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'content',m.content,
              'type',m.memory_type,'state',m.confirmation_state,
              'created_at',m.created_at,'updated_at',m.updated_at,
              'user_authored',m.user_authored) order by m.updated_at desc,m.id),'[]') memories,
           coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)
              order by m.updated_at desc,m.id),'[]') refs
    from chosen m
  ) existing;
$$;

revoke all on function public.list_cross_source_candidates(integer, integer, integer, integer, integer)
  from public, anon, authenticated;
grant execute on function public.list_cross_source_candidates(integer, integer, integer, integer, integer)
  to service_role;

-- Expose conflict_kind, conflict_reason, user_authored, and related_user_authored
-- in personal_portraits while preserving chat_space and all validity/RLS checks.
create or replace function public.personal_portraits(
  p_archived boolean,
  p_before timestamptz,
  p_id uuid,
  p_detail uuid
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  paused boolean;
  items jsonb;
begin
  select exists(select from public.deletion_requests where user_id = uid) into paused;
  if uid is null or p_archived is null or (p_archived and paused) then
    raise exception 'FORBIDDEN';
  end if;
  with page as materialized (
    select m.* from private.memory_units m
     where m.owner_id = uid
       and m.scope_type = 'personal'
       and m.content is not null
       and m.lifecycle_state = case when p_archived then 'archived' else 'active' end
       and (p_detail is null or m.id = p_detail)
       and (p_before is null or (m.updated_at, m.id) < (p_before, p_id))
       and not exists (select from private.memory_sources s where s.memory_id = m.id and s.source_table = 'profile_entries')
       and case when not p_archived then private.memory_unit_valid(m.id) else true
         and (m.relationship_id is null or private.is_member(m.relationship_id))
         and exists (select 1 from private.memory_sources where memory_id = m.id)
         and not exists (
           select 1 from private.memory_sources s
            where s.memory_id = m.id
              and (
                not exists (
                  select 1 from private.source_revisions v
                   where v.source_table = s.source_table
                     and v.source_id = s.source_id
                     and v.revision = s.source_version
                     and not v.deleted
                )
                or private.memory_source_authorization(s.source_table, s.source_id)
                   is distinct from coalesce(s.source_authorization, m.authorization_snapshot)
              )
         )
         and not exists (
           with recursive inputs(id, version) as (
             select input_memory_id, input_version
               from private.memory_comparison_dependencies
              where memory_id = m.id
             union
             select d.input_memory_id, d.input_version
               from private.memory_comparison_dependencies d
               join inputs i on d.memory_id = i.id
           )
           select 1 from inputs i
            where i.id = m.id
               or not exists (
                 select 1 from private.memory_units parent
                  where parent.id = i.id
                    and parent.version = i.version
                    and private.memory_unit_valid(parent.id)
               )
         )
       end
     order by m.updated_at desc, m.id desc
     limit 20
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', m.id,
    'content', m.content,
    'type', m.memory_type,
    'version', m.version,
    'relationship_id', m.relationship_id,
    'confirmation_state', m.confirmation_state,
    'lifecycle_state', m.lifecycle_state,
    'updated_at', m.updated_at,
    'source_kind', 'inferred',
    'chat_space', case when m.context_tag = 'chat' then
      (select r.name from public.relationships r where r.id = m.relationship_id and private.is_member(r.id))
    end,
    'context_tag', m.context_tag,
    'confidence', m.confidence,
    'valid_until', m.valid_until,
    'operation', m.operation,
    'related_memory', m.related_memory,
    'related_memory_version', m.related_memory_version,
    'conflict_kind', m.conflict_kind,
    'conflict_reason', m.conflict_reason,
    'user_authored', m.user_authored,
    'related_user_authored', case when m.related_memory is not null then
      coalesce(
        (select rel.user_authored
           from private.memory_units rel
          where rel.id = m.related_memory
            and rel.owner_id = uid),
        false
      )
    end,
    'factual_basis', case when p_detail is not null then m.factual_basis end,
    'source_refs', case when p_detail is null then '[]'::jsonb else coalesce((
      select jsonb_agg(jsonb_build_object('table', s.source_table, 'id', s.source_id, 'version', s.source_version))
        from private.memory_sources s
       where s.memory_id = m.id
    ), '[]') end
  ) order by m.updated_at desc, m.id desc), '[]') into items
    from page m;
  return jsonb_build_object('paused', paused, 'memories', items);
end $$;

revoke all on function public.personal_portraits(boolean, timestamptz, uuid, uuid)
  from public, anon, service_role;
grant execute on function public.personal_portraits(boolean, timestamptz, uuid, uuid)
  to authenticated;

notify pgrst, 'reload schema';
commit;
