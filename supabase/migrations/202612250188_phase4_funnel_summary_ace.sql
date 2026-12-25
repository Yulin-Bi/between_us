-- Phase 4 memory system upgrade:
-- 1) Two-stage funnel ("short TTL recent episodic" -> "long-term portrait"):
--    - `private.apply_chat_memory` accepts optional `horizon` on `remember`
--      ('long_term' default -> memory_tier='semantic', importance_category='default', valid_until=null;
--       'recent' -> memory_tier='episodic', importance_category='transient', valid_until=clock_timestamp()+21d).
--    - Explicit `valid_until > clock_timestamp()` enforcement across `private.chat_memory_allowed`,
--      `public.chat_recall_ledger`, `public.extend_chat_recall`, `public.find_chat_memory`,
--      and `public.personal_portraits`.
--    - `public.list_cross_source_candidates` feeds authorized, unexpired, unsuppressed episodic
--      chat fragments (`context_tag='chat'`, `memory_tier='episodic'`) into `chat_messages` when
--      both `chat_memory_settings.enabled=true` and `source_memory` consent are active (returning
--      `'[]'::jsonb` when none exist to stay 100% compatible with existing regressions), and
--      `private.insert_cross_source_memory_candidates` verifies `chat_memory` evidence quotes.
-- 2) L0/L1 layered summary columns (`summary_l0`, `summary_l1`) on `private.memory_units` and
--    `public.personal_reviews` + source-version-bound narrative profile summary cache
--    `private.memory_profile_summaries` with atomic `service_role`-only RPCs
--    `public.get_verified_profile_summary` (0ms invalidation on any edit/archive/forget/revoke/expiry)
--    and `public.upsert_profile_summary`.
-- 3) ACE Bayesian utility metadata (`utility_meta` on `private.ace_advice_playbooks`),
--    strictly owner-isolated `private.personal_style_playbooks` for Mango personal style evolution,
--    and complete erasure cleanup in `public.execute_account_deletion` & `private.erase_private_data`.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- ============================================================================
-- 1. Additive schema extensions (100% backward-compatible & PGlite-safe)
-- ============================================================================
alter table private.memory_units
  add column if not exists summary_l0 text,
  add column if not exists summary_l1 text;

alter table public.personal_reviews
  add column if not exists summary_l0 text,
  add column if not exists summary_l1 text;

alter table private.ace_advice_playbooks
  add column if not exists utility_meta jsonb not null default '{}'::jsonb;

do $$
begin
  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_summary_l0_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_summary_l0_check
      check (
        summary_l0 is null
        or (
          length(btrim(summary_l0)) between 1 and 240
          and summary_l0 !~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'
        )
      );
  end if;

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'private.memory_units'::regclass
       and conname = 'memory_units_summary_l1_check'
  ) then
    alter table private.memory_units
      add constraint memory_units_summary_l1_check
      check (
        summary_l1 is null
        or (
          length(btrim(summary_l1)) between 1 and 600
          and summary_l1 !~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'
        )
      );
  end if;

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'public.personal_reviews'::regclass
       and conname = 'personal_reviews_summary_l0_check'
  ) then
    alter table public.personal_reviews
      add constraint personal_reviews_summary_l0_check
      check (
        summary_l0 is null
        or (
          length(btrim(summary_l0)) between 1 and 240
          and summary_l0 !~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'
        )
      );
  end if;

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'public.personal_reviews'::regclass
       and conname = 'personal_reviews_summary_l1_check'
  ) then
    alter table public.personal_reviews
      add constraint personal_reviews_summary_l1_check
      check (
        summary_l1 is null
        or (
          length(btrim(summary_l1)) between 1 and 600
          and summary_l1 !~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'
        )
      );
  end if;

  if not exists (
    select 1 from pg_catalog.pg_constraint
     where conrelid = 'private.ace_advice_playbooks'::regclass
       and conname = 'ace_advice_playbooks_utility_meta_object_check'
  ) then
    alter table private.ace_advice_playbooks
      add constraint ace_advice_playbooks_utility_meta_object_check
      check (jsonb_typeof(utility_meta) = 'object');
  end if;
end $$;

-- ============================================================================
-- 2. Source-version-bound narrative profile summary table & atomic RPCs
--    (NEVER serve stale cache: every read verifies exact set & version match)
-- ============================================================================
create table if not exists private.memory_profile_summaries (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  summary_text text not null check (
    length(btrim(summary_text)) between 1 and 4000
    and summary_text !~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'
  ),
  source_fingerprints jsonb not null check (jsonb_typeof(source_fingerprints) = 'array'),
  updated_at timestamptz not null default now()
);

alter table private.memory_profile_summaries enable row level security;
revoke all on table private.memory_profile_summaries
  from public, anon, authenticated, service_role;

-- Internal atomic verifier: returns TRUE iff `p_fingerprints` is a non-empty
-- deduplicated array of `{id, version}` that EXACTLY equals `p_owner`'s current
-- set of valid, confirmed, active, unexpired personal memories.
create or replace function private.profile_fingerprints_match(
  p_owner uuid,
  p_fingerprints jsonb
) returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  fp_len integer;
  fp_distinct integer;
  cur_count integer;
  matched_count integer;
begin
  if p_owner is null
     or p_fingerprints is null
     or jsonb_typeof(p_fingerprints) is distinct from 'array'
     or exists (select 1 from public.deletion_requests where user_id = p_owner)
  then
    return false;
  end if;

  fp_len := jsonb_array_length(p_fingerprints);
  if fp_len <= 0 then
    return false;
  end if;

  -- Every fingerprint element must be an exact {id, version} object with valid UUID & positive version.
  if exists (
    select 1
      from jsonb_array_elements(p_fingerprints) x
     where jsonb_typeof(x) is distinct from 'object'
        or x - array['id', 'version'] <> '{}'::jsonb
        or jsonb_typeof(x->'id') is distinct from 'string'
        or jsonb_typeof(x->'version') is distinct from 'number'
        or x->>'id' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
        or x->>'version' !~ '^[1-9][0-9]{0,17}$'
  ) then
    return false;
  end if;

  with stored as materialized (
    select (x->>'id')::uuid as id, (x->>'version')::bigint as version
      from jsonb_array_elements(p_fingerprints) x
  ), current_valid as materialized (
    select m.id, m.version
      from private.memory_units m
     where m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and private.memory_unit_valid(m.id) is true
  )
  select
    (select count(distinct id) from stored),
    (select count(*) from current_valid),
    (select count(*) from stored s join current_valid c on c.id = s.id and c.version = s.version)
    into fp_distinct, cur_count, matched_count;

  return fp_distinct = fp_len
     and cur_count = fp_len
     and matched_count = cur_count;
end $$;

revoke all on function private.profile_fingerprints_match(uuid, jsonb)
  from public, anon, authenticated, service_role;

create or replace function public.get_verified_profile_summary(p_owner uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  rec private.memory_profile_summaries;
begin
  if p_owner is null
     or exists (select 1 from public.deletion_requests where user_id = p_owner)
  then
    return null;
  end if;

  select * into rec
    from private.memory_profile_summaries
   where owner_id = p_owner;
  if not found then
    return null;
  end if;

  -- Atomic source-version & revocation check on EVERY read (0ms invalidation).
  if private.profile_fingerprints_match(p_owner, rec.source_fingerprints) is not true then
    return null;
  end if;

  return jsonb_build_object(
    'owner_id', rec.owner_id,
    'summary_text', rec.summary_text,
    'source_fingerprints', rec.source_fingerprints,
    'updated_at', rec.updated_at
  );
end $$;

create or replace function public.upsert_profile_summary(
  p_owner uuid,
  p_summary text,
  p_fingerprints jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  clean_summary text := btrim(coalesce(p_summary, ''));
  canonical_fps jsonb;
  saved private.memory_profile_summaries;
begin
  perform private.lock_ai_state();

  if p_owner is null
     or not exists (select 1 from auth.users where id = p_owner)
     or exists (select 1 from public.deletion_requests where user_id = p_owner)
  then
    raise exception 'FORBIDDEN';
  end if;

  if length(clean_summary) not between 1 and 4000
     or clean_summary !~ '[^[:space:]]'
     or clean_summary ~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'
  then
    raise exception 'INVALID_INPUT';
  end if;

  if p_fingerprints is null
     or jsonb_typeof(p_fingerprints) is distinct from 'array'
     or jsonb_array_length(p_fingerprints) <= 0
     or exists (
       select 1
         from jsonb_array_elements(p_fingerprints) x
        where jsonb_typeof(x) is distinct from 'object'
           or x - array['id', 'version'] <> '{}'::jsonb
           or jsonb_typeof(x->'id') is distinct from 'string'
           or jsonb_typeof(x->'version') is distinct from 'number'
           or x->>'id' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
           or x->>'version' !~ '^[1-9][0-9]{0,17}$'
     )
  then
    raise exception 'INVALID_INPUT';
  end if;

  -- Every supplied fingerprint must belong to p_owner, be confirmed+active+valid+unexpired,
  -- and match p_owner's exact current valid confirmed personal memory set.
  if private.profile_fingerprints_match(p_owner, p_fingerprints) is not true then
    raise exception 'STALE_CONTEXT';
  end if;

  select coalesce(
    jsonb_agg(
      jsonb_build_object('id', (x->>'id')::uuid, 'version', (x->>'version')::bigint)
      order by (x->>'id')::uuid
    ),
    '[]'::jsonb
  ) into canonical_fps
    from jsonb_array_elements(p_fingerprints) x;

  insert into private.memory_profile_summaries(owner_id, summary_text, source_fingerprints, updated_at)
  values (p_owner, clean_summary, canonical_fps, clock_timestamp())
  on conflict (owner_id) do update
     set summary_text = excluded.summary_text,
         source_fingerprints = excluded.source_fingerprints,
         updated_at = excluded.updated_at
  returning * into saved;

  return jsonb_build_object(
    'owner_id', saved.owner_id,
    'summary_text', saved.summary_text,
    'source_fingerprints', saved.source_fingerprints,
    'updated_at', saved.updated_at
  );
end $$;

revoke all on function
  public.get_verified_profile_summary(uuid),
  public.upsert_profile_summary(uuid, text, jsonb)
from public, anon, authenticated;
grant execute on function
  public.get_verified_profile_summary(uuid),
  public.upsert_profile_summary(uuid, text, jsonb)
to service_role;

-- ============================================================================
-- 3. ACE Bayesian utility persistence & strictly owner-isolated personal style
-- ============================================================================
create table if not exists private.personal_style_playbooks (
  owner_id uuid not null references auth.users(id) on delete cascade,
  dimension text not null check (
    dimension in ('verbosity', 'empathy_ratio', 'recap_tone', 'proactive_timing')
  ),
  option_key text not null check (
    length(btrim(option_key)) between 1 and 48
    and option_key !~ '[[:cntrl:]]'
  ),
  utility_meta jsonb not null default '{}'::jsonb check (jsonb_typeof(utility_meta) = 'object'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id, dimension, option_key)
);

alter table private.personal_style_playbooks enable row level security;
revoke all on table private.personal_style_playbooks
  from public, anon, authenticated, service_role;

create or replace function public.get_personal_style_playbook(p_owner uuid)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when p_owner is null
      or exists (select 1 from public.deletion_requests d where d.user_id = p_owner)
    then '[]'::jsonb
    else coalesce(
      (
        select jsonb_agg(
          jsonb_build_object(
            'dimension', p.dimension,
            'option_key', p.option_key,
            'utility_meta', p.utility_meta,
            'created_at', p.created_at,
            'updated_at', p.updated_at
          )
          order by p.dimension, p.option_key
        )
          from private.personal_style_playbooks p
         where p.owner_id = p_owner
      ),
      '[]'::jsonb
    )
  end;
$$;

create or replace function public.upsert_personal_style_utility(
  p_owner uuid,
  p_dimension text,
  p_option_key text,
  p_utility_meta jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  clean_dim text := btrim(coalesce(p_dimension, ''));
  clean_opt text := btrim(coalesce(p_option_key, ''));
  clean_meta jsonb := coalesce(p_utility_meta, '{}'::jsonb);
  saved private.personal_style_playbooks;
begin
  perform private.lock_ai_state();

  if p_owner is null
     or not exists (select 1 from auth.users where id = p_owner)
     or exists (select 1 from public.deletion_requests where user_id = p_owner)
  then
    raise exception 'FORBIDDEN';
  end if;

  if clean_dim not in ('verbosity', 'empathy_ratio', 'recap_tone', 'proactive_timing')
     or length(clean_opt) not between 1 and 48
     or clean_opt ~ '[[:cntrl:]]'
     or jsonb_typeof(clean_meta) is distinct from 'object'
     or pg_catalog.pg_column_size(clean_meta) > 4096
  then
    raise exception 'INVALID_INPUT';
  end if;

  insert into private.personal_style_playbooks(
    owner_id, dimension, option_key, utility_meta, created_at, updated_at
  ) values (
    p_owner, clean_dim, clean_opt, clean_meta, clock_timestamp(), clock_timestamp()
  )
  on conflict (owner_id, dimension, option_key) do update
     set utility_meta = excluded.utility_meta,
         updated_at = excluded.updated_at
  returning * into saved;

  return jsonb_build_object(
    'dimension', saved.dimension,
    'option_key', saved.option_key,
    'utility_meta', saved.utility_meta,
    'created_at', saved.created_at,
    'updated_at', saved.updated_at
  );
end $$;

revoke all on function
  public.get_personal_style_playbook(uuid),
  public.upsert_personal_style_utility(uuid, text, text, jsonb)
from public, anon, authenticated;
grant execute on function
  public.get_personal_style_playbook(uuid),
  public.upsert_personal_style_utility(uuid, text, text, jsonb)
to service_role;

-- Project `utility_meta` in `private.recipient_playbook` and accept it in
-- `public.finish_advice_feedback_evolution` (strictly additive, backward-compatible).
create or replace function private.recipient_playbook(p_relationship uuid, p_recipient uuid)
returns jsonb
language sql
stable
set search_path = ''
as $$
  select coalesce(jsonb_agg(
    jsonb_build_object(
      'id', r.rule_id,
      'section', r.section,
      'content', r.content,
      'helpful', r.helpful,
      'harmful', r.harmful,
      'neutral', r.neutral,
      'utility_meta', r.utility_meta,
      'created_at', r.created_at,
      'updated_at', r.updated_at
    )
    order by (r.helpful - r.harmful) desc, r.updated_at desc, r.rule_id
  ), '[]'::jsonb)
  from private.ace_advice_playbooks r
  where r.relationship_id = p_relationship
    and r.recipient_id = p_recipient
    and not exists (select from public.deletion_requests d where d.user_id = p_recipient);
$$;

revoke all on function private.recipient_playbook(uuid, uuid)
  from public, anon, authenticated, service_role;

create or replace function public.finish_advice_feedback_evolution(
  p_advice uuid,
  p_user uuid,
  p_token uuid,
  p_rules jsonb
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  job private.advice_feedback_evolutions;
  rid uuid;
begin
  perform private.lock_ai_state();
  select * into job from private.advice_feedback_evolutions where advice_id = p_advice and user_id = p_user;
  if not found or p_token is null or job.lease_token is distinct from p_token then
    raise exception 'STALE_CONTEXT';
  end if;
  if job.status = 'completed' then
    return;
  end if;
  if job.status <> 'running' or job.lease_expires_at <= clock_timestamp()
     or jsonb_typeof(p_rules) is distinct from 'array' then
    raise exception 'STALE_CONTEXT';
  end if;
  select a.relationship_id into rid
    from public.relationship_advice a
    join public.relationships r on r.id = a.relationship_id and r.status = 'active'
    join public.relationship_members m on m.relationship_id = r.id and m.user_id = p_user
    join public.advice_feedback f on f.advice_id = a.id and f.user_id = p_user
   where a.id = p_advice
     and a.target_user_id = p_user
     and f.feedback = job.feedback
     and coalesce(f.reason, '') = job.reason
     and not exists (select 1 from public.deletion_requests where user_id = p_user);
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;
  if jsonb_array_length(p_rules) > 20 then
    raise exception 'INVALID_PLAYBOOK';
  end if;

  if exists (
    select from jsonb_array_elements(p_rules) x
     where coalesce(length(btrim(x->>'id')), 0) not between 1 and 64
        or coalesce(length(btrim(x->>'content')), 0) not between 1 and 200
        or (
          x ? 'utility_meta'
          and jsonb_typeof(x->'utility_meta') <> 'null'
          and (
            jsonb_typeof(x->'utility_meta') is distinct from 'object'
            or pg_catalog.pg_column_size(x->'utility_meta') > 4096
          )
        )
  ) then
    raise exception 'INVALID_PLAYBOOK';
  end if;

  delete from private.ace_advice_playbooks
   where relationship_id = rid and recipient_id = p_user;

  insert into private.ace_advice_playbooks(
    relationship_id, recipient_id, rule_id, section, content,
    helpful, harmful, neutral, utility_meta, created_at, updated_at
  )
  select
    rid,
    p_user,
    btrim(x->>'id'),
    left(coalesce(nullif(btrim(x->>'section'), ''), 'action_strategy'), 32),
    btrim(x->>'content'),
    greatest(coalesce((x->>'helpful')::integer, 0), 0),
    greatest(coalesce((x->>'harmful')::integer, 0), 0),
    greatest(coalesce((x->>'neutral')::integer, 0), 0),
    case when x ? 'utility_meta' and jsonb_typeof(x->'utility_meta') = 'object'
      then x->'utility_meta' else '{}'::jsonb end,
    coalesce((x->>'created_at')::timestamptz, now()),
    coalesce((x->>'updated_at')::timestamptz, now())
  from jsonb_array_elements(p_rules) x;

  update private.advice_feedback_evolutions
     set status = 'completed',
         lease_expires_at = null,
         evolved_at = clock_timestamp()
   where advice_id = p_advice and user_id = p_user;
end $$;

revoke all on function public.finish_advice_feedback_evolution(uuid, uuid, uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.finish_advice_feedback_evolution(uuid, uuid, uuid, jsonb)
  to service_role;

-- ============================================================================
-- 4. Two-stage funnel: `horizon` on chat remember + TTL expiry enforcement +
--    authorized episodic chat fragments in offline cross-source consolidation
-- ============================================================================

-- 4.1 Enforce `valid_until > clock_timestamp()` directly in chat_memory_allowed.
create or replace function private.chat_memory_allowed(
  p_memory uuid,
  p_owner uuid,
  p_relationship uuid
) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists(
    select from private.memory_units m
    join private.memory_sources s on s.memory_id = m.id and s.source_table = 'agent_messages'
    join private.source_revisions v using (source_table, source_id)
    where m.id = p_memory
      and m.scope_type = 'personal'
      and m.owner_id = p_owner
      and m.relationship_id = p_relationship
      and m.context_tag = 'chat'
      and m.lifecycle_state = 'active'
      and m.confirmation_state = 'confirmed'
      and m.content is not null
      and (m.valid_until is null or m.valid_until > clock_timestamp())
      and v.owner_id = p_owner
      and v.relationship_id = p_relationship
      and v.revision = s.source_version
      and not v.deleted
      and s.source_authorization = private.chat_source_authorization(s.source_id)
  );
$$;

revoke all on function private.chat_memory_allowed(uuid, uuid, uuid)
  from public, anon, authenticated, service_role;

-- 4.2 Keep 4-arg private.record_chat_memory signature intact, defaulting long-term
--     chat memories to memory_tier='semantic', importance_category='default', valid_until=null.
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
    valid_from, valid_until, source_occurred_at, memory_tier, importance_category
  ) values (
    'personal', p_owner, p_relationship, 'episode', 'chat', memory_text,
    'confirmed', a, 'ADD',
    jsonb_build_array(jsonb_build_object('source_id', p_user_message, 'quote', source_excerpt)),
    clock_timestamp(), null, msg_created_at, 'semantic', 'default'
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

-- 4.3 Support optional `horizon` ('long_term' default | 'recent') on `remember`
--     in `private.apply_chat_memory` while preserving all Phase 2 batch-forget
--     and Phase 3 supersedes_id semantics.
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
  horizon text := 'long_term';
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
     or p_action - array['op', 'content', 'quote', 'target', 'version', 'targets', 'grantVersion', 'subject', 'horizon'] <> '{}'::jsonb
  then
    raise exception 'INVALID_INPUT';
  end if;

  if p_action ? 'horizon' then
    if op <> 'remember' then
      raise exception 'INVALID_INPUT';
    end if;
    if jsonb_typeof(p_action->'horizon') <> 'null' then
      if jsonb_typeof(p_action->'horizon') is distinct from 'string'
         or p_action->>'horizon' not in ('long_term', 'recent')
      then
        raise exception 'INVALID_INPUT';
      end if;
      horizon := p_action->>'horizon';
    end if;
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

      if not is_chat_source then
        insert into private.vector_changes(memory_id, route_id, available_at)
        values (m.id, s.owner_id, clock_timestamp())
        on conflict (memory_id) do update
           set ticket = gen_random_uuid(),
               available_at = clock_timestamp(),
               route_id = excluded.route_id;
      end if;
    end loop;

    update private.context_artifacts
       set context_allowed = false
     where artifact_kind = 'agent_message'
       and owner_id = s.owner_id
       and artifact_id in (s.result_user, s.result_assistant);

    insert into private.memory_audit(
      actor_id, operation, memory_id, purpose, status,
      scope_type, relationship_id, layer, decision, reason_code, detail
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
    if op = 'remember' and horizon = 'recent' then
      update private.memory_units
         set memory_tier = 'episodic',
             importance_category = 'transient',
             valid_until = clock_timestamp() + interval '21 days'
       where id = matching;
    elsif op = 'remember' then
      update private.memory_units
         set memory_tier = 'semantic',
             importance_category = 'default',
             valid_until = null
       where id = matching;
    elsif op = 'update' and target is not null and target is distinct from matching then
      update private.memory_units
         set supersedes_id = target
       where id = matching;
    end if;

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
    actor_id, operation, memory_id, purpose, status,
    scope_type, relationship_id, layer, decision, reason_code, detail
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
        'horizon', case when op = 'remember' then horizon end,
        'superseded_id', case when target is distinct from matching then target end
      )
    )
  );
end $$;

revoke all on function private.apply_chat_memory(private.chat_input_snapshots, text, jsonb)
  from public, anon, authenticated, service_role;

-- 4.4 Explicit TTL expiry filtering + L0/L1 projection in recall & portrait RPCs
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
        and (m.valid_until is null or m.valid_until > clock_timestamp())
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
        and (m.valid_until is null or m.valid_until > clock_timestamp())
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
        and (m.valid_until is null or m.valid_until > clock_timestamp())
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
    'valid_until', m.valid_until,
    'supersedes_id', m.supersedes_id,
    'memory_tier', m.memory_tier,
    'importance_category', m.importance_category,
    'summary_l0', m.summary_l0,
    'summary_l1', m.summary_l1,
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
      'valid_until', m.valid_until,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'summary_l0', m.summary_l0,
      'summary_l1', m.summary_l1,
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
    -- Enforce memory_unit_valid (which checks valid_until > clock_timestamp()) inside the
    -- bounded 12-hint validation loop, plus an explicit valid_until guard as defense-in-depth.
    continue when private.memory_unit_valid(m.id) is not true;
    continue when m.valid_until is not null and m.valid_until <= clock_timestamp();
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
      'valid_until', m.valid_until,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'summary_l0', m.summary_l0,
      'summary_l1', m.summary_l1,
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
       and (m.valid_until is null or m.valid_until > clock_timestamp())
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
       and (p_archived or m.valid_until is null or m.valid_until > clock_timestamp())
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
    'summary_l0', m.summary_l0,
    'summary_l1', m.summary_l1,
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

-- 4.5 Feed authorized, unexpired, unsuppressed episodic chat fragments into
--     `public.list_cross_source_candidates` (`chat_messages`) while remaining
--     100% identical to pre-Phase-4 output when no episodic chat rows exist.
create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15,
  p_min_items integer default 3,
  p_min_chars integer default 60,
  p_max_pending_candidates integer default 6
) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  with grouped as materialized (
    select q.owner_id, q.relationship_id, count(*) n, sum(q.chars) chars,
           min(q.queued_at) oldest, bool_or(q.continuation) continuation
      from private.portrait_changes q
     where q.relationship_id is null or exists(
       select from public.relationship_members rm
       join public.relationships r on r.id = rm.relationship_id
       where rm.relationship_id = q.relationship_id and rm.user_id = q.owner_id and r.status = 'active')
     group by q.owner_id, q.relationship_id
  ), choice as (
    select distinct on (g.owner_id) g.owner_id, g.relationship_id,
           w.last_memory_consolidated_at, w.last_memory_source_at,
           w.last_memory_source_table, w.last_memory_source_id,
           least(g.oldest, m.oldest) oldest
      from grouped g
      left join grouped m on m.owner_id = g.owner_id
        and g.relationship_id is not null and m.relationship_id is null
      left join private.user_worker_state w on w.user_id = g.owner_id
     where (w.memory_retry_at is null or w.memory_retry_at <= now())
       and not exists(select from public.deletion_requests d where d.user_id = g.owner_id)
       and (g.continuation or m.continuation or (
         (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at <= now() -
           make_interval(hours => least(greatest(coalesce(p_hours, 72), 1), 720)))
         and g.n + coalesce(m.n, 0) >= least(greatest(coalesce(p_min_items, 3), 1), 50)
         and g.chars + coalesce(m.chars, 0) >= least(greatest(coalesce(p_min_chars, 60), 0), 5000)
       ))
     order by g.owner_id, g.continuation desc, g.oldest, g.relationship_id nulls first
  ), ordered as (
    select * from choice
     order by last_memory_consolidated_at asc nulls first, oldest, owner_id
     offset 0
  ), activity as materialized (
    select * from ordered c
     where (select count(*) from (select 1 from private.memory_units m
            where m.owner_id = c.owner_id and m.scope_type = 'personal' and m.content is not null
              and m.confirmation_state = 'candidate' and m.lifecycle_state = 'active'
              and private.memory_unit_valid(m.id)
            limit least(greatest(coalesce(p_max_pending_candidates, 6), 1), 50)) capped)
            < least(greatest(coalesce(p_max_pending_candidates, 6), 1), 50)
     order by last_memory_consolidated_at asc nulls first, oldest, owner_id
     limit least(greatest(coalesce(p_limit, 15), 1), 50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id', u.owner_id,
    'new_item_count', batch.n, 'new_total_chars', batch.chars,
    'memos', batch.memos, 'emotions', batch.emotions, 'chat_messages', chat_episodic.messages,
    'source_refs', batch.refs, 'existing_memories', existing.memories, 'existing_memory_refs', existing.refs,
    'checkpoint', jsonb_build_object(
      'previous_at', u.last_memory_source_at, 'previous_table', u.last_memory_source_table,
      'previous_id', u.last_memory_source_id, 'has_more', batch.n > 15,
      'pending_through', case when batch.n > 15 then batch.through end,
      'scope', batch.scope_id, 'pending_scope', u.relationship_id,
      'inputs_hash', md5(jsonb_build_array(batch.refs, existing.refs, batch.scope_id, u.relationship_id,
        batch.n > 15, case when batch.n > 15 then extract(epoch from batch.through) end)::text)
    )
  ) order by u.last_memory_consolidated_at asc nulls first, u.oldest, u.owner_id), '[]')
  from activity u
  cross join lateral (
    with authorized as materialized (
      select q.*, private.memory_source_authorization(q.source_table, q.source_id) as auth
        from private.portrait_changes q
       where q.owner_id = u.owner_id and (q.relationship_id is null or q.relationship_id = u.relationship_id)
    ), ranked as (
      select a.*, count(*) over () n, sum(a.chars) over () total,
             max(a.queued_at) over () through, bool_or(a.continuation) over () carry
        from authorized a where a.auth is not null
       order by a.continuation desc, a.origin_at, a.source_table, a.source_id limit 15
    )
    select max(q.n) n, max(q.total) chars, max(q.through) through,
      (array_agg(q.relationship_id) filter(where q.relationship_id is not null))[1] scope_id,
      coalesce(jsonb_agg(jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content,
        'created_at', p.created_at, 'revision', q.revision) order by q.origin_at, q.source_id)
        filter(where p.id is not null), '[]') memos,
      coalesce(jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content,
        'created_at', n.created_at, 'revision', q.revision) order by q.origin_at, q.source_id)
        filter(where n.id is not null), '[]') emotions,
      jsonb_agg(jsonb_build_object('table', q.source_table, 'id', q.source_id,
        'revision', q.revision, 'authorization', q.auth, 'ticket', q.ticket)
        order by q.origin_at, q.source_table, q.source_id) refs
      from ranked q
      left join public.personal_items p on q.source_table = 'personal_items' and p.id = q.source_id
      left join public.private_notes n on q.source_table = 'private_notes' and n.id = q.source_id
     having bool_or(q.carry) or (max(q.n) >= least(greatest(coalesce(p_min_items, 3), 1), 50)
         and max(q.total) >= least(greatest(coalesce(p_min_chars, 60), 0), 5000))
  ) batch
  cross join lateral (
    -- Two-stage funnel: include up to 6 recent, unexpired, unsuppressed episodic
    -- chat fragments ONLY when both `chat_memory_settings.enabled = true` AND
    -- `source_memory` consent are active. Cheap column filters run first so
    -- owners without episodic chat rows invoke zero extra validity checks.
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', cm.id,
          'version', cm.version,
          'role', 'user',
          'content', cm.content,
          'created_at', cm.created_at,
          'updated_at', cm.updated_at,
          'valid_until', cm.valid_until
        )
        order by cm.created_at asc, cm.id asc
      ),
      '[]'::jsonb
    ) as messages
      from (
        select m.id, m.version, m.content, m.created_at, m.updated_at, m.valid_until
          from (
            select m0.id, m0.version, m0.content, m0.created_at, m0.updated_at,
                   m0.valid_until, m0.relationship_id
              from private.memory_units m0
             where m0.owner_id = u.owner_id
               and m0.scope_type = 'personal'
               and m0.context_tag = 'chat'
               and m0.memory_tier = 'episodic'
               and m0.confirmation_state = 'confirmed'
               and m0.lifecycle_state = 'active'
               and m0.content is not null
               and (m0.valid_until is null or m0.valid_until > clock_timestamp())
               and (batch.scope_id is null or m0.relationship_id = batch.scope_id)
               and exists (
                 select 1 from private.chat_memory_settings g
                  where g.owner_id = u.owner_id and g.enabled
               )
               and exists (
                 select 1 from private.memory_consents c
                  where c.owner_id = u.owner_id
                    and c.relationship_id is null
                    and c.purpose = 'source_memory'
                    and c.enabled
               )
               and exists (
                 select 1 from public.relationships r
                 join public.relationship_members rm on rm.relationship_id = r.id
                  where r.id = m0.relationship_id
                    and r.status = 'active'
                    and rm.user_id = u.owner_id
               )
               and not exists (
                 select 1 from private.memory_suppressions sup
                  where sup.owner_id = u.owner_id
                    and sup.source_table = 'memory_units'
                    and sup.source_id = m0.id
               )
             order by m0.updated_at desc, m0.id desc
             limit 12
          ) m
         where private.chat_memory_allowed(m.id, u.owner_id, m.relationship_id) is true
           and private.memory_unit_valid(m.id) is true
         order by m.updated_at desc, m.id desc
         limit 6
      ) cm
  ) chat_episodic
  cross join lateral (
    with history as not materialized (
      select id, version, content, memory_type, confirmation_state, created_at, updated_at, user_authored
        from private.memory_units
       where owner_id = u.owner_id and scope_type = 'personal'
         and content is not null and confirmation_state in ('confirmed', 'candidate') and lifecycle_state = 'active'
         and (relationship_id is null or relationship_id = batch.scope_id)
    ), head as materialized (
      select * from history order by updated_at desc, id limit 25
    ), visible as materialized (
      select * from head m where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id, u.owner_id, batch.scope_id, 'personal_chat')
    ), recent as materialized (
      select * from visible
      union all
      (select m.* from (select * from history order by updated_at desc, id offset 25) m
       where private.memory_unit_valid(m.id)
         and private.portrait_in_scope(m.id, u.owner_id, batch.scope_id, 'personal_chat')
       order by m.updated_at desc, m.id
       limit (case when (select count(*) from head) = 25 then 25 - (select count(*) from visible) else 0 end))
    ), corrections as materialized (
      select fragment[1] body, max(item->>'created_at') newest
        from jsonb_array_elements(case when (select count(*) from recent) = 25
          then batch.memos || batch.emotions else '[]'::jsonb end) item
       cross join lateral regexp_matches(item->>'content',
         '(.{0,32}(?:不再|再也不|不喜欢|不想|不爱|不喝|不吃|不去|而是|取消|停止|戒掉|改为|改成|改到|改在|换成|换到|变成|变为|更正|调整为|调整到|推迟|提前|减少到|增加到).{0,40})') fragment
       group by fragment[1] order by newest desc, body limit 3
    ), topics as materialized (
      select regexp_replace(body,
        '之前|以前|原来|现在|最近|以后|不再|喜欢|习惯|每天|每周|每月|早上|上午|中午|下午|晚上|调整|改为|改成|变成|改到|换成|更正|还是|开始|已经|一起|自己|真的|一个|这个|第[0-9]+', ' ', 'g') cleaned,
        substring(body from '(喜欢|习惯|偏爱|偏好|喜爱|爱好)') verb,
        case when body ~ '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])' then '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])'
          else '[0-9一二三四五六七八九十百两零]+ *' ||
            substring(body from '[0-9一二三四五六七八九十百两零]+ *(次|杯|份|圈|元|块|斤|公里|千米|分钟|小时|毫升|公斤|克)') end unit_pattern
        from corrections
    ), hints as materialized (
      select array_agg(distinct term) terms, array_agg(distinct '%' || term || '%') patterns, unit_pattern, verb
        from topics
       cross join lateral generate_series(1, length(cleaned) - 1) i
       cross join lateral (select substr(cleaned, i, 2) term) t
       where term collate "C" ~ '^[一-龥a-zA-Z]{2}$' and term !~ '[我的你了是在把将不想个]'
       group by cleaned, unit_pattern, verb
    ), scored as (
      select h.id, h.updated_at, max(h.score) score
        from hints c cross join lateral (
          select m.id, m.updated_at,
            (select count(*) + coalesce(bool_or(strpos(split_part(m.content, c.verb, 2), t) > 0)::int, 0)
               from unnest(c.terms) t where strpos(m.content, t) > 0) score
            from history m
           where m.confirmation_state = 'confirmed'
             and m.id not in (select id from recent order by updated_at desc, id limit 22)
             and m.content like any (c.patterns)
             and (c.unit_pattern is null or m.content ~ c.unit_pattern)
           offset 0
        ) h
       where h.score >= case when c.unit_pattern is not null or cardinality(c.terms) = 1 then 1 else 2 end
       group by h.id, h.updated_at
    ), compared as materialized (
      select m.id from (select * from scored order by score desc, updated_at desc, id offset 0) m
       where private.memory_unit_valid(m.id)
         and private.portrait_in_scope(m.id, u.owner_id, batch.scope_id, 'personal_chat')
       order by m.score desc, m.updated_at desc, m.id limit 3
    ), chosen as (
      select id, version, content, memory_type, confirmation_state, created_at, updated_at, user_authored
        from private.memory_units where id in (select id from compared)
      union all
      (select * from recent where id not in (select id from compared)
       order by updated_at desc, id limit (25 - (select count(*) from compared)))
    )
    select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version, 'content', m.content,
              'type', m.memory_type, 'state', m.confirmation_state,
              'created_at', m.created_at, 'updated_at', m.updated_at,
              'user_authored', m.user_authored) order by m.updated_at desc, m.id), '[]') memories,
           coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version)
              order by m.updated_at desc, m.id), '[]') refs
      from chosen m
  ) existing;
$$;

revoke all on function public.list_cross_source_candidates(integer, integer, integer, integer, integer)
  from public, anon, authenticated;
grant execute on function public.list_cross_source_candidates(integer, integer, integer, integer, integer)
  to service_role;

-- 4.6 Allow verified `chat_memory` evidence quotes + optional `summary_l0`/`summary_l1`
--     in `private.insert_cross_source_memory_candidates`.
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
  cand_l0 text;
  cand_l1 text;
  ev_origin_at timestamptz;
  body text;
  basis jsonb;
  ev jsonb;
  evidence_content text;
  chat_mem_rel uuid;
  chat_mem_created timestamptz;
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

    cand_l0 := null;
    if x ? 'summary_l0' and jsonb_typeof(x->'summary_l0') <> 'null' then
      if jsonb_typeof(x->'summary_l0') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_l0 := nullif(btrim(x->>'summary_l0'), '');
      if cand_l0 is not null and (length(cand_l0) > 240 or cand_l0 ~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]') then
        raise exception 'INVALID_MEMORY';
      end if;
    end if;

    cand_l1 := null;
    if x ? 'summary_l1' and jsonb_typeof(x->'summary_l1') <> 'null' then
      if jsonb_typeof(x->'summary_l1') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_l1 := nullif(btrim(x->>'summary_l1'), '');
      if cand_l1 is not null and (length(cand_l1) > 600 or cand_l1 ~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]') then
        raise exception 'INVALID_MEMORY';
      end if;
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
        then
          raise exception 'INVALID_MEMORY';
        end if;

        if ev->>'table' = 'chat_memory' then
          -- Live verify authorized, unexpired, unsuppressed episodic chat fragment owned by p_owner.
          if not exists (
            select 1 from private.chat_memory_settings g
             where g.owner_id = p_owner and g.enabled
          ) then
            raise exception 'STALE_CONTEXT';
          end if;
          begin
            select m.content, m.relationship_id, m.created_at
              into evidence_content, chat_mem_rel, chat_mem_created
              from private.memory_units m
             where m.id = (ev->>'id')::uuid
               and m.owner_id = p_owner
               and m.scope_type = 'personal'
               and m.context_tag = 'chat'
               and m.memory_tier = 'episodic'
               and m.confirmation_state = 'confirmed'
               and m.lifecycle_state = 'active'
               and (m.valid_until is null or m.valid_until > clock_timestamp())
               and (relevant_relationship is null or m.relationship_id = relevant_relationship)
               and private.chat_memory_allowed(m.id, p_owner, m.relationship_id) is true
               and private.memory_unit_valid(m.id) is true;
          exception when others then
            raise exception 'INVALID_MEMORY';
          end;
          if not found or coalesce(strpos(evidence_content, ev->>'quote'), 0) = 0 then
            raise exception 'INVALID_MEMORY';
          end if;
          if cand_source_occurred_at is null and chat_mem_created is not null then
            cand_source_occurred_at := chat_mem_created;
          end if;
        else
          if not exists (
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
      scope_type, owner_id, relationship_id, memory_type, content,
      summary_l0, summary_l1,
      authorization_snapshot, factual_basis, context_tag, confidence,
      event_at, valid_from, valid_until, source_occurred_at,
      memory_tier, importance_category,
      operation, related_memory, related_memory_version,
      conflict_kind, conflict_reason,
      confirmation_state, lifecycle_state
    ) values (
      'personal', p_owner, relevant_relationship, mapped_type, body,
      cand_l0, cand_l1,
      v_primary_auth, basis, mapped_tag, 0.85,
      cand_event_at, cand_valid_from, clock_timestamp() + interval '180 days', cand_source_occurred_at,
      cand_tier, cand_importance,
      op, linked_id, linked_version,
      cand_conflict_kind, cand_conflict_reason,
      'candidate', 'active'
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

-- ============================================================================
-- 5. Complete account deletion & private-data erasure cleanup
--    (clears narrative profile summaries, personal style playbooks, and ACE state)
-- ============================================================================
create or replace function public.execute_account_deletion(p_user uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  req public.deletion_requests;
begin
  if p_user is null then
    raise exception 'DELETION_NOT_DUE';
  end if;

  perform private.lock_ai_state();
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_user::text, 96001));

  select * into req
  from public.deletion_requests
  where user_id = p_user
  for update;

  if not found then
    if exists (select from private.account_deletion_fences where user_id = p_user and completed) then
      return;
    end if;
    raise exception 'DELETION_NOT_DUE';
  end if;

  if req.status <> 'executing' and req.scheduled_at > now() then
    raise exception 'DELETION_NOT_DUE';
  end if;

  insert into private.account_deletion_fences(user_id)
  values (p_user)
  on conflict do nothing;

  perform private.seal_former_pairs(array(
    select r.id
    from public.relationships r
    join public.relationship_members m on m.relationship_id = r.id
    where m.user_id = p_user
      and r.status = 'active'
      and not r.is_companion
      and exists (
        select from public.relationship_members other
        where other.relationship_id = r.id and other.user_id <> p_user
      )
  ));

  perform private.clear_chat_memories(p_user);
  delete from private.chat_memory_settings where owner_id = p_user;

  -- Phase 4: immediately erase narrative profile summary & personal style playbooks
  delete from private.memory_profile_summaries where owner_id = p_user;
  delete from private.personal_style_playbooks where owner_id = p_user;

  update public.deletion_requests
  set status = 'executing'
  where user_id = p_user;

  -- Drop this owner's recovery records once before SET NULL cascades.
  delete from private.chat_requests where owner_id = p_user;

  -- Plaza & drift bottle cleanup
  delete from public.plaza_reports where reporter_id = p_user;
  delete from public.plaza_user_state where user_id = p_user;
  delete from public.plaza_hidden_posts where user_id = p_user;
  delete from public.plaza_post_likes where user_id = p_user;
  delete from public.plaza_comments where author_id = p_user;
  delete from public.plaza_posts where author_id = p_user;
  delete from public.drift_bottles where sender_id = p_user;
  update public.drift_bottles
  set status = 'floating',
      picker_id = null,
      picker_alias = null,
      picked_at = null,
      deadline_at = null
  where picker_id = p_user and status = 'pending';
  update public.drift_bottles
  set picker_id = null
  where picker_id = p_user and status <> 'pending';
  delete from public.drift_user_state where user_id = p_user;

  -- Companion & recipient ACE playbooks, vectors, worker state, and companion spaces
  delete from private.ace_advice_playbooks
  where recipient_id = p_user
     or relationship_id in (
       select id from public.relationships where created_by = p_user and is_companion = true
     );

  if to_regclass('private.openjiuwen_memory_vectors') is not null then
    execute 'delete from private.openjiuwen_memory_vectors
             where user_id = $1
                or scope_id = $2
                or scope_id in (
                  select ''shared:'' || id::text
                  from public.relationships
                  where created_by = $3 and is_companion = true
                )'
      using p_user::text, 'personal:' || p_user::text, p_user;
  end if;

  delete from private.user_worker_state where user_id = p_user;
  delete from public.relationships where created_by = p_user and is_companion = true;

  -- Advice feedback / deliveries
  delete from public.advice_feedback where user_id = p_user;
  delete from private.advice_recipient_state where user_id = p_user;
  delete from private.advice_deliveries where owner_id = p_user or target_id = p_user;

  -- Cancel in-progress negotiations (keep already AGREED shared records), invalidate proposals, revoke briefs
  update public.negotiations
  set status = 'CANCELLED', current_version = current_version + 1, generation_id = null
  where status <> 'AGREED'
    and id in (select negotiation_id from public.negotiation_contributions where user_id = p_user);
  update public.proposals
  set status = 'invalidated'
  where negotiation_id in (select negotiation_id from public.negotiation_contributions where user_id = p_user)
    and negotiation_id in (select id from public.negotiations where status = 'CANCELLED');
  update public.negotiation_contributions
  set approved_brief = null, approved_at = null, revoked_at = now()
  where user_id = p_user and revoked_at is null;

  -- Personal business data
  delete from public.negotiation_contributions where user_id = p_user;
  delete from public.private_notes where owner_id = p_user;
  delete from public.agent_messages where owner_id = p_user;
  delete from public.agent_threads where owner_id = p_user;
  delete from public.personal_items where owner_id = p_user;
  delete from public.review_jobs where owner_id = p_user;
  delete from public.personal_reviews where owner_id = p_user;
  delete from public.ai_permissions where owner_id = p_user;
  delete from public.relationship_advice_settings where owner_id = p_user;
  delete from public.relationship_advice where source_user_id = p_user or target_user_id = p_user;
  delete from public.wish_card_replies where author_id = p_user;

  -- Leave all spaces; delete empty spaces with no remaining members; anonymize profile
  delete from public.relationship_members where user_id = p_user;
  delete from public.relationships r
  where not exists (select 1 from public.relationship_members m where m.relationship_id = r.id);
  update public.profiles set display_name = '已注销用户' where id = p_user;

  -- Contributions, advice jobs, memory ledger, profiles, snapshots, and charges
  delete from public.contribution_versions where user_id = p_user;
  delete from private.advice_jobs where owner_id = p_user or target_id = p_user;
  delete from private.advice_source_events where owner_id = p_user;

  delete from private.memory_units
  where owner_id = p_user or authorization_snapshot->'processing_epochs' ? p_user::text;
  delete from private.memory_consents where owner_id = p_user;
  delete from private.memory_suppressions where owner_id = p_user;
  delete from private.context_artifacts where owner_id = p_user;
  update private.memory_outbox
  set status = 'cancelled', lease_token = null, lease_until = null
  where authorization_snapshot->'processing_epochs' ? p_user::text
    and status in ('pending', 'running');

  delete from private.profile_entries where owner_id = p_user;
  delete from private.preference_state where owner_id = p_user;
  delete from private.memory_suppressions where owner_id = p_user;

  delete from private.chat_requests where owner_id = p_user;
  delete from private.memory_context_snapshots where owner_id = p_user;

  delete from private.negotiation_memory_snapshots
  where owner_id = p_user or processing_epochs ? p_user::text;
  delete from private.negotiation_charges where owner_id = p_user;
end;
$$;

revoke all on function public.execute_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;

create or replace function private.erase_private_data()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  n public.negotiations;
begin
  perform private.lock_ai_state();
  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;

  update private.chat_requests
  set result_thread = null, result_user = null, result_assistant = null
  where owner_id = uid and result_thread is not null;

  insert into private.chat_memory_settings(owner_id, enabled, version, enabled_at)
  values (uid, false, 2, null)
  on conflict (owner_id) do update
    set enabled = false,
        enabled_at = null,
        version = private.chat_memory_settings.version + 1;

  perform private.clear_chat_memories(uid);

  -- Phase 4: erase derived narrative summary and personal/recipient ACE utility state
  delete from private.memory_profile_summaries where owner_id = uid;
  delete from private.personal_style_playbooks where owner_id = uid;
  delete from private.ace_advice_playbooks where recipient_id = uid;

  insert into private.processing_epochs(user_id, epoch)
  values (uid, 1)
  on conflict(user_id) do update set epoch = private.processing_epochs.epoch + 1;

  update public.ai_permissions
  set enabled = false, version = version + 1, updated_at = now()
  where owner_id = uid;

  for n in
    select * from public.negotiations
    where id in (select negotiation_id from public.negotiation_contributions where user_id = uid)
    order by id
    for update
  loop
    if n.status <> 'AGREED' then
      update public.negotiations
      set status = 'CANCELLED', current_version = current_version + 1, generation_id = null
      where id = n.id;
      update public.proposals set status = 'invalidated' where negotiation_id = n.id;
      update public.negotiation_contributions
      set approved_brief = null, approved_at = null, revoked_at = now()
      where negotiation_id = n.id;
    end if;
  end loop;

  delete from public.negotiation_contributions where user_id = uid;
  delete from public.private_notes where owner_id = uid;
  delete from public.agent_threads where owner_id = uid;
  delete from public.personal_items where owner_id = uid;
  delete from public.review_jobs where owner_id = uid;

  delete from public.contribution_versions where user_id = uid;
  delete from private.advice_jobs where owner_id = uid or target_id = uid;
  delete from private.advice_source_events where owner_id = uid;

  update private.memory_consents set enabled = false where owner_id = uid;
  delete from private.memory_units where owner_id = uid;
  delete from private.context_artifacts where owner_id = uid;
  delete from public.relationship_advice where source_user_id = uid or target_user_id = uid;

  delete from private.profile_entries where owner_id = uid;
  update private.preference_state
  set onboarding_status = 'skipped', version = version + 1
  where owner_id = uid;
end;
$$;

revoke all on function private.erase_private_data() from public, anon, service_role;
grant execute on function private.erase_private_data() to authenticated;

notify pgrst, 'reload schema';
commit;
