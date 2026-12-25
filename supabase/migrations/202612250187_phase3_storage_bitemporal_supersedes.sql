-- Phase 3 memory system upgrade:
-- 1) Versioned pgvector table modernization (100% PGlite-compatible via
--    pg_available_extensions / to_regclass guards): preserve PK (collection_name, doc_id),
--    add unit_id + multi-dimensional scope columns (scope_space, scope_user, scope_channel),
--    backfill historical unit_id/scopes/bitemporal sentinels, upgrade metadata index to
--    gin (metadata jsonb_path_ops), and prune vectors in-transaction by unit_id or doc_id.
-- 2) Bitemporal axes (event_at, valid_from, source_occurred_at) + non-destructive
--    supersedes_id version chain + memory_tier / importance_category + lifecycle_state
--    'superseded' (fixing B6).
-- 3) Unify supersede semantics across public.manage_memory('replace'),
--    private.retire_chat_memory(p_forget=false), and private.apply_chat_memory('update');
--    strictly reject restoring superseded memories (lifecycle_state='superseded' or
--    operation='SUPERSEDE'); project new columns through personal_portraits,
--    chat_recall_ledger, chat_request_context, extend_chat_recall, vector_ledger_page,
--    claim_vector_changes, and accept optional bitemporal/classification fields in
--    private.insert_cross_source_memory_candidates.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- ============================================================================
-- 1. Versioned pgvector table enhancement (fully guarded for extension-free PGlite)
-- ============================================================================
do $$
declare
  has_vector_available boolean;
  has_vector_installed boolean;
  meta_idx_def text;
begin
  select exists (
    select 1 from pg_catalog.pg_available_extensions where name = 'vector'
  ) into has_vector_available;

  select exists (
    select 1 from pg_catalog.pg_extension where extname = 'vector'
  ) into has_vector_installed;

  if has_vector_available and not has_vector_installed then
    begin
      create schema if not exists extensions;
      create extension if not exists vector with schema extensions;
      has_vector_installed := true;
    exception when insufficient_privilege or feature_not_supported then
      has_vector_installed := exists (
        select 1 from pg_catalog.pg_extension where extname = 'vector'
      );
    end;
  end if;

  -- On fresh PostgreSQL instances with pgvector installed, idempotently create
  -- the vector storage tables (keeping PK (collection_name, doc_id) intact).
  if has_vector_installed and to_regclass('private.openjiuwen_memory_vectors') is null then
    execute $ddl$
      create table if not exists private.openjiuwen_memory_vectors (
        collection_name text not null,
        doc_id text not null,
        scope_id text not null default '',
        user_id text not null default '',
        unit_id uuid,
        scope_space text not null default '',
        scope_user text not null default '',
        scope_channel text not null default 'ledger',
        content text not null default '',
        embedding extensions.vector(1024) not null,
        metadata jsonb not null default '{}'::jsonb,
        salience double precision not null default 1.0,
        last_accessed_at timestamptz not null default now(),
        created_at timestamptz not null default now(),
        updated_at timestamptz not null default now(),
        primary key (collection_name, doc_id)
      )
    $ddl$;

    execute $ddl$
      create index if not exists openjiuwen_memory_vectors_scope_idx
        on private.openjiuwen_memory_vectors (collection_name, scope_id, user_id)
    $ddl$;

    execute $ddl$
      create index if not exists openjiuwen_memory_vectors_embedding_hnsw_idx
        on private.openjiuwen_memory_vectors
        using hnsw (embedding extensions.vector_cosine_ops)
        with (m = 16, ef_construction = 64)
    $ddl$;

    execute $ddl$
      create table if not exists private.openjiuwen_vector_collections (
        collection_name text primary key,
        schema_json jsonb not null default '{}'::jsonb,
        metadata_json jsonb not null default '{}'::jsonb,
        updated_at timestamptz not null default now()
      )
    $ddl$;

    revoke all on table private.openjiuwen_memory_vectors from public, anon, authenticated;
    revoke all on table private.openjiuwen_vector_collections from public, anon, authenticated;
    grant all on table private.openjiuwen_memory_vectors to service_role;
    grant all on table private.openjiuwen_vector_collections to service_role;
  end if;

  -- Incrementally upgrade an existing vector table without touching its PK or legacy columns.
  if to_regclass('private.openjiuwen_memory_vectors') is not null then
    alter table private.openjiuwen_memory_vectors
      add column if not exists unit_id uuid,
      add column if not exists scope_space text not null default '',
      add column if not exists scope_user text not null default '',
      add column if not exists scope_channel text not null default 'ledger';

    -- Backfill unit_id for historical ledger:<uuid> rows.
    update private.openjiuwen_memory_vectors
       set unit_id = substring(doc_id from 8)::uuid
     where unit_id is null
       and doc_id ~* '^ledger:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';

    -- Backfill normalized multi-dimensional scope columns from existing scope_id / user_id.
    update private.openjiuwen_memory_vectors
       set scope_space = case
             when scope_space = '' and scope_id like 'shared:%' then substring(scope_id from 8)
             else scope_space
           end,
           scope_user = case
             when scope_user = '' and scope_id like 'personal:%' then substring(scope_id from 10)
             when scope_user = '' and user_id <> '' then user_id
             else scope_user
           end
     where (scope_space = '' and scope_id like 'shared:%')
        or (scope_user = '' and (scope_id like 'personal:%' or user_id <> ''));

    -- Ensure historical rows carry unknown-event / open-validity sentinels so
    -- Phase 3 event-window pushdown (OR(window, EQ 0)) never drops legacy rows.
    if exists (
      select 1 from pg_catalog.pg_attribute
       where attrelid = to_regclass('private.openjiuwen_memory_vectors')
         and attname = 'metadata'
         and not attisdropped
    ) then
      update private.openjiuwen_memory_vectors
         set metadata = metadata || jsonb_build_object(
               'system_metadata.t_event',
               coalesce(metadata->'system_metadata.t_event', to_jsonb(0)),
               'system_metadata.t_invalid',
               coalesce(metadata->'system_metadata.t_invalid', to_jsonb(253402300799000::bigint)),
               'system_metadata.lifecycle',
               coalesce(metadata->'system_metadata.lifecycle', to_jsonb('active'::text))
             )
       where not (metadata ? 'system_metadata.t_event')
          or not (metadata ? 'system_metadata.t_invalid')
          or not (metadata ? 'system_metadata.lifecycle');

      -- Upgrade metadata GIN index to jsonb_path_ops for @> FilterExpr pushdown.
      select pg_catalog.pg_get_indexdef(i.oid)
        into meta_idx_def
        from pg_catalog.pg_class i
        join pg_catalog.pg_namespace n on n.oid = i.relnamespace
       where n.nspname = 'private'
         and i.relname = 'openjiuwen_memory_vectors_metadata_idx'
         and i.relkind = 'i';

      if meta_idx_def is not null and position('jsonb_path_ops' in meta_idx_def) = 0 then
        drop index if exists private.openjiuwen_memory_vectors_metadata_idx;
      end if;

      create index if not exists openjiuwen_memory_vectors_metadata_idx
        on private.openjiuwen_memory_vectors
        using gin (metadata jsonb_path_ops);
    end if;

    create index if not exists openjiuwen_memory_vectors_unit_id_idx
      on private.openjiuwen_memory_vectors (unit_id)
      where unit_id is not null;

    create index if not exists openjiuwen_memory_vectors_scope_dims_idx
      on private.openjiuwen_memory_vectors (collection_name, scope_space, scope_user, scope_channel);
  end if;
end $$;

-- Same-transaction vector pruning trigger using unit_id index (+ doc_id compatibility).
create or replace function private.prune_memory_unit_vector() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  vec_reg regclass := to_regclass('private.openjiuwen_memory_vectors');
begin
  if vec_reg is not null and (
    tg_op = 'DELETE'
    or new.lifecycle_state is distinct from 'active'
    or new.confirmation_state is distinct from 'confirmed'
    or new.version is distinct from old.version
    or new.content is distinct from old.content
  ) then
    if exists (
      select 1
        from pg_catalog.pg_attribute
       where attrelid = vec_reg
         and attname = 'unit_id'
         and not attisdropped
    ) then
      execute 'delete from private.openjiuwen_memory_vectors where unit_id = $1 or doc_id = $2'
        using old.id, 'ledger:' || old.id::text;
    else
      execute 'delete from private.openjiuwen_memory_vectors where doc_id = $1'
        using 'ledger:' || old.id::text;
    end if;
  end if;
  return coalesce(new, old);
end $$;

revoke all on function private.prune_memory_unit_vector()
  from public, anon, authenticated, service_role;

drop trigger if exists prune_memory_unit_vector_trg on private.memory_units;
create trigger prune_memory_unit_vector_trg
  after update of lifecycle_state, confirmation_state, version, content or delete
  on private.memory_units
  for each row execute function private.prune_memory_unit_vector();

-- ============================================================================
-- 2. Bitemporal axes + non-destructive supersedes chain + tier/importance (B6)
-- ============================================================================
alter table private.memory_units
  add column if not exists event_at timestamptz,
  add column if not exists valid_from timestamptz,
  add column if not exists source_occurred_at timestamptz,
  add column if not exists supersedes_id uuid references private.memory_units(id) on delete set null,
  add column if not exists memory_tier text,
  add column if not exists importance_category text;

-- Backfill valid_from from created_at (never fabricate event_at!).
update private.memory_units
   set valid_from = created_at
 where valid_from is null;

alter table private.memory_units
  alter column valid_from set default clock_timestamp(),
  alter column valid_from set not null;

do $$
declare
  cname text;
begin
  -- Replace existing lifecycle_state CHECK constraint(s) to include 'superseded'.
  for cname in
    select c.conname
      from pg_catalog.pg_constraint c
     where c.conrelid = 'private.memory_units'::regclass
       and c.contype = 'c'
       and pg_catalog.pg_get_constraintdef(c.oid) like '%lifecycle_state%'
  loop
    execute format('alter table private.memory_units drop constraint if exists %I', cname);
  end loop;

  alter table private.memory_units
    add constraint memory_units_lifecycle_state_check
    check (lifecycle_state in ('active', 'inactive', 'archived', 'paused', 'superseded'));

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_supersedes_not_self_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_supersedes_not_self_check
      check (supersedes_id is null or supersedes_id <> id);
  end if;

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_memory_tier_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_memory_tier_check
      check (
        memory_tier is null
        or memory_tier in ('core', 'episodic', 'semantic', 'procedural')
      );
  end if;

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_importance_category_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_importance_category_check
      check (
        importance_category is null
        or importance_category in (
          'identity',
          'rule',
          'preference',
          'knowledge',
          'relation',
          'default',
          'transient'
        )
      );
  end if;
end $$;

create index if not exists memory_units_supersedes_idx
  on private.memory_units(supersedes_id)
  where supersedes_id is not null;

-- ============================================================================
-- 3. Unify supersede / archive / restore semantics across ledger & chat memory
-- ============================================================================

-- Ensure superseding a chat memory still retires its source message context artifact.
drop trigger if exists retire_chat_context on private.memory_units;
create trigger retire_chat_context
  after update of lifecycle_state, content on private.memory_units
  for each row when (
    old.context_tag = 'chat'
    and (
      (old.lifecycle_state <> new.lifecycle_state
       and new.lifecycle_state in ('archived', 'inactive', 'superseded'))
      or old.content is distinct from new.content
    )
  )
  execute function private.retire_chat_context();

-- Keep chat subject links valid when their anchor is superseded (with valid_until
-- stamped at supersession time) while still enforcing source/grant/epoch checks.
create or replace function private.chat_link_valid(
  l private.chat_memory_links,
  uid uuid,
  rid uuid
) returns boolean
language sql
stable
strict
security definer
set search_path = ''
as $$
  select exists(
    select from private.memory_units m
    join private.memory_sources s on s.memory_id = m.id and s.source_table = 'agent_messages'
    join private.source_revisions v using (source_table, source_id)
    where m.id = l.anchor_id
      and m.version = l.anchor_version
      and m.scope_type = 'personal'
      and m.owner_id = uid
      and m.relationship_id = rid
      and m.context_tag = 'chat'
      and m.lifecycle_state in ('superseded', 'archived')
      and m.operation = 'SUPERSEDE'
      and m.content is not null
      and (m.lifecycle_state = 'superseded' or m.valid_until is null or m.valid_until > now())
      and v.owner_id = uid
      and v.relationship_id = rid
      and not v.deleted
      and v.revision = s.source_version
      and s.source_authorization = private.chat_source_authorization(s.source_id)
  );
$$;

revoke all on function private.chat_link_valid(private.chat_memory_links, uuid, uuid)
  from public, anon, authenticated, service_role;

create or replace function private.record_chat_memory(
  p_owner uuid,
  p_relationship uuid,
  p_user_message uuid,
  p_content text
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  a jsonb;
  mid uuid;
  memory_text text := btrim(p_content);
  source_excerpt text;
  msg_created_at timestamptz;
begin
  if memory_text is null
     or length(memory_text) not between 2 and 300
     or memory_text !~ '[^[:space:]]'
     or memory_text ~ '[[:cntrl:]]'
  then
    raise exception 'FORBIDDEN';
  end if;

  select left(btrim(m.content), 300), m.created_at
    into source_excerpt, msg_created_at
    from public.agent_messages m
    join private.context_artifacts c
      on c.artifact_kind = 'agent_message'
     and c.artifact_id = m.id
     and c.owner_id = m.owner_id
     and c.context_allowed
   where m.id = p_user_message
     and m.owner_id = p_owner
     and m.relationship_id = p_relationship
     and m.role = 'user';
  if not found or source_excerpt is null or source_excerpt = '' then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.source_revisions(
    source_table, source_id, owner_id, relationship_id, revision, origin_at
  )
  select 'agent_messages', m.id, m.owner_id, m.relationship_id, 1, m.created_at
    from public.agent_messages m
   where m.id = p_user_message
     and m.owner_id = p_owner
     and m.relationship_id = p_relationship
     and m.role = 'user'
  on conflict do nothing;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  a := private.chat_source_authorization(p_user_message);
  if a is null then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.chat_memory_keys
  values (
    p_owner,
    p_relationship,
    private.chat_fingerprint(p_owner, p_relationship, memory_text)
  )
  on conflict do nothing;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.memory_units(
    scope_type, owner_id, relationship_id, memory_type, context_tag, content,
    confirmation_state, authorization_snapshot, operation, factual_basis,
    valid_from, source_occurred_at, memory_tier, importance_category
  ) values (
    'personal', p_owner, p_relationship, 'episode', 'chat', memory_text,
    'confirmed', a, 'ADD',
    jsonb_build_array(jsonb_build_object('source_id', p_user_message, 'quote', source_excerpt)),
    clock_timestamp(), msg_created_at, 'episodic', 'default'
  ) returning id into mid;

  insert into private.memory_sources(
    memory_id, source_table, source_id, source_version, source_authorization
  ) values (
    mid, 'agent_messages', p_user_message, 1, a
  );
  return mid;
end $$;

revoke all on function private.record_chat_memory(uuid, uuid, uuid, text)
  from public, anon, authenticated, service_role;

create or replace function private.retire_chat_memory(
  p_owner uuid,
  p_memory uuid,
  p_version bigint,
  p_forget boolean
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  rel uuid;
begin
  select relationship_id into rel
    from private.memory_units
   where id = p_memory
     and version = p_version
     and owner_id = p_owner
     for update;
  if not found
     or p_forget is null
     or not private.chat_memory_allowed(p_memory, p_owner, rel)
     or not private.memory_unit_valid(p_memory)
  then
    raise exception 'STALE_CONTEXT';
  end if;
  if p_forget then
    insert into private.memory_suppressions(owner_id, source_table, source_id)
    select p_owner, source_table, source_id
      from private.memory_sources
     where memory_id = p_memory
    on conflict do nothing;
    update private.source_revisions v
       set forget_epoch = forget_epoch + 1
      from private.memory_sources s
     where s.memory_id = p_memory
       and s.source_table = v.source_table
       and s.source_id = v.source_id;
  else
    update private.memory_units
       set lifecycle_state = 'superseded',
           valid_until = clock_timestamp(),
           version = version + 1,
           operation = 'SUPERSEDE',
           updated_at = clock_timestamp()
     where id = p_memory;
    perform private.invalidate_context('memory', 'memory_units', p_memory);
  end if;
end $$;

revoke all on function private.retire_chat_memory(uuid, uuid, bigint, boolean)
  from public, anon, authenticated, service_role;

-- Patch apply_chat_memory so 'update' records supersedes_id = target on the newly
-- created replacement memory while keeping all Phase 2 batch-forget logic intact.
do $patch_apply$
declare
  fn_def text;
  anchor text := $a$    matching := private.record_chat_memory(s.owner_id, s.relationship_id, s.result_user, body);$a$;
  replacement text := $r$    matching := private.record_chat_memory(s.owner_id, s.relationship_id, s.result_user, body);
    if op = 'update' and target is not null and target is distinct from matching then
      update private.memory_units
         set supersedes_id = target
       where id = matching;
    end if;$r$;
begin
  fn_def := pg_catalog.pg_get_functiondef('private.apply_chat_memory(private.chat_input_snapshots,text,jsonb)'::regprocedure);
  if position('set supersedes_id = target' in fn_def) = 0 then
    if cardinality(string_to_array(fn_def, anchor)) <> 2 then
      raise exception 'Unexpected private.apply_chat_memory definition';
    end if;
    execute replace(fn_def, anchor, replacement);
  end if;
end $patch_apply$;

revoke all on function private.apply_chat_memory(private.chat_input_snapshots, text, jsonb)
  from public, anon, authenticated, service_role;

-- Update public.manage_memory:
-- - 'replace' transitions old memory to lifecycle_state='superseded', valid_until=clock_timestamp(),
--   operation='SUPERSEDE', and stamps supersedes_id = previous.id on the new replacement.
-- - 'restore' strictly refuses lifecycle_state='superseded' OR operation='SUPERSEDE' (fixes B6).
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
    -- B6 fix: only user-archived records may be restored; strictly reject
    -- superseded records (both new lifecycle_state='superseded' and any
    -- historical operation='SUPERSEDE' rows).
    if m.lifecycle_state <> 'archived'
      or m.operation = 'SUPERSEDE'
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
           valid_until = case when memory_type = 'preference' then null else valid_until end,
           supersedes_id = case when p_action = 'replace' then previous.id else supersedes_id end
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
       set lifecycle_state = 'superseded',
           valid_until = clock_timestamp(),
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

-- ============================================================================
-- 4. Project & ingest bitemporal / supersedes / tier / importance_category
-- ============================================================================

-- 4.1 private.insert_cross_source_memory_candidates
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
  cand_event_at timestamptz;
  cand_valid_from timestamptz;
  cand_source_occurred_at timestamptz;
  cand_tier text;
  cand_importance text;
  ev_origin_at timestamptz;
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

    -- Optional Phase 3 bitemporal & classification fields (never fabricate event_at).
    cand_event_at := null;
    if x ? 'event_at' and jsonb_typeof(x->'event_at') <> 'null' then
      if jsonb_typeof(x->'event_at') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      begin
        cand_event_at := nullif(btrim(x->>'event_at'), '')::timestamptz;
      exception when others then
        raise exception 'INVALID_MEMORY';
      end;
    end if;

    cand_valid_from := clock_timestamp();
    if x ? 'valid_from' and jsonb_typeof(x->'valid_from') <> 'null' then
      if jsonb_typeof(x->'valid_from') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      begin
        cand_valid_from := coalesce(nullif(btrim(x->>'valid_from'), '')::timestamptz, cand_valid_from);
      exception when others then
        raise exception 'INVALID_MEMORY';
      end;
    end if;

    cand_source_occurred_at := null;
    if x ? 'source_occurred_at' and jsonb_typeof(x->'source_occurred_at') <> 'null' then
      if jsonb_typeof(x->'source_occurred_at') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      begin
        cand_source_occurred_at := nullif(btrim(x->>'source_occurred_at'), '')::timestamptz;
      exception when others then
        raise exception 'INVALID_MEMORY';
      end;
    end if;

    cand_tier := case raw_type
      when 'preference' then 'core'
      when 'habit_pattern' then 'procedural'
      when 'emotional_trigger' then 'episodic'
      else 'semantic'
    end;
    if x ? 'memory_tier' and jsonb_typeof(x->'memory_tier') <> 'null' then
      if jsonb_typeof(x->'memory_tier') is distinct from 'string'
         or x->>'memory_tier' not in ('core', 'episodic', 'semantic', 'procedural')
      then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_tier := x->>'memory_tier';
    end if;

    cand_importance := case raw_type
      when 'preference' then 'preference'
      when 'habit_pattern' then 'preference'
      when 'relationship_style' then 'relation'
      when 'life_goal' then 'knowledge'
      else 'default'
    end;
    if x ? 'importance_category' and jsonb_typeof(x->'importance_category') <> 'null' then
      if jsonb_typeof(x->'importance_category') is distinct from 'string'
         or x->>'importance_category' not in (
           'identity', 'rule', 'preference', 'knowledge', 'relation', 'default', 'transient'
         )
      then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_importance := x->>'importance_category';
    end if;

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
        if cand_source_occurred_at is null then
          select origin_at into ev_origin_at
            from private.source_revisions
           where source_table = ev->>'table'
             and source_id = (ev->>'id')::uuid;
          if ev_origin_at is not null then
            cand_source_occurred_at := greatest(coalesce(cand_source_occurred_at, ev_origin_at), ev_origin_at);
          end if;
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
      event_at,
      valid_from,
      valid_until,
      source_occurred_at,
      memory_tier,
      importance_category,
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
      cand_event_at,
      cand_valid_from,
      clock_timestamp() + interval '180 days',
      cand_source_occurred_at,
      cand_tier,
      cand_importance,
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

-- 4.2 public.personal_portraits (exclude superseded rows from archived tab + expose Phase 3 fields)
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
       and (not p_archived or m.operation is distinct from 'SUPERSEDE')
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
    'event_at', m.event_at,
    'valid_from', m.valid_from,
    'supersedes_id', m.supersedes_id,
    'memory_tier', m.memory_tier,
    'importance_category', m.importance_category,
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

-- 4.3 public.chat_recall_ledger
create or replace function public.chat_recall_ledger(p_owner uuid, p_relationship uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  result jsonb;
begin
  if p_owner is null
     or exists(select from public.deletion_requests where user_id = p_owner)
     or not exists(
       select from public.relationships r
       join public.relationship_members rm on rm.relationship_id = r.id
       where r.id = p_relationship and r.status = 'active' and rm.user_id = p_owner
     )
  then
    raise exception 'FORBIDDEN';
  end if;
  with chosen as (
    (select m.id, e.field
       from private.memory_units m
       join private.memory_sources s on s.memory_id = m.id and s.source_table = 'profile_entries'
       join private.profile_entries e on e.id = s.source_id and e.owner_id = p_owner
      where m.owner_id = p_owner
        and m.scope_type = 'personal'
        and m.relationship_id is null
        and m.confirmation_state = 'confirmed'
        and m.lifecycle_state = 'active'
        and private.memory_unit_valid(m.id)
        and not exists(select from private.memory_sources other where other.memory_id = m.id and other.source_table <> 'profile_entries')
        and exists(
          select from private.memory_consents
           where owner_id = p_owner and relationship_id is null and purpose = 'profile_memory'
             and enabled and 'profile_entries' = any(source_tables)
        )
      order by e.field, m.id limit 5)
    union all
    (select m.id, 'inferred'
       from private.memory_units m
       cross join lateral (
         select 1 where private.memory_unit_valid(m.id)
           and private.portrait_in_scope(m.id, p_owner, p_relationship, 'personal_chat')
         offset 0
       ) authorized
      where m.owner_id = p_owner
        and m.scope_type = 'personal'
        and m.content is not null
        and m.confirmation_state = 'confirmed'
        and m.lifecycle_state = 'active'
        and not exists(select from private.memory_sources where memory_id = m.id and source_table = 'profile_entries')
        and exists(
          select from private.memory_consents
           where owner_id = p_owner and relationship_id is null
             and purpose = 'source_memory' and enabled
        )
      order by m.updated_at desc, m.id limit 32)
    union all
    (select m.id, 'shared'
       from private.memory_units m
      where m.relationship_id = p_relationship
        and m.scope_type = 'shared'
        and m.confirmation_state = 'confirmed'
        and m.lifecycle_state = 'active'
        and private.memory_unit_valid(m.id)
        and (
          select count(*)
            from private.memory_consents c
            join private.membership_epochs e on e.relationship_id = c.relationship_id
           where c.relationship_id = p_relationship
             and purpose = 'space_memory'
             and enabled
             and c.membership_epoch = e.epoch
        ) = 2
      order by m.updated_at desc, m.id limit 32)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', m.id,
    'version', m.version,
    'field', c.field,
    'updated_at', m.updated_at,
    'event_at', m.event_at,
    'valid_from', m.valid_from,
    'supersedes_id', m.supersedes_id,
    'memory_tier', m.memory_tier,
    'importance_category', m.importance_category,
    'scope_type', m.scope_type,
    'owner_id', m.owner_id,
    'relationship_id', m.relationship_id,
    'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end
  ) order by m.updated_at desc, m.id), '[]') into result
    from chosen c
    join private.memory_units m on m.id = c.id;
  return result;
end $$;

revoke all on function public.chat_recall_ledger(uuid, uuid) from public, anon, authenticated;
grant execute on function public.chat_recall_ledger(uuid, uuid) to service_role;

-- 4.4 public.chat_request_context (aligned projection keys with extend_chat_recall)
create or replace function public.chat_request_context(
  p_owner uuid,
  p_request uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  r private.chat_requests;
  s private.chat_input_snapshots;
  history jsonb;
  memories jsonb;
begin
  s := private.checked_chat_input(p_owner, p_request, p_token);
  if s.chat_memory_version is not null and not exists(
    select from private.chat_memory_settings
     where owner_id = p_owner and enabled and version = s.chat_memory_version
  ) then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into strict r
    from private.chat_requests
   where owner_id = p_owner and request_id = p_request;
  select coalesce(jsonb_agg(case when id = any(s.digest_ids)
      then jsonb_build_object('role', role, 'content', private.chat_history_excerpt(content), 'earlier', true)
      else jsonb_build_object('role', role, 'content', content) end order by created_at, id), '[]') into history
    from public.agent_messages
   where id = any(s.history_ids)
     and owner_id = p_owner
     and relationship_id = r.relationship_id
     and thread_id = s.thread_id;
  memories := '[]';
  if s.memory_snapshot is not null then
    select coalesce(jsonb_agg(private.with_chat_links(jsonb_build_object(
      'id', m.id,
      'version', m.version,
      'updated_at', m.updated_at,
      'event_at', m.event_at,
      'valid_from', m.valid_from,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'scope_type', m.scope_type,
      'owner_id', m.owner_id,
      'relationship_id', m.relationship_id,
      'field', coalesce(e.field, case when m.scope_type = 'shared' then 'shared'
        when m.context_tag = 'chat' and s.chat_memory_version is not null
          and private.chat_memory_allowed(m.id, p_owner, s.relationship_id) then 'chat'
        else 'inferred' end),
      'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end
    ))), '[]') into memories
      from private.memory_context_snapshots snap
      cross join jsonb_array_elements(snap.items) x
      join private.memory_units m on m.id = (x->>'id')::uuid
      left join private.memory_sources ms on ms.memory_id = m.id and ms.source_table = 'profile_entries'
      left join private.profile_entries e on e.id = ms.source_id
     where snap.id = s.memory_snapshot and snap.owner_id = p_owner;
  end if;
  return jsonb_build_object(
    'history', history,
    'expanded_history', s.expanded_history,
    'chat_memory_version', s.chat_memory_version,
    'confirmed_memories', memories,
    'mode', r.mode
  );
end $$;

revoke all on function public.chat_request_context(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.chat_request_context(uuid, uuid, uuid)
  to service_role;
alter function public.chat_request_context(uuid, uuid, uuid)
  set plan_cache_mode = force_generic_plan;

-- 4.5 public.extend_chat_recall
create or replace function public.extend_chat_recall(
  p_owner uuid,
  p_relationship uuid,
  p_request uuid,
  p_token uuid,
  p_candidates jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  s private.chat_input_snapshots;
  m private.memory_units;
  prior jsonb;
  additions jsonb := '[]';
  result jsonb := '[]';
  personal_enabled boolean;
  chat_enabled boolean := false;
  shared_enabled boolean;
  seen_personal int := 0;
  seen_shared int := 0;
  kept_personal int := 0;
  kept_shared int := 0;
  body text;
  ref jsonb;
begin
  if p_owner is null or (p_request is null) <> (p_token is null)
     or (p_request is not null and p_relationship is null)
  then
    raise exception 'FORBIDDEN';
  end if;
  if jsonb_typeof(p_candidates) is distinct from 'array' or jsonb_array_length(p_candidates) > 24 then
    raise exception 'INVALID_INPUT';
  end if;

  if p_request is null then
    perform private.lock_chat_owner(p_owner);
    if exists (select from public.deletion_requests where user_id = p_owner) then
      raise exception 'FORBIDDEN';
    end if;
    if p_relationship is null then
      if not exists (select from auth.users where id = p_owner) then
        raise exception 'FORBIDDEN';
      end if;
    elsif not exists (
      select from public.relationships r
      join public.relationship_members rm on rm.relationship_id = r.id
      where r.id = p_relationship and r.status = 'active' and rm.user_id = p_owner
    ) then
      raise exception 'FORBIDDEN';
    end if;
  else
    s := private.checked_chat_input(p_owner, p_request, p_token);
    if s.relationship_id is distinct from p_relationship or s.owner_id is distinct from p_owner then
      raise exception 'FORBIDDEN';
    end if;
    if s.memory_snapshot is null then
      return result;
    end if;
    select items into prior
      from private.memory_context_snapshots
     where id = s.memory_snapshot
       and owner_id = p_owner
       and relationship_id = p_relationship
       and scene = 'personal_chat'
       and expires_at > clock_timestamp()
       for update;
    if not found then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  personal_enabled := exists (
    select from private.memory_consents
     where owner_id = p_owner and relationship_id is null and purpose = 'source_memory' and enabled
  );
  shared_enabled := p_relationship is not null and (
    select count(*) = 2
      from private.memory_consents c
      join private.membership_epochs e on e.relationship_id = c.relationship_id and e.epoch = c.membership_epoch
      join public.relationship_members rm on rm.relationship_id = c.relationship_id and rm.user_id = c.owner_id
     where c.relationship_id = p_relationship
       and c.purpose = 'space_memory'
       and c.enabled
       and not exists (select from public.deletion_requests d where d.user_id = c.owner_id)
  );

  if p_request is not null then
    personal_enabled := personal_enabled and s.allow_personal_recall;
    chat_enabled := s.allow_personal_recall and s.chat_memory_version is not null and exists(
      select from private.chat_memory_settings
       where owner_id = p_owner and enabled and version = s.chat_memory_version
    );
    shared_enabled := shared_enabled and s.allow_shared_recall;
  end if;

  for m in
    with hints as materialized (
      select (x->>'id')::uuid as id, (x->>'version')::bigint as ver, min(ord) as pos
        from jsonb_array_elements(p_candidates) with ordinality h(x, ord)
       group by 1, 2
    )
    select u.*
      from hints h
      join private.memory_units u on u.id = h.id and u.version = h.ver
     where u.confirmation_state = 'confirmed'
       and u.lifecycle_state = 'active'
       and u.content is not null
       and (p_request is null or (u.created_at <= s.created_at and u.updated_at <= s.created_at))
       and (
         (u.scope_type = 'personal'
          and (personal_enabled or (chat_enabled and u.context_tag = 'chat'))
          and u.owner_id = p_owner
          and (u.relationship_id is null or (p_relationship is not null and u.relationship_id = p_relationship)))
         or (u.scope_type = 'shared' and shared_enabled and p_relationship is not null and u.relationship_id = p_relationship)
       )
     order by h.pos
  loop
    if m.scope_type = 'personal' then
      seen_personal := seen_personal + 1;
      continue when seen_personal > 12 or kept_personal >= 6;
    else
      seen_shared := seen_shared + 1;
      continue when seen_shared > 12 or kept_shared >= 6;
    end if;
    ref := jsonb_build_object('id', m.id, 'version', m.version);
    if p_request is not null and not prior @> jsonb_build_array(ref)
       and jsonb_array_length(prior) + jsonb_array_length(additions) >= (case when chat_enabled then 149 else 117 end) then
      continue;
    end if;

    continue when exists (select from private.memory_sources ms where ms.memory_id = m.id and ms.source_table = 'profile_entries');
    continue when private.memory_unit_valid(m.id) is not true;
    if m.scope_type = 'personal' then
      if m.context_tag = 'chat' and exists(
        select from private.memory_sources where memory_id = m.id and source_table = 'agent_messages'
      ) then
        continue when chat_enabled is not true
          or p_relationship is null
          or private.chat_memory_allowed(m.id, p_owner, p_relationship) is not true;
      else
        continue when personal_enabled is not true
          or private.portrait_in_scope(m.id, p_owner, p_relationship, 'personal_chat') is not true;
      end if;
      body := m.content;
      kept_personal := kept_personal + 1;
    else
      body := private.format_validated_shared_memory(m);
      continue when body is null;
      kept_shared := kept_shared + 1;
    end if;
    if p_request is not null and not prior @> jsonb_build_array(ref) then
      additions := additions || jsonb_build_array(ref);
    end if;
    result := result || jsonb_build_array(private.with_chat_links(jsonb_build_object(
      'id', m.id,
      'version', m.version,
      'updated_at', m.updated_at,
      'event_at', m.event_at,
      'valid_from', m.valid_from,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'scope_type', m.scope_type,
      'owner_id', m.owner_id,
      'relationship_id', m.relationship_id,
      'content', body,
      'field', case when m.scope_type = 'shared' then 'shared'
          when chat_enabled and m.context_tag = 'chat'
            and p_relationship is not null
            and private.chat_memory_allowed(m.id, p_owner, p_relationship) then 'chat'
          else 'inferred' end
    )));
  end loop;

  if p_request is not null and additions <> '[]'::jsonb then
    update private.memory_context_snapshots
       set items = prior || additions
     where id = s.memory_snapshot
       and owner_id = p_owner
       and relationship_id = p_relationship
       and items = prior
       and expires_at > clock_timestamp();
    if not found then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;
  return result;
end $$;

revoke all on function public.extend_chat_recall(uuid, uuid, uuid, uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.extend_chat_recall(uuid, uuid, uuid, uuid, jsonb)
  to service_role;

-- 4.6 Vector sync RPCs: expose bitemporal & classification columns while preserving
-- the profile_entries + agent_messages vector exclusion from 202612230174.
create or replace function public.claim_vector_changes(
  p_user uuid default null,
  p_limit int default 32
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  result jsonb;
  cutoff timestamptz := clock_timestamp();
  routes uuid[];
begin
  if p_user is not null then
    routes := array(
      select p_user
      union all
      select rm.relationship_id
        from public.relationship_members rm
        join public.relationships r on r.id = rm.relationship_id
       where rm.user_id = p_user and r.status = 'active'
    );
  end if;
  with global_due as (
    select v.memory_id from private.vector_changes v
     where p_user is null and v.available_at <= cutoff
     order by v.available_at, v.memory_id
     limit greatest(1, least(p_limit, 64)) for update of v skip locked
  ), scoped_due as (
    select v.memory_id from private.vector_changes v
     where p_user is not null and v.available_at <= cutoff
       and v.route_id = any(routes)
       and exists(
         select from private.memory_units m where m.id = v.memory_id and (
           (m.scope_type = 'personal' and m.owner_id = p_user) or
           (m.scope_type = 'shared' and exists(
             select from public.relationship_members rm
             join public.relationships r on r.id = rm.relationship_id
             where rm.user_id = p_user and rm.relationship_id = m.relationship_id and r.status = 'active'
           ))
         )
         offset 0
       )
     order by v.available_at, v.memory_id
     limit greatest(1, least(p_limit, 64)) for update of v skip locked
  ), due as (
    select memory_id from global_due union all select memory_id from scoped_due
  ), taken as (
    update private.vector_changes v
       set available_at = clock_timestamp() + interval '5 minutes',
           ticket = gen_random_uuid()
      from due
     where v.memory_id = due.memory_id
     returning v.memory_id, v.ticket
  ), candidates as materialized (
    select m.* from taken v cross join lateral (
      select * from private.memory_units u where u.id = v.memory_id offset 0
    ) m
  ), eligible as materialized (
    select m.* from candidates m
     where m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and not exists(select from private.memory_sources s where s.memory_id = m.id and s.source_table in ('profile_entries', 'agent_messages'))
       and not exists(select from public.deletion_requests d where d.user_id = m.owner_id)
  ), valid as materialized (
    select m.* from eligible m
    join private.valid_vector_roots(array(select id from eligible)) ok(id) on ok.id = m.id
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', v.memory_id,
    'ticket', v.ticket,
    'version', m.version,
    'owner_id', m.owner_id,
    'relationship_id', m.relationship_id,
    'scope_type', m.scope_type,
    'memory_type', m.memory_type,
    'context_tag', m.context_tag,
    'updated_at', m.updated_at,
    'event_at', m.event_at,
    'valid_from', m.valid_from,
    'valid_until', m.valid_until,
    'source_occurred_at', m.source_occurred_at,
    'supersedes_id', m.supersedes_id,
    'memory_tier', m.memory_tier,
    'importance_category', m.importance_category,
    'content', case when m.scope_type = 'shared' then private.format_validated_shared_memory(m::private.memory_units) else m.content end
  )), '[]')
    into result
    from taken v
    left join valid m on m.id = v.memory_id;
  return result;
end $$;

revoke all on function public.claim_vector_changes(uuid, int) from public, anon, authenticated;
grant execute on function public.claim_vector_changes(uuid, int) to service_role;

create or replace function public.vector_ledger_page(
  p_limit integer default 200,
  p_after uuid default null,
  p_user uuid default null
) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'version', m.version,
        'scope_type', m.scope_type,
        'owner_id', m.owner_id,
        'relationship_id', m.relationship_id,
        'memory_type', m.memory_type,
        'context_tag', m.context_tag,
        'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end,
        'updated_at', m.updated_at,
        'event_at', m.event_at,
        'valid_from', m.valid_from,
        'valid_until', m.valid_until,
        'source_occurred_at', m.source_occurred_at,
        'supersedes_id', m.supersedes_id,
        'memory_tier', m.memory_tier,
        'importance_category', m.importance_category
      )
      order by m.id asc
    ),
    '[]'::jsonb
  )
  from (
    select m.*
      from private.memory_units m
     where (p_after is null or m.id > p_after)
       and m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and private.memory_unit_valid(m.id) is true
       and not exists (
         select 1
           from private.memory_sources ms
          where ms.memory_id = m.id
            and ms.source_table in ('profile_entries', 'agent_messages')
       )
       and (
         m.owner_id is null
         or not exists (
           select 1 from public.deletion_requests d where d.user_id = m.owner_id
         )
       )
       and (
         p_user is null
         or (m.scope_type = 'personal' and m.owner_id = p_user)
         or (
           m.scope_type = 'shared'
           and exists (
             select 1
               from public.relationship_members rm
               join public.relationships r on r.id = rm.relationship_id
              where rm.relationship_id = m.relationship_id
                and rm.user_id = p_user
                and r.status = 'active'
           )
         )
       )
     order by m.id asc
     limit least(greatest(coalesce(p_limit, 200), 1), 500)
  ) m;
$$;

revoke all on function public.vector_ledger_page(integer, uuid, uuid) from public, anon, authenticated;
grant execute on function public.vector_ledger_page(integer, uuid, uuid) to service_role;

notify pgrst, 'reload schema';
commit;
