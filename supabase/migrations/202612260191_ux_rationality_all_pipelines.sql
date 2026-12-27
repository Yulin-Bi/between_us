-- Batch 2C: Consolidated UX & functional rationality upgrades across all
-- database RPC pipelines (chat context, negotiation alignment & mediation,
-- cross-source memory consolidation & TTL permanence, personal memory state,
-- periodic reviews, cross-user advice filtering, Mango proactive care, and
-- companion space badges).
--
-- Security & isolation invariants preserved:
-- 1. Zero cross-person leakage, zero consent/epoch/revocation bypasses.
-- 2. 2A layered scope enforced in cross-source consolidation: global memo
--    batches (scope_id is null) only admit solo companion-space episodic chats,
--    never two-person space chat memories.
-- 3. Derived portraits citing chat_memory attach the underlying agent_messages
--    source row so chat deletion/editing/forgetting or disabling chat memory
--    synchronously invalidates/deletes derived portraits and purges vectors.
-- 4. Direct evidence mounting prevents forgetting one wrong candidate from
--    suppressing innocent memos in the same batch.
-- 5. Solo companion spaces (is_companion = true) are excluded from cross-user
--    advice enqueueing and claiming.

begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- ============================================================================
-- 1. public.chat_request_context: expose `is_companion` for solo space detection
-- ============================================================================
create or replace function public.chat_request_context(
  p_owner uuid,
  p_request uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
set plan_cache_mode to 'force_generic_plan'
as $$
declare
  r private.chat_requests;
  s private.chat_input_snapshots;
  history jsonb;
  memories jsonb;
begin
  s := private.checked_chat_input(p_owner, p_request, p_token);
  if s.chat_memory_version is not null and not exists (
    select 1 from private.chat_memory_settings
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
      'companion_global', (
        m.scope_type = 'personal'
        and m.context_tag = 'chat'
        and private.is_companion_space_member(p_owner, m.relationship_id)
      ),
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
    'mode', r.mode,
    'is_companion', coalesce((select rel.is_companion from public.relationships rel where rel.id = r.relationship_id), false)
  );
end $$;

revoke all on function public.chat_request_context(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.chat_request_context(uuid, uuid, uuid)
  to service_role;

-- ============================================================================
-- 2. public.negotiation_alignment_input: separate profile/inferred/chat buckets,
--    Beijing-date mood dedup, open todos beyond 7d, revision previous_proposal
--    & authorized shared agreements
-- ============================================================================
create or replace function public.negotiation_alignment_input(
  p_negotiation_id uuid,
  p_version integer,
  p_revision uuid,
  p_context boolean
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  u uuid := auth.uid();
  n public.negotiations;
  c public.negotiation_contributions;
  start_at timestamptz := statement_timestamp() - interval '7 days';
  info jsonb;
  items jsonb := '[]';
  prev_proposal jsonb := null;
  shared_agreements jsonb := '[]';
begin
  select * into n from public.negotiations where id = p_negotiation_id;
  if not found or u is null or not private.is_member(n.relationship_id)
    or not exists (
      select 1 from public.relationships r
       where r.id = n.relationship_id and r.status = 'active' and not r.is_companion
    )
    or (select count(*) from public.relationship_members m where m.relationship_id = n.relationship_id) <> 2
    or exists (
      select 1 from public.relationship_members m
      join public.deletion_requests d on d.user_id = m.user_id
       where m.relationship_id = n.relationship_id
    )
  then
    raise exception 'FORBIDDEN';
  end if;

  select * into c from public.negotiation_contributions where negotiation_id = n.id and user_id = u;
  if n.status <> 'COLLECTING'
    or n.current_version is distinct from p_version
    or n.expires_at <= clock_timestamp()
    or c.brief_revision is distinct from p_revision
    or (c.consent_version = p_version and c.approved_at is not null and c.revoked_at is null)
  then
    raise exception 'CONFLICT';
  end if;

  info := jsonb_build_object(
    'topic', n.topic,
    'membership', (select epoch from private.membership_epochs where relationship_id = n.relationship_id)
  );
  if p_context is not true then
    return info || jsonb_build_object('items', items);
  end if;

  -- Project profile preferences, inferred portraits, and authorized chat memories
  -- in separate bounded buckets so chat memories never starve explicit preferences.
  with profile_pool as materialized (
    select m.id, m.content, m.version, m.updated_at
      from private.memory_units m
      join private.memory_sources s on s.memory_id = m.id and s.source_table = 'profile_entries'
     where m.owner_id = u
       and m.scope_type = 'personal'
       and m.relationship_id is null
       and m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and m.content is not null
       and not exists (
         select 1 from private.memory_sources other
          where other.memory_id = m.id and other.source_table <> 'profile_entries'
       )
     order by m.updated_at desc, m.id
     limit 8
  ), profile_valid as (
    select 'profile'::text as kind, m.id, m.version, m.updated_at as ts,
           left(m.content, 160) as body, 1 as prio
      from profile_pool m
     where private.memory_unit_valid(m.id)
       and private.portrait_in_scope(m.id, u, n.relationship_id, 'personal_chat')
     order by m.updated_at desc, m.id
     limit 4
  ), inferred_pool as materialized (
    select m.id, m.content, m.version, m.updated_at
      from private.memory_units m
     where m.owner_id = u
       and m.scope_type = 'personal'
       and m.context_tag is distinct from 'chat'
       and (m.relationship_id is null or m.relationship_id = n.relationship_id)
       and m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and m.content is not null
       and not exists (
         select 1 from private.memory_sources ps
          where ps.memory_id = m.id and ps.source_table = 'profile_entries'
       )
     order by m.updated_at desc, m.id
     limit 16
  ), inferred_valid as (
    select 'profile'::text as kind, m.id, m.version, m.updated_at as ts,
           left(m.content, 160) as body, 2 as prio
      from inferred_pool m
     where private.memory_unit_valid(m.id)
       and private.portrait_in_scope(m.id, u, n.relationship_id, 'personal_chat')
       and exists (select 1 from private.memory_sources s where s.memory_id = m.id)
     order by m.updated_at desc, m.id
     limit 4
  ), chat_pool as materialized (
    select m.id, m.content, m.version, m.updated_at, m.memory_tier
      from private.memory_units m
     where m.owner_id = u
       and m.scope_type = 'personal'
       and m.context_tag = 'chat'
       and m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and (
         m.relationship_id = n.relationship_id
         or private.is_companion_space_member(u, m.relationship_id)
       )
       and exists (
         select 1 from private.chat_memory_settings g
          where g.owner_id = u and g.enabled
       )
     order by (coalesce(m.memory_tier, 'semantic') <> 'episodic') desc, m.updated_at desc, m.id
     limit 12
  ), chat_valid as (
    select 'profile'::text as kind, m.id, m.version, m.updated_at as ts,
           left(m.content, 160) as body, 3 as prio
      from chat_pool m
     where private.chat_memory_allowed(m.id, u, n.relationship_id)
     order by (coalesce(m.memory_tier, 'semantic') <> 'episodic') desc, m.updated_at desc, m.id
     limit 4
  ), raw_moods as materialized (
    select id, created_at, mood
      from public.private_notes
     where owner_id = u
       and relationship_id = n.relationship_id
       and created_at between start_at and statement_timestamp()
       and mood is not null
     order by created_at desc, id
     limit 24
  ), auth_moods as (
    select m.id, s.revision as version, m.created_at as ts,
           to_char(m.created_at at time zone 'Asia/Shanghai', 'MM-DD') || ': ' || m.mood::text as body,
           (m.created_at at time zone 'Asia/Shanghai')::date as bj_day
      from raw_moods m
      join private.source_revisions s on s.source_table = 'private_notes' and s.source_id = m.id
     where s.owner_id = u
       and s.relationship_id = n.relationship_id
       and not s.deleted
       and private.memory_source_authorization('private_notes', m.id) is not null
  ), recent_moods as (
    select 'mood'::text as kind, id, version, ts, body, 0 as prio
      from (
        select distinct on (bj_day) id, version, ts, body
          from auth_moods
         order by bj_day desc, ts desc, id
      ) dedup
     order by ts desc, id
     limit 3
  ), raw_life as materialized (
    select id, created_at, content
      from public.personal_items
     where owner_id = u
       and created_at <= statement_timestamp()
       and (
         (kind = 'memo' and created_at >= start_at)
         or (kind = 'todo' and completed_at is null)
       )
     order by created_at desc, id
     limit 24
  ), recent_life as (
    select 'life'::text as kind, m.id, s.revision as version, m.created_at as ts,
           left(m.content, 140) as body, 0 as prio
      from raw_life m
      join private.source_revisions s on s.source_table = 'personal_items' and s.source_id = m.id
     where s.owner_id = u
       and s.relationship_id is null
       and not s.deleted
       and private.memory_source_authorization('personal_items', m.id) is not null
     order by m.created_at desc, m.id
     limit 4
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object('kind', kind, 'text', body, 'id', id, 'version', version)
      order by kind, prio, ts desc, id
    ),
    '[]'::jsonb
  ) into items
    from (
      select * from profile_valid
      union all
      select * from inferred_valid
      union all
      select * from chat_valid
      union all
      select * from recent_moods
      union all
      select * from recent_life
    ) q;

  if n.current_version > 1 then
    select jsonb_build_object(
      'title', p.title,
      'description', left(p.description, 400),
      'tasks_json', coalesce(p.tasks_json, '[]'::jsonb)
    ) into prev_proposal
      from public.proposals p
     where p.relationship_id = n.relationship_id
       and p.negotiation_id = n.id
       and p.version = n.current_version - 1
       and p.status = 'invalidated'
       and exists (
         select 1 from public.proposal_votes v
          where v.proposal_id = p.id and v.decision = 'revise'
       )
     order by p.created_at desc, p.id
     limit 1;
  end if;

  if (
    select count(*)
      from private.memory_consents mc
      join private.membership_epochs me on me.relationship_id = mc.relationship_id
     where mc.relationship_id = n.relationship_id
       and mc.purpose = 'space_memory'
       and mc.enabled
       and mc.membership_epoch = me.epoch
  ) = 2 then
    select coalesce(
      jsonb_agg(
        jsonb_build_object('id', q.id, 'version', q.version, 'text', left(q.body, 160))
        order by q.rank_group, q.updated_at desc, q.id
      ),
      '[]'::jsonb
    ) into shared_agreements
      from (
        select mem.id, mem.version, mem.updated_at,
               private.shared_memory_text(mem.id) as body,
               case
                 when exists (
                   select 1 from private.memory_sources ms
                   join public.lightweight_agreements la on la.id = ms.source_id
                    where ms.memory_id = mem.id
                      and ms.source_table = 'lightweight_agreements'
                      and not (la.sender_done and la.recipient_done)
                 ) then 0
                 when exists (
                   select 1 from private.memory_sources ms
                    where ms.memory_id = mem.id
                      and ms.source_table = 'lightweight_agreements'
                 ) then 1
                 when exists (
                   select 1 from private.memory_sources ms
                    where ms.memory_id = mem.id
                      and ms.source_table = 'proposals'
                 ) then 2
                 else 3
               end as rank_group
          from private.memory_units mem
         where mem.scope_type = 'shared'
           and mem.relationship_id = n.relationship_id
           and mem.confirmation_state = 'confirmed'
           and mem.lifecycle_state = 'active'
           and mem.content is not null
           and private.memory_unit_valid(mem.id)
         order by rank_group, mem.updated_at desc, mem.id
         limit 4
      ) q
     where q.body is not null;
  end if;

  return info
    || jsonb_build_object(
      'items', items,
      'processing', (select epoch from private.processing_epochs where user_id = u),
      'consents', (
        select jsonb_object_agg(purpose, version)
          from private.memory_consents
         where owner_id = u
           and relationship_id is null
           and purpose in ('source_memory', 'profile_memory')
      ),
      'shared_agreements', shared_agreements
    )
    || case
         when prev_proposal is not null then jsonb_build_object('previous_proposal', prev_proposal)
         else '{}'::jsonb
       end;
end $$;

revoke all on function public.negotiation_alignment_input(uuid, integer, uuid, boolean)
  from public, anon, service_role;
grant execute on function public.negotiation_alignment_input(uuid, integer, uuid, boolean)
  to authenticated;

-- ============================================================================
-- 3. public.start_negotiation_generation + private.generation_action:
--    include `steps` & `rationale` on `previous_proposal`, and prioritize
--    active `lightweight_agreements` in the 3 recent `shared_facts`
-- ============================================================================
create or replace function public.start_negotiation_generation(
  actor uuid,
  nid uuid,
  version integer,
  request_id uuid,
  expected_attempts integer,
  reference_context boolean
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  n public.negotiations;
  data jsonb;
  usage private.ai_usage;
  charge private.negotiation_charges;
  is_recovery boolean;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id = nid;
  if actor is null or request_id is null or not found
    or not exists (select 1 from public.relationship_members where relationship_id = n.relationship_id and user_id = actor)
    or exists (
      select 1 from public.relationship_members r
      join public.deletion_requests d on d.user_id = r.user_id
       where r.relationship_id = n.relationship_id
    )
  then
    raise exception 'FORBIDDEN';
  end if;

  select * into charge from private.negotiation_charges q where q.owner_id = actor and q.request_id = $4;
  if found then
    if charge.negotiation_id <> nid or charge.version <> version then
      raise exception 'CONFLICT';
    end if;
    return jsonb_build_object('existing', true);
  end if;

  if n.current_version is distinct from version or n.expires_at <= clock_timestamp() then
    raise exception 'CONFLICT';
  end if;
  if expected_attempts is distinct from (
    select count(*)::int from private.negotiation_charges q
     where q.negotiation_id = nid and q.version = $3
  ) then
    raise exception 'CONFLICT';
  end if;

  perform private.reconcile_negotiation(nid);
  -- Rebuild all consent and memory snapshots under a fresh fencing token.
  data := private.generation_action(
    'claim', actor, nid, version, request_id,
    jsonb_build_object('reference_context', reference_context is true)
  );
  if coalesce((data->>'existing')::boolean, false) then
    return data;
  end if;

  update private.negotiation_charges q
     set recoverable = false
   where q.negotiation_id = nid and q.version = $3 and q.recoverable;
  is_recovery := found;
  if not is_recovery then
    insert into private.ai_usage(user_id, calls, last_call)
    values (actor, 0, now() - interval '1 minute')
    on conflict do nothing;
    select * into usage from private.ai_usage u where u.user_id = actor and u.day = current_date for update;
    if usage.calls >= 30 or usage.last_call > now() - interval '5 seconds' then
      raise exception 'RATE_LIMITED';
    end if;
    update private.ai_usage u set calls = u.calls + 1, last_call = now()
     where u.user_id = actor and u.day = current_date;
  end if;

  insert into private.negotiation_charges(owner_id, request_id, negotiation_id, version, recovery)
  values (actor, request_id, nid, version, is_recovery);

  if exists (select 1 from jsonb_array_elements(data->'briefs') b where b->'reference_context' = 'false'::jsonb) then
    return data || jsonb_build_object('topic', n.topic);
  end if;

  -- Only the public proposal immediately preceding a revision in this same
  -- negotiation can guide it. No old contribution, draft, or vote identity.
  return data || jsonb_strip_nulls(jsonb_build_object(
    'topic', n.topic,
    'previous_proposal', (
      select jsonb_build_object(
        'title', p.title,
        'description', left(p.description, 400),
        'steps', coalesce(p.tasks_json, '[]'::jsonb),
        'rationale', left(coalesce(p.rationale_public, ''), 300)
      )
      from public.proposals p
      where p.relationship_id = n.relationship_id
        and p.negotiation_id = n.id
        and p.version = n.current_version - 1
        and p.status = 'invalidated'
        and exists (select 1 from public.proposal_votes v where v.proposal_id = p.id and v.decision = 'revise')
      order by p.created_at desc, p.id
      limit 1
    )
  ));
end $$;

revoke all on function public.start_negotiation_generation(uuid, uuid, integer, uuid, integer, boolean)
  from public, anon, authenticated;
grant execute on function public.start_negotiation_generation(uuid, uuid, integer, uuid, integer, boolean)
  to service_role;

create or replace function private.generation_action(
  action text,
  actor uuid,
  nid uuid,
  version integer,
  request_id uuid,
  result jsonb default null::jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  use_context boolean;
  n public.negotiations;
  s private.negotiation_memory_snapshots;
  data jsonb;
  u uuid;
  m record;
  pair record;
  idx integer;
  signal text;
  signals jsonb;
  briefs jsonb := '[]';
  refs jsonb := '[]';
  epochs jsonb := '{}';
  brief_refs jsonb := '[]';
  shared jsonb := '[]';
  pid uuid;
  x jsonb;
begin
  perform private.lock_ai_state();

  if action = 'finish' and exists (
    select 1 from private.negotiation_memory_snapshots snap
      cross join lateral jsonb_array_elements(snap.briefs) ref
    where snap.request_id = $5 and snap.owner_id = $2 and snap.negotiation_id = $3 and snap.version = $4
      and ref ? 'original_hash'
      and not exists (
        select 1 from public.contribution_versions h
        where h.negotiation_id = $3
          and h.user_id = (ref->>'user_id')::uuid
          and h.version = $4
          and h.reference_original
          and encode(sha256(convert_to(h.brief, 'UTF8')), 'hex') = ref->>'hash'
          and encode(sha256(convert_to(h.original_brief, 'UTF8')), 'hex') = ref->>'original_hash'
      )
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  select * into n from public.negotiations where id = nid for update;
  if not found
    or not exists (select 1 from public.relationship_members where relationship_id = n.relationship_id and user_id = actor)
    or exists (
      select 1 from public.relationship_members r
      join public.deletion_requests d on d.user_id = r.user_id
      where r.relationship_id = n.relationship_id
    )
  then
    raise exception 'FORBIDDEN';
  end if;

  select * into s from private.negotiation_memory_snapshots where negotiation_memory_snapshots.request_id = $5;
  if found and (s.owner_id <> actor or s.negotiation_id <> nid or s.version <> version) then
    raise exception 'CONFLICT';
  end if;

  if action = 'claim' and found and n.status = 'GENERATING' and n.generation_id = request_id
    and s.owner_id = actor and s.negotiation_id = nid and s.version = version
    and s.expires_at > clock_timestamp()
  then
    return jsonb_build_object('existing', true);
  end if;

  if action = 'finish' then
    if n.current_version <> version or n.status <> 'GENERATING' or n.generation_id <> request_id then
      raise exception 'CONFLICT';
    end if;
    if s.request_id is null or s.negotiation_id <> nid or s.owner_id <> actor or s.version <> version
      or s.expires_at <= clock_timestamp()
      or s.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id = n.relationship_id)
      or exists (
        select 1 from jsonb_each_text(s.processing_epochs) p
        where p.value::bigint <> coalesce((select epoch from private.processing_epochs where user_id = p.key::uuid), 0)
      )
      or exists (
        select 1 from jsonb_array_elements(s.briefs) b
        where not exists (
          select 1 from public.negotiation_contributions c
          where c.negotiation_id = nid and c.user_id = (b->>'user_id')::uuid
            and c.consent_version = version and c.approved_at is not null and c.revoked_at is null
            and encode(sha256(convert_to(c.approved_brief, 'UTF8')), 'hex') = b->>'hash'
            and (
              coalesce((b->>'shared_original')::boolean, false) = false
              or (c.share_with_peer and c.share_original)
            )
        )
      )
      or exists (
        select 1 from jsonb_array_elements(s.memories) r
        where not exists (
          select 1 from private.memory_units mem
          where id = (r->>'id')::uuid and mem.version = (r->>'version')::bigint
            and confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        )
      )
    then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  -- Core negotiation state transition
  if not exists (
    select 1 from public.relationship_members rm
    join public.relationships r on r.id = rm.relationship_id
    where rm.relationship_id = n.relationship_id and rm.user_id = actor and r.status = 'active'
  ) then
    raise exception 'FORBIDDEN';
  end if;
  if n.expires_at <= now() or n.current_version <> version then
    raise exception 'CONFLICT';
  end if;

  if action = 'claim' then
    if n.status = 'PROPOSAL_PENDING' then
      return jsonb_build_object('existing', true);
    end if;
    if n.status = 'GENERATING' and n.generation_started_at < now() - interval '2 minutes' then
      update public.negotiations set status = 'READY', generation_id = null where id = nid;
      n.status := 'READY';
    end if;
    if n.status <> 'READY' then
      raise exception 'CONFLICT';
    end if;
  elsif action in ('finish', 'fail') then
    if n.status <> 'GENERATING' or n.generation_id <> request_id then
      raise exception 'CONFLICT';
    end if;
  else
    raise exception 'INVALID_ACTION';
  end if;

  if (select count(*) from public.relationship_members where relationship_id = n.relationship_id) <> 2 then
    raise exception 'FORBIDDEN';
  end if;
  if (
    select count(*) from public.negotiation_contributions c
    join public.relationship_members rm
      on rm.user_id = c.user_id and rm.relationship_id = n.relationship_id
    where c.negotiation_id = nid and c.approved_at is not null and c.revoked_at is null
      and c.consent_version = version and c.approved_brief is not null
  ) <> 2 then
    raise exception 'FORBIDDEN';
  end if;

  if action = 'fail' then
    update public.negotiations set status = 'READY', generation_id = null where id = nid;
    return '{}'::jsonb;
  end if;

  if action = 'claim' then
    update public.negotiations
    set status = 'GENERATING', generation_id = request_id, generation_started_at = now()
    where id = nid;

    use_context := coalesce(result->'reference_context' = 'true'::jsonb, true) and not exists (
      select 1 from public.contribution_versions h
      join public.negotiation_contributions c using (negotiation_id, user_id)
      where h.negotiation_id = $3 and h.version = $4 and c.consent_version = $4
        and c.approved_at is not null and c.revoked_at is null
        and h.brief = c.approved_brief and not h.reference_context
    );

    for u in select user_id from public.relationship_members where relationship_id = n.relationship_id order by user_id loop
      signals := '[]';
      if use_context and exists (
        select 1 from private.memory_consents
        where owner_id = u and relationship_id is null and purpose = 'profile_memory'
          and enabled and 'profile_entries' = any(source_tables)
      ) then
        for m in
          select mem.id, mem.version, e.field, e.value
          from private.memory_units mem
          join private.memory_sources src on src.memory_id = mem.id and src.source_table = 'profile_entries'
          join private.profile_entries e on e.id = src.source_id
          where mem.owner_id = u and e.owner_id = u
            and mem.confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        loop
          signal := private.communication_signal(m.field, m.value);
          if signal is not null then
            signals := signals || jsonb_build_array(signal);
            refs := refs || jsonb_build_array(jsonb_build_object('id', m.id, 'version', m.version));
          end if;
        end loop;
      end if;

      select
        briefs || jsonb_build_array(
          jsonb_build_object('approved_brief', approved_brief)
          || case when share_with_peer then jsonb_build_object('share_with_peer', true, 'share_original', share_original) else '{}'::jsonb end
          || case when use_context then '{}'::jsonb else jsonb_build_object('reference_context', false) end
          || case when jsonb_array_length(signals) > 0 then jsonb_build_object('communication_signals', signals) else '{}'::jsonb end
        ),
        brief_refs || jsonb_build_array(
          jsonb_build_object('user_id', u, 'hash', encode(sha256(convert_to(approved_brief, 'UTF8')), 'hex'))
          || case when share_with_peer and share_original then jsonb_build_object('shared_original', true) else '{}'::jsonb end
        )
      into briefs, brief_refs
      from public.negotiation_contributions
      where negotiation_id = nid and user_id = u and consent_version = version
        and approved_at is not null and revoked_at is null;

      epochs := epochs || jsonb_build_object(
        u::text,
        coalesce((select epoch from private.processing_epochs where user_id = u), 0)
      );
    end loop;

    if use_context and (
      select count(*) from private.memory_consents c
      join private.membership_epochs e on e.relationship_id = c.relationship_id
      where c.relationship_id = n.relationship_id and purpose = 'space_memory'
        and enabled and c.membership_epoch = e.epoch
    ) = 2 then
      for m in
        select mem.id, mem.version, private.shared_memory_text(mem.id) content
        from private.memory_units mem
        where mem.scope_type = 'shared' and mem.relationship_id = n.relationship_id
          and mem.confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        order by
          case
            when exists (
              select 1 from private.memory_sources ms
              join public.lightweight_agreements la on la.id = ms.source_id
               where ms.memory_id = mem.id
                 and ms.source_table = 'lightweight_agreements'
                 and not (la.sender_done and la.recipient_done)
            ) then 0
            when exists (
              select 1 from private.memory_sources ms
               where ms.memory_id = mem.id
                 and ms.source_table = 'lightweight_agreements'
            ) then 1
            when exists (
              select 1 from private.memory_sources ms
               where ms.memory_id = mem.id
                 and ms.source_table = 'proposals'
            ) then 2
            else 3
          end,
          mem.updated_at desc, mem.id
        limit 3
      loop
        shared := shared || jsonb_build_array(jsonb_build_object('content', m.content));
        refs := refs || jsonb_build_array(jsonb_build_object('id', m.id, 'version', m.version));
      end loop;
    end if;

    data := jsonb_build_object('briefs', briefs, 'shared_facts', shared);

    -- Attach private original_briefs opted into mediator context and record hashes.
    for pair in
      select r.pos, h.original_brief, h.brief
      from jsonb_array_elements(brief_refs) with ordinality r(item, pos)
      join public.contribution_versions h
        on h.user_id = (r.item->>'user_id')::uuid
       and h.negotiation_id = $3 and h.version = $4
       and h.reference_original and h.original_brief is not null
       and encode(sha256(convert_to(h.brief, 'UTF8')), 'hex') = r.item->>'hash'
    loop
      idx := pair.pos - 1;
      if data->'briefs'->idx->>'approved_brief' is distinct from pair.brief then
        raise exception 'STALE_CONTEXT';
      end if;
      data := jsonb_set(data, array['briefs', idx::text, 'original_brief'], to_jsonb(pair.original_brief));
      brief_refs := jsonb_set(
        brief_refs,
        array[idx::text, 'original_hash'],
        to_jsonb(encode(sha256(convert_to(pair.original_brief, 'UTF8')), 'hex'))
      );
    end loop;

    insert into private.negotiation_memory_snapshots(
      request_id, negotiation_id, owner_id, version, membership_epoch,
      processing_epochs, briefs, memories, expires_at, created_at
    )
    values (
      request_id, nid, actor, version,
      (select epoch from private.membership_epochs where relationship_id = n.relationship_id),
      epochs, brief_refs, refs, clock_timestamp() + interval '2 minutes', clock_timestamp()
    )
    on conflict on constraint negotiation_memory_snapshots_pkey do update
      set negotiation_id = excluded.negotiation_id,
          owner_id = excluded.owner_id,
          version = excluded.version,
          membership_epoch = excluded.membership_epoch,
          processing_epochs = excluded.processing_epochs,
          briefs = excluded.briefs,
          memories = excluded.memories,
          expires_at = excluded.expires_at;

    return data;
  end if;

  -- action = 'finish'
  if result is null
    or (result->'tasks' is not null and (jsonb_typeof(result->'tasks') <> 'array' or jsonb_array_length(result->'tasks') > 5))
    or (result->>'privacy_risk_flag')::boolean is distinct from false
  then
    raise exception 'INVALID_INPUT';
  end if;

  insert into public.proposals(
    negotiation_id, relationship_id, version, title, description, rationale_public, tasks_json
  )
  values (
    nid, n.relationship_id, version,
    result->>'title', result->>'description', result->>'rationale_public',
    coalesce(result->'tasks', '[]'::jsonb)
  )
  returning id into pid;

  update public.negotiations
  set status = 'PROPOSAL_PENDING', generation_id = null
  where id = nid;

  update private.negotiation_memory_snapshots
  set result_id = pid
  where negotiation_memory_snapshots.request_id = $5;

  perform private.record_context('proposal', pid, actor, n.relationship_id, '[]');
  for x in select * from jsonb_array_elements(s.memories) loop
    insert into private.context_dependencies(
      artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
    )
    values ('proposal', pid, 'memory', 'memory_units', (x->>'id')::uuid, (x->>'version')::bigint);
  end loop;

  return jsonb_build_object('proposalId', pid);
end;
$$;

revoke all on function private.generation_action(text, uuid, uuid, integer, uuid, jsonb)
  from public, anon, authenticated;
grant execute on function private.generation_action(text, uuid, uuid, integer, uuid, jsonb)
  to service_role;

-- ============================================================================
-- 4. public.list_cross_source_candidates + private.insert_cross_source_memory_candidates:
--    2A privacy fix, chat revocation edge, updated_at/source_occurred_at,
--    direct evidence mounting, mixed-batch conflict linking, single-item sensitive skip
-- ============================================================================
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
        'created_at', p.created_at, 'updated_at', p.updated_at, 'revision', q.revision) order by q.origin_at, q.source_id)
        filter(where p.id is not null), '[]') memos,
      coalesce(jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content,
        'created_at', n.created_at, 'updated_at', n.updated_at, 'revision', q.revision) order by q.origin_at, q.source_id)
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
    -- 2A privacy guard: global memo batches (batch.scope_id is null) only admit
    -- solo companion-space episodic chats, never two-person space chat memories.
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
               and (
                 (batch.scope_id is null and private.is_companion_space_member(u.owner_id, m0.relationship_id))
                 or (batch.scope_id is not null and (
                   m0.relationship_id = batch.scope_id
                   or private.is_companion_space_member(u.owner_id, m0.relationship_id)
                 ))
               )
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
      select id, version, content, memory_type, confirmation_state, created_at, updated_at,
             source_occurred_at, user_authored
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
      select id, version, content, memory_type, confirmation_state, created_at, updated_at,
             source_occurred_at, user_authored
        from private.memory_units where id in (select id from compared)
      union all
      (select * from recent where id not in (select id from compared)
       order by updated_at desc, id limit (25 - (select count(*) from compared)))
    )
    select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version, 'content', m.content,
              'type', m.memory_type, 'state', m.confirmation_state,
              'created_at', m.created_at, 'updated_at', m.updated_at,
              'source_occurred_at', m.source_occurred_at,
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
  inferred_occurred_at timestamptz;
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
  chat_src_id uuid;
  chat_src_ver bigint;
  chat_src_auth jsonb;
  matched_ref jsonb;
  cand_cited_refs jsonb;
  cand_refs jsonb;
  cand_auth jsonb;
  cand_relationship uuid;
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
  skipped_sensitive boolean := false;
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
      skipped_sensitive := true;
      continue;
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
    inferred_occurred_at := null;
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
    cand_cited_refs := '[]'::jsonb;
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
          -- Live verify authorized, unexpired, unsuppressed episodic chat fragment
          -- under 2A layered scope, and resolve its underlying agent_messages row
          -- so chat deletion/editing/forgetting/opt-out invalidates the portrait.
          if not exists (
            select 1 from private.chat_memory_settings g
             where g.owner_id = p_owner and g.enabled
          ) then
            raise exception 'STALE_CONTEXT';
          end if;
          begin
            select m.content, m.relationship_id, m.created_at,
                   ms.source_id, ms.source_version, ms.source_authorization
              into evidence_content, chat_mem_rel, chat_mem_created,
                   chat_src_id, chat_src_ver, chat_src_auth
              from private.memory_units m
              join private.memory_sources ms
                on ms.memory_id = m.id and ms.source_table = 'agent_messages'
             where m.id = (ev->>'id')::uuid
               and m.owner_id = p_owner
               and m.scope_type = 'personal'
               and m.context_tag = 'chat'
               and m.memory_tier = 'episodic'
               and m.confirmation_state = 'confirmed'
               and m.lifecycle_state = 'active'
               and (m.valid_until is null or m.valid_until > clock_timestamp())
               and (
                 (relevant_relationship is null and private.is_companion_space_member(p_owner, m.relationship_id))
                 or (relevant_relationship is not null and (
                   m.relationship_id = relevant_relationship
                   or private.is_companion_space_member(p_owner, m.relationship_id)
                 ))
               )
               and private.chat_memory_allowed(m.id, p_owner, m.relationship_id) is true
               and private.memory_unit_valid(m.id) is true
             limit 1;
          exception when others then
            raise exception 'INVALID_MEMORY';
          end;
          if not found or coalesce(strpos(evidence_content, ev->>'quote'), 0) = 0 then
            raise exception 'INVALID_MEMORY';
          end if;
          if chat_mem_created is not null then
            inferred_occurred_at := greatest(coalesce(inferred_occurred_at, chat_mem_created), chat_mem_created);
          end if;
          if not exists (
            select 1 from jsonb_array_elements(cand_cited_refs) cr
             where cr->>'table' = 'agent_messages' and cr->>'id' = chat_src_id::text
          ) then
            cand_cited_refs := cand_cited_refs || jsonb_build_array(
              jsonb_build_object(
                'table', 'agent_messages',
                'id', chat_src_id,
                'revision', chat_src_ver,
                'authorization', chat_src_auth
              )
            );
          end if;
        else
          select ref into matched_ref
            from jsonb_array_elements(v_verified_refs) ref
           where ref->>'table' = ev->>'table' and ref->>'id' = ev->>'id'
           limit 1;
          if not found then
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
          select origin_at into ev_origin_at
            from private.source_revisions
           where source_table = ev->>'table'
             and source_id = (ev->>'id')::uuid;
          if ev_origin_at is not null then
            inferred_occurred_at := greatest(coalesce(inferred_occurred_at, ev_origin_at), ev_origin_at);
          end if;
          if not exists (
            select 1 from jsonb_array_elements(cand_cited_refs) cr
             where cr->>'table' = matched_ref->>'table' and cr->>'id' = matched_ref->>'id'
          ) then
            cand_cited_refs := cand_cited_refs || jsonb_build_array(matched_ref);
          end if;
        end if;
        basis := basis || jsonb_build_object('source_id', ev->>'id', 'quote', ev->>'quote');
      end loop;
    end if;

    cand_source_occurred_at := coalesce(cand_source_occurred_at, inferred_occurred_at);

    -- Direct evidence mounting: bind only directly cited sources (falling back
    -- to the verified batch refs only when no evidence array was supplied).
    if jsonb_array_length(cand_cited_refs) > 0 then
      cand_refs := cand_cited_refs;
    else
      cand_refs := v_verified_refs;
    end if;

    -- Derive candidate relationship scope strictly from its mounted sources
    -- (companion-space chat sources are 2A global for the owner).
    select case when count(distinct r) = 1 then (array_agg(r) filter (where r is not null))[1] end
      into cand_relationship
      from (
        select case
                 when ref->>'table' = 'agent_messages'
                      and private.is_companion_space_member(p_owner, (ref->'authorization'->>'relationship_id')::uuid)
                   then null::uuid
                 else (ref->'authorization'->>'relationship_id')::uuid
               end as r
          from jsonb_array_elements(cand_refs) ref
      ) a;
    cand_auth := coalesce(cand_refs->0->'authorization', v_primary_auth);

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
        select 1 from jsonb_array_elements(p_existing_memory_refs) ref
         where ref->>'id' = req_rel_id::text
           and ref->>'version' = req_rel_ver::text
      );

      if not in_existing_refs then
        if not exists (
          select 1 from private.memory_units m
           where m.id = req_rel_id
             and m.version = req_rel_ver
             and m.owner_id = p_owner
             and m.scope_type = 'personal'
             and m.lifecycle_state = 'active'
             and m.confirmation_state = 'confirmed'
             and m.context_tag is distinct from 'chat'
             and private.memory_unit_valid(m.id) is true
             and private.portrait_in_scope(m.id, p_owner, cand_relationship, 'personal_chat') is true
             and not exists (
               select 1 from private.memory_sources ms
                where ms.memory_id = m.id
                  and ms.source_table = 'profile_entries'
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
         and m.context_tag is distinct from 'chat'
         and m.relationship_id is not distinct from cand_relationship
         and not exists (
           select 1 from private.memory_sources ms
            where ms.memory_id = m.id
              and ms.source_table = 'profile_entries'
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
         and m.relationship_id is not distinct from cand_relationship
         and private.portrait_in_scope(m.id, p_owner, cand_relationship, 'personal_chat')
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
      'personal', p_owner, cand_relationship, mapped_type, body,
      cand_l0, cand_l1,
      cand_auth, basis, mapped_tag, 0.85,
      cand_event_at, cand_valid_from, clock_timestamp() + interval '180 days', cand_source_occurred_at,
      cand_tier, cand_importance,
      op, linked_id, linked_version,
      cand_conflict_kind, cand_conflict_reason,
      'candidate', 'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(cand_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version, source_authorization)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint, v_ref->'authorization')
      on conflict do nothing;

      for c in select * from jsonb_array_elements(coalesce(v_ref->'authorization'->'consents', '[]'::jsonb)) loop
        insert into private.memory_dependencies (memory_id, consent_id, dependency_version)
        values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
        on conflict do nothing;
      end loop;
    end loop;

    -- Attach only comparison dependencies that remain within `cand_relationship`
    -- so a global memo-only candidate in a mixed batch is never tainted by
    -- space-scoped comparison entries.
    insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
    select mid, ref.id, ref.version
      from jsonb_to_recordset(p_existing_memory_refs) as ref(id uuid, version bigint)
     where private.portrait_in_scope(ref.id, p_owner, cand_relationship, 'personal_chat')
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

  if inserted_count = 0 and not valid_duplicate and not skipped_sensitive and jsonb_array_length(p_candidates) > 0 then
    raise exception 'INVALID_MEMORY';
  end if;
  return inserted_count;
end $$;

revoke all on function private.insert_cross_source_memory_candidates(uuid, jsonb, jsonb, jsonb)
  from public, anon, authenticated, service_role;

-- ============================================================================
-- 5. public.manage_memory + public.correct_memory:
--    clear valid_until = null on confirm/replace/correct for all stable
--    non-transient memories (keep TTL on candidates and transient rows)
-- ============================================================================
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
      or m.context_tag = 'chat'
      or exists (
        select 1 from private.memory_sources
         where memory_id = p_id
           and source_table = 'profile_entries'
      )
    then
      raise exception 'STALE_CONTEXT';
    end if;
    select * into previous from private.memory_units where id = m.related_memory for update;
    if not found or previous.id = m.id or previous.owner_id is distinct from uid
      or previous.scope_type <> m.scope_type
      or previous.relationship_id is distinct from m.relationship_id
      or previous.version <> m.related_memory_version
      or previous.context_tag = 'chat'
      or private.memory_unit_valid(previous.id) is not true
      or exists (
        select 1 from private.memory_sources
         where memory_id = previous.id
           and source_table = 'profile_entries'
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
           valid_until = case
             when coalesce(importance_category, 'default') <> 'transient'
                  and (
                    memory_type in ('preference', 'pattern', 'goal')
                    or importance_category in ('identity', 'rule', 'preference', 'relation', 'knowledge')
                  )
               then null
             else valid_until
           end,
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

revoke all on function public.manage_memory(uuid, text)
  from public, anon, service_role;
grant execute on function public.manage_memory(uuid, text)
  to authenticated;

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
         valid_until = case
           when coalesce(importance_category, 'default') <> 'transient'
                and (
                  memory_type in ('preference', 'pattern', 'goal')
                  or importance_category in ('identity', 'rule', 'preference', 'relation', 'knowledge')
                )
             then null
           else valid_until
         end,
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

-- ============================================================================
-- 6. public.personal_memory_state: add `pending_portrait_count`
-- ============================================================================
create or replace function public.personal_memory_state(
  p_preferences boolean default false,
  p_count boolean default false
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  st private.preference_state;
  answers jsonb := '[]';
  total bigint;
  pending_total bigint := 0;
begin
  if uid is null then
    raise exception 'FORBIDDEN';
  end if;
  select * into st from private.preference_state where owner_id = uid;
  if p_preferences or st.onboarding_status = 'pending' then
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', e.id,
          'field', e.field,
          'value', e.value,
          'version', e.revision,
          'suppressed', exists (
            select 1
              from private.memory_suppressions s
             where s.owner_id = uid
               and s.source_table = 'profile_entries'
               and s.source_id = e.id
          )
        )
        order by e.field
      ),
      '[]'::jsonb
    )
      into answers
      from private.profile_entries e
     where e.owner_id = uid;
  end if;
  if p_count then
    total := private.personal_portrait_count(uid);
  end if;
  if exists (
    select 1
      from private.memory_units m
     where m.owner_id = uid
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state = 'candidate'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and not exists (
         select 1 from private.memory_sources s
          where s.memory_id = m.id and s.source_table = 'profile_entries'
       )
  ) then
    select count(*)
      into pending_total
      from private.memory_units m
     where m.owner_id = uid
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state = 'candidate'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and not exists (
         select 1 from private.memory_sources s
          where s.memory_id = m.id and s.source_table = 'profile_entries'
       )
       and private.memory_unit_valid(m.id);
  end if;
  return jsonb_build_object(
    'version', coalesce(st.version, 0),
    'onboarding_status', coalesce(st.onboarding_status, 'existing'),
    'analysis_enabled', exists (
      select 1 from private.memory_consents c
       where c.owner_id = uid
         and c.purpose = 'profile_memory'
         and c.relationship_id is null
         and c.enabled
         and 'profile_entries' = any(c.source_tables)
    ),
    'paused', exists (select 1 from public.deletion_requests d where d.user_id = uid),
    'entries', answers,
    'portrait_count', total,
    'pending_portrait_count', pending_total
  );
end $$;

revoke all on function public.personal_memory_state(boolean, boolean)
  from public, anon, service_role;
grant execute on function public.personal_memory_state(boolean, boolean)
  to authenticated;

-- ============================================================================
-- 7. Review pipeline: portrait_in_scope, capture_personal_memory,
--    review_job_context, review_job_cross_domain_enrichment, fail_review_job
-- ============================================================================
create or replace function private.portrait_in_scope(
  p_memory uuid,
  p_owner uuid,
  p_relationship uuid,
  p_scene text
) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  with recursive inputs(id) as (
    select p_memory
    union
    select d.input_memory_id
      from private.memory_comparison_dependencies d
      join inputs i on i.id = d.memory_id
  )
  select not exists (
    select 1
      from inputs i
      join private.memory_units m on m.id = i.id
      join private.memory_sources s on s.memory_id = m.id
      join private.source_revisions r using (source_table, source_id)
     where m.scope_type <> 'personal'
        or m.owner_id is distinct from p_owner
        or r.owner_id is distinct from p_owner
        or m.context_tag = 'chat'
        or s.source_table not in ('private_notes', 'personal_items', 'profile_entries', 'agent_messages')
        or (s.source_table = 'agent_messages' and not exists (
          select 1 from private.chat_memory_settings g
           where g.owner_id = p_owner and g.enabled
        ))
        or (p_scene = 'personal_chat' and (
          (m.relationship_id is not null and m.relationship_id is distinct from p_relationship)
          or (s.source_table = 'private_notes' and r.relationship_id is distinct from p_relationship)
          or (
            s.source_table = 'agent_messages'
            and r.relationship_id is distinct from p_relationship
            and not private.is_companion_space_member(p_owner, r.relationship_id)
          )
          or (
            s.source_table not in ('private_notes', 'agent_messages')
            and r.relationship_id is not null
            and r.relationship_id is distinct from p_relationship
          )
        ))
        or (
          p_scene in ('memo_review', 'emotion_review')
          and s.source_table in ('private_notes', 'personal_items')
          and not exists (
            select 1 from public.ai_permissions p
             where p.owner_id = p_owner
               and p.enabled
               and p.auto_enabled
               and p.scope = case when s.source_table = 'private_notes' then 'emotion' else 'memo' end
               and (p.processing_since is null or r.origin_at >= p.processing_since)
          )
        )
  );
$$;

revoke all on function private.portrait_in_scope(uuid, uuid, uuid, text)
  from public, anon, authenticated, service_role;

create or replace function private.capture_personal_memory(
  p_owner uuid,
  p_relationship uuid,
  p_scene text,
  p_expires timestamptz
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  profile_items jsonb := '[]';
  items jsonb := '[]';
  refs jsonb;
  sid uuid;
begin
  if p_scene = 'personal_chat' and p_relationship is not null then
    if not exists (
      select 1 from private.memory_consents c
      where c.owner_id = p_owner and c.enabled
        and ((c.relationship_id is null and c.purpose in ('source_memory', 'profile_memory'))
             or (c.relationship_id = p_relationship and c.purpose = 'space_memory'))
    ) then
      return jsonb_build_object('snapshot_id', null, 'memories', '[]'::jsonb);
    end if;
    items := public.chat_recall_ledger(p_owner, p_relationship);
  else
    if p_scene not in ('personal_chat', 'memo_review', 'emotion_review') then
      raise exception 'FORBIDDEN';
    end if;
    if exists (select 1 from public.deletion_requests where user_id = p_owner) then
      raise exception 'FORBIDDEN';
    end if;

    if exists (
      select 1 from private.memory_consents
      where owner_id = p_owner and relationship_id is null
        and purpose = 'profile_memory' and enabled
        and 'profile_entries' = any(source_tables)
    ) then
      select coalesce(
        jsonb_agg(jsonb_build_object('id', q.id, 'version', q.version, 'field', q.field, 'content', q.content) order by q.field),
        '[]'
      ) into profile_items
      from (
        select distinct m.id, m.version, m.content, e.field
        from private.memory_units m
        join private.memory_sources s on s.memory_id = m.id and s.source_table = 'profile_entries'
        join private.profile_entries e on e.id = s.source_id and e.owner_id = p_owner
        where m.owner_id = p_owner and m.relationship_id is null and m.scope_type = 'personal'
          and m.confirmation_state = 'confirmed' and private.memory_unit_valid(m.id)
          and not exists (select 1 from private.memory_sources other where other.memory_id = m.id and other.source_table <> 'profile_entries')
          and (p_scene = 'personal_chat'
               or (p_scene = 'memo_review' and e.field in ('focus', 'tone', 'avoid'))
               or (p_scene = 'emotion_review' and e.field in ('care', 'tone', 'avoid')))
        order by e.field, m.id limit 5
      ) q;
    end if;

    if p_scene = 'personal_chat' then
      items := profile_items;
    else
      select profile_items || coalesce(
        jsonb_agg(
          jsonb_build_object(
            'id', m.id,
            'version', m.version,
            'field', 'inferred',
            'content', m.content,
            'source_occurred_at', m.source_occurred_at
          )
          order by m.updated_at desc, m.id
        ),
        '[]'
      ) into items
      from (
        select m.id, m.version, m.content, m.source_occurred_at, m.updated_at
        from private.memory_units m
        cross join lateral (
          select 1
          where private.memory_unit_valid(m.id)
            and private.portrait_in_scope(m.id, p_owner, null, p_scene)
          offset 0
        ) authorized
        where m.owner_id = p_owner and m.scope_type = 'personal'
          and m.content is not null and m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active'
          and not exists (select 1 from private.memory_sources where memory_id = m.id and source_table = 'profile_entries')
          and exists (select 1 from private.memory_consents where owner_id = p_owner and purpose = 'source_memory' and enabled)
        order by m.updated_at desc, m.id limit 12
      ) m;
    end if;
  end if;

  if jsonb_array_length(items) > 0 then
    select jsonb_agg(jsonb_build_object('id', x->>'id', 'version', x->'version'))
    into refs
    from jsonb_array_elements(items) x;
    insert into private.memory_context_snapshots(owner_id, relationship_id, scene, items, expires_at)
    values (p_owner, p_relationship, p_scene, refs, p_expires)
    returning id into sid;
  end if;

  return jsonb_build_object('snapshot_id', sid, 'memories', items);
end;
$$;

revoke all on function private.capture_personal_memory(uuid, uuid, text, timestamptz)
  from public, anon, authenticated, service_role;

create or replace function public.review_job_context(jid uuid, token uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
<<review_job_context>>
declare
  j public.review_jobs;
  permissions jsonb;
  inputs jsonb;
  refs jsonb;
  mem jsonb;
  prev jsonb;
  parents uuid[];
  spaces uuid[];
  epochs jsonb;
  n int;
  chars int;
  eligible boolean;
  since_at timestamptz;
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id = jid for update;
  permissions := private.review_grants(j.owner_id);
  if j.id is null or (permissions->j.scope->>'version')::int is distinct from j.permission_version
    or exists (select 1 from public.deletion_requests where user_id = j.owner_id)
  then
    raise exception 'FORBIDDEN';
  end if;
  if j.lease_token is distinct from token or token is null or j.status <> 'running' or j.lease_until <= clock_timestamp() then
    raise exception 'CONFLICT';
  end if;
  since_at := greatest(j.period_start, (permissions->j.scope->>'since')::timestamptz);

  -- Freshness uses updated_at. An edit during a later grant cannot enrol
  -- a record authored before that grant. Both domains require current grants.
  with candidates as (
    select 'memo' scope, 'personal_items' tbl, p.id, p.revision, p.updated_at, null::uuid rid,
      jsonb_build_object(
        'kind', p.kind, 'content', p.content, 'due_at', p.due_at,
        'completed', p.completed_at is not null,
        'created_at', p.created_at, 'updated_at', p.updated_at, 'completed_at', p.completed_at
      ) body
    from public.personal_items p
    where p.owner_id = j.owner_id and permissions ? 'memo'
      and p.updated_at >= greatest(since_at, (permissions->'memo'->>'since')::timestamptz)
      and p.updated_at < j.period_end
      and p.created_at >= coalesce((permissions->'memo'->>'since')::timestamptz, '-infinity')
    union all
    select 'emotion', 'private_notes', n.id, n.revision, n.updated_at, n.relationship_id,
      jsonb_build_object(
        'mood', n.mood, 'content', n.content, 'space', n.relationship_id,
        'space_kind', case when r.is_companion then 'solo' else 'shared' end,
        'created_at', n.created_at, 'updated_at', n.updated_at
      )
    from public.private_notes n
    join public.relationships r on r.id = n.relationship_id and r.status = 'active'
    where n.owner_id = j.owner_id and permissions ? 'emotion'
      and n.updated_at >= greatest(since_at, (permissions->'emotion'->>'since')::timestamptz)
      and n.updated_at < j.period_end
      and n.created_at >= coalesce((permissions->'emotion'->>'since')::timestamptz, '-infinity')
      and exists (select 1 from public.relationship_members rm where rm.relationship_id = r.id and rm.user_id = j.owner_id)
  ), ranked as (
    select c.*,
      row_number() over (partition by c.scope order by c.updated_at desc, c.id) pos,
      length(regexp_replace(coalesce(c.body->>'content', ''), '\s+', '', 'g')) size
    from candidates c
    join private.source_revisions s on s.source_table = c.tbl and s.source_id = c.id
      and s.owner_id = j.owner_id and s.revision = c.revision and not s.deleted
  )
  select coalesce(jsonb_agg(body order by updated_at, id) filter (where scope = j.scope), '[]'),
    coalesce(jsonb_agg(jsonb_build_object('table', tbl, 'id', id, 'revision', revision) order by updated_at desc, id), '[]'),
    coalesce(array_agg(distinct rid) filter (where rid is not null), '{}'),
    count(*) filter (where scope = j.scope and size >= 2),
    coalesce(sum(size) filter (where scope = j.scope and size >= 2), 0)
  into inputs, refs, spaces, n, chars
  from ranked
  where scope = j.scope or pos <= 50;

  -- Filter longitudinal review history by the same scope, up to 6 prior reviews.
  with history as (
    select r.* from public.personal_reviews r
    join private.review_input_snapshots old on old.job_id = r.job_id and old.permissions is not null
    where r.owner_id = j.owner_id
      and r.scope = j.scope
      and r.period_end <= since_at
      and review_job_context.permissions ? r.scope
      and review_job_context.permissions @> old.permissions
      and not exists (
        select 1 from jsonb_each_text(old.memberships) x where not exists (
          select 1 from private.membership_epochs e
           where e.relationship_id = x.key::uuid and e.epoch = x.value::bigint
        )
      )
      and r.period_start >= coalesce((review_job_context.permissions->r.scope->>'since')::timestamptz, '-infinity')
      and private.context_artifact_valid('personal_review', r.id)
      and not exists (
        select 1 from unnest(r.relationship_ids) rel(id) where not exists (
          select 1 from public.relationships a
          join public.relationship_members b on b.relationship_id = a.id
           where a.id = rel.id and a.status = 'active' and b.user_id = j.owner_id
        )
      )
    order by r.period_end desc, r.created_at desc, r.id desc
    limit 6
  )
  select coalesce(array_agg(id order by period_end desc, created_at desc, id desc), '{}'),
    (jsonb_agg(jsonb_build_object('title', title, 'summary', summary, 'advice', advice, 'period_end', period_end)
         order by period_end desc, created_at desc, id desc) filter (where scope = j.scope))->0
  into parents, prev
  from history;

  spaces := array(
    select unnest(spaces)
    union
    select unnest(relationship_ids) from public.personal_reviews where id = any(parents)
  );
  select coalesce(jsonb_object_agg(relationship_id::text, epoch), '{}') into epochs
    from private.membership_epochs where relationship_id = any(spaces);
  if (select count(*) from jsonb_object_keys(epochs)) <> cardinality(spaces) then
    raise exception 'STALE_CONTEXT';
  end if;

  eligible := n >= 4 and chars >= 60;
  if eligible then
    insert into private.ai_usage(user_id, calls, last_call)
    values (j.owner_id, 0, now() - interval '1 minute')
    on conflict do nothing;
    update private.ai_usage set calls = calls + 1, last_call = now()
      where user_id = j.owner_id and day = current_date and calls < 30;
    if not found then
      raise exception 'RATE_LIMITED';
    end if;
  end if;

  mem := private.capture_personal_memory(j.owner_id, null, j.scope || '_review', j.lease_until);

  -- Trim permissions to primary scope only when neither companion records,
  -- previous reviews, nor captured cross-source portraits rely on the companion domain.
  if not exists (
       select 1 from jsonb_array_elements(refs) x
        where x->>'table' <> case when j.scope = 'memo' then 'personal_items' else 'private_notes' end
     )
     and not exists (
       select 1 from private.review_input_snapshots old
       join public.personal_reviews r on r.job_id = old.job_id
        where r.id = any(parents) and (old.permissions - j.scope) <> '{}'::jsonb
     )
     and not exists (
       with recursive mem_graph(id) as (
         select (cm->>'id')::uuid
           from jsonb_array_elements(coalesce(mem->'memories', '[]'::jsonb)) cm
         union
         select d.input_memory_id
           from private.memory_comparison_dependencies d
           join mem_graph g on g.id = d.memory_id
       )
       select 1
         from mem_graph g
         join private.memory_sources ms on ms.memory_id = g.id
        where ms.source_table = case when j.scope = 'memo' then 'private_notes' else 'personal_items' end
     )
  then
    permissions := jsonb_build_object(j.scope, permissions->j.scope);
  end if;

  insert into private.review_input_snapshots(
    job_id, token, sources, memberships, processing_epoch,
    memory_snapshot, permissions, previous_ids
  )
  values (
    jid, token, refs, epochs,
    coalesce((select epoch from private.processing_epochs where user_id = j.owner_id), 0),
    (mem->>'snapshot_id')::uuid, permissions, parents
  )
  on conflict (job_id) do update set
    token = excluded.token,
    sources = excluded.sources,
    memberships = excluded.memberships,
    processing_epoch = excluded.processing_epoch,
    memory_snapshot = excluded.memory_snapshot,
    permissions = excluded.permissions,
    previous_ids = excluded.previous_ids;

  return jsonb_build_object(
    'scope', j.scope,
    'period_start', since_at,
    'period_end', j.period_end,
    'records', inputs,
    'confirmed_memories', mem->'memories',
    'relationship_ids', spaces,
    'previous_review', prev,
    'gate', jsonb_build_object(
      'min_records', 4, 'min_chars', 60,
      'valid_records', n, 'valid_chars', chars, 'eligible', eligible
    )
  );
end $$;

revoke all on function public.review_job_context(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.review_job_context(uuid, uuid)
  to service_role;

create or replace function public.review_job_cross_domain_enrichment(p_job uuid, p_token uuid)
returns jsonb
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  j public.review_jobs;
  s private.review_input_snapshots;
  companion text;
  records jsonb;
  previous jsonb;
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id = p_job;
  select * into s from private.review_input_snapshots where job_id = p_job and token = p_token;
  if not found or private.review_snapshot_valid(j, s) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  companion := case when j.scope = 'memo' then 'emotion' else 'memo' end;

  -- Project up to 50 companion items with full left(content, 520) so Python can
  -- perform full-period sampling and L2->L1->L0 degradation without losing
  -- mid-note details. Never expose relationship_id UUIDs.
  select coalesce(jsonb_agg(item order by ord), '[]'::jsonb)
    into records
    from (
      select q.ord,
        case
          when companion = 'memo' then jsonb_build_object(
            'kind', p.kind,
            'content', left(p.content, 520),
            'completed', p.completed_at is not null,
            'completed_at', p.completed_at,
            'due_at', p.due_at,
            'created_at', p.created_at,
            'updated_at', p.updated_at
          )
          else jsonb_build_object(
            'mood', n.mood,
            'content', left(n.content, 520),
            'space', array_position(array(select jsonb_object_keys(s.memberships)), n.relationship_id::text)::text,
            'space_kind', case when rel.is_companion then 'solo' else 'shared' end,
            'created_at', n.created_at,
            'updated_at', n.updated_at
          )
        end as item
      from jsonb_array_elements(s.sources) with ordinality q(x, ord)
      left join public.private_notes n
        on x->>'table' = 'private_notes' and n.id = (x->>'id')::uuid and n.owner_id = j.owner_id
      left join public.relationships rel
        on rel.id = n.relationship_id
      left join public.personal_items p
        on x->>'table' = 'personal_items' and p.id = (x->>'id')::uuid and p.owner_id = j.owner_id
      where (companion = 'memo' and p.id is not null)
         or (companion = 'emotion' and n.id is not null)
      order by q.ord
      limit 50
    ) capped;

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'title', r.title,
        'summary', left(r.summary, 600),
        'advice', r.advice,
        'scope', r.scope,
        'period_start', r.period_start,
        'period_end', r.period_end
      ) order by q.ord
    ),
    '[]'::jsonb
  ) into previous
    from unnest(s.previous_ids) with ordinality q(id, ord)
    join public.personal_reviews r on r.id = q.id;

  return jsonb_build_object(
    'companion_scope', companion,
    'companion_allowed', s.permissions ? companion,
    'companion_records', records,
    'previous_reviews', previous
  );
end $$;

revoke all on function public.review_job_cross_domain_enrichment(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.review_job_cross_domain_enrichment(uuid, uuid)
  to service_role;

create or replace function public.fail_review_job(jid uuid, token uuid, code text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.review_jobs
     set status = case when attempts >= 3 then 'failed' else 'pending' end,
         retry_at = now() + interval '15 minutes',
         lease_token = null,
         lease_until = null,
         error_code = case
           when code in (
             'MODEL_UNAVAILABLE', 'RATE_LIMITED', 'FORBIDDEN', 'CONFLICT',
             'RECAP_OUTPUT_BLOCKED', 'RECAP_SCHEMA_INVALID', 'STALE_CONTEXT'
           ) then code
           else 'MODEL_UNAVAILABLE'
         end
   where id = jid and lease_token = token and status = 'running';
end $$;

revoke all on function public.fail_review_job(uuid, uuid, text)
  from public, anon, authenticated;
grant execute on function public.fail_review_job(uuid, uuid, text)
  to service_role;

-- ============================================================================
-- 8. Advice pipeline: exclude solo companion space from advice_subject_allowed
--    & note_revision_after, and include `relationship_type` in advice_job_context
-- ============================================================================
create or replace function private.advice_subject_allowed(p_owner uuid, p_relationship uuid)
returns boolean
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce((select enabled from public.relationship_advice_settings where owner_id = p_owner and relationship_id = p_relationship), true)
    and exists (
      select 1 from public.relationships
       where id = p_relationship
         and status = 'active'
         and coalesce(is_companion, false) is false
    )
    and (select count(*) from public.relationship_members where relationship_id = p_relationship) = 2
    and exists (select 1 from public.relationship_members where user_id = p_owner and relationship_id = p_relationship)
    and not exists (
      select 1 from public.relationship_members m
      join public.deletion_requests d on d.user_id = m.user_id
       where m.relationship_id = p_relationship
    );
$$;

revoke all on function private.advice_subject_allowed(uuid, uuid)
  from public, anon, authenticated, service_role;

create or replace function private.note_revision_after()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  n public.private_notes;
  rev bigint;
begin
  if tg_op = 'DELETE' then
    n := old;
    rev := old.revision + 1;
  else
    n := new;
    rev := new.revision;
  end if;
  insert into private.source_revisions(
    source_table, source_id, owner_id, relationship_id, revision, deleted, origin_at
  ) values (
    'private_notes', n.id, n.owner_id, n.relationship_id, rev, tg_op = 'DELETE', n.created_at
  ) on conflict (source_table, source_id) do update
    set revision = excluded.revision, deleted = excluded.deleted, changed_at = clock_timestamp();

  if tg_op = 'DELETE' and not exists (
    select 1 from public.relationships where id = n.relationship_id
  ) then
    return null;
  end if;

  if exists (
    select 1 from public.relationships r
     where r.id = n.relationship_id and coalesce(r.is_companion, false) is true
  ) then
    return null;
  end if;

  if tg_op <> 'INSERT' or n.created_at = transaction_timestamp()
     or n.created_at > clock_timestamp() - interval '24 hours' then
    insert into private.advice_source_events(relationship_id, owner_id, source_id, revision, event_type)
    values (n.relationship_id, n.owner_id, n.id, rev,
            case when tg_op = 'DELETE' then 'delete' else 'upsert' end)
    on conflict do nothing;
  end if;
  return null;
end $$;

revoke all on function private.note_revision_after()
  from public, anon, authenticated, service_role;

create or replace function public.advice_job_context(p_job uuid, p_token uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  j private.advice_jobs;
  sid uuid;
  emotions jsonb;
  brief boolean;
  allowed text[];
  rel_type text;
begin
  perform private.lock_ai_state();
  if private.advice_input_valid(p_job, p_token) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into j from private.advice_jobs where id = p_job;

  -- Preserve the per-job dispatch fence expected by enrichment and publish,
  -- with an empty personal-memory snapshot and no questionnaire dependency.
  if j.memory_snapshot is null then
    insert into private.memory_context_snapshots(owner_id, relationship_id, scene, items, expires_at)
    values (j.owner_id, j.relationship_id, 'cross_user_advice', '[]'::jsonb, least(j.lease_until, j.window_end))
    returning id into sid;
    update private.advice_jobs set memory_snapshot = sid where id = p_job;
  end if;

  select jsonb_agg(jsonb_build_object('content', n.content, 'mood', n.mood) order by n.created_at, e.id) into emotions
    from private.advice_source_events e
    join public.private_notes n on n.id = e.source_id and n.revision = e.revision
   where e.id = any(j.event_ids) and e.processed_at is null
     and n.owner_id = j.owner_id and n.relationship_id = j.relationship_id;
  if coalesce(jsonb_array_length(emotions), 0) not between 3 and 10
     or jsonb_array_length(emotions) <> cardinality(j.event_ids) then
    raise exception 'STALE_CONTEXT';
  end if;
  if length(emotions::text) > 30000 then
    raise exception 'CONTEXT_TOO_LARGE';
  end if;

  select exists (
    select 1
      from public.advice_feedback f
      join public.relationship_advice a on a.id = f.advice_id
     where f.user_id = j.target_id
       and a.relationship_id = j.relationship_id
       and a.target_user_id = j.target_id
       and f.feedback = 'not_helpful'
       and f.reason = 'offensive'
       and f.updated_at > now() - interval '30 days'
  ) into brief;

  select array(
    select a.action from private.advice_runtime cfg
    cross join unnest(array['offer_company', 'give_space', 'light_activity', 'gentle_check_in'])
      with ordinality as a(action, pos)
    where not exists (
      select 1 from private.advice_deliveries d
       where d.owner_id = j.owner_id and d.target_id = j.target_id
         and d.relationship_id = j.relationship_id and d.action = a.action
         and d.delivered_at > statement_timestamp() - make_interval(days => cfg.repeat_days)
    )
    order by a.pos
  ) into allowed;

  select r.type into rel_type from public.relationships r where r.id = j.relationship_id;

  return jsonb_build_object(
    'emotions', emotions,
    'allowed_actions', allowed,
    'recipient_tone', case when brief then 'brief' else 'gentle' end,
    'relationship_type', rel_type
  );
end $$;

revoke all on function public.advice_job_context(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.advice_job_context(uuid, uuid)
  to service_role;

-- ============================================================================
-- 9. private.mango_care_batch: 7-day unresponded invitation expiry,
--    personal_preferences + confirmed_memories payload, expanded distress
--    regex, third-party quiet-veto exclusion, fresh distress bypasses 24h eval
--    cooldown while strictly preserving 72h card cooldown
-- ============================================================================
create or replace function private.mango_care_batch(
  p_owner uuid,
  p_cooldown_hours integer,
  p_eval_cooldown_hours integer,
  p_limit integer
) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
with opts as (
  select private.mango_companion_id() as mango,
    now() - interval '72 hours' as window_since,
    now() - make_interval(hours => least(greatest(coalesce(p_cooldown_hours, 72), 1), 720)) as card_since,
    now() - make_interval(hours => least(greatest(coalesce(p_eval_cooldown_hours, 24), 1), 720)) as eval_since
), eligible as materialized (
  select m.user_id, r.id as relationship_id, o.window_since,
    greatest(coalesce(ws.last_mango_source_at, '-infinity'::timestamptz), o.window_since) as signal_after,
    ws.last_mango_evaluated_at,
    (ws.last_mango_evaluated_at is null or ws.last_mango_evaluated_at <= o.eval_since) as eval_cooled
  from opts o
  cross join public.relationships r
  join public.relationship_members m on m.relationship_id = r.id
  left join private.user_worker_state ws on ws.user_id = m.user_id
  where r.is_companion and r.status = 'active' and m.user_id <> o.mango
    and (p_owner is null or m.user_id = p_owner)
    and not exists (select 1 from public.deletion_requests d where d.user_id = m.user_id)
    and exists (
      select 1 from private.memory_consents mc
       where mc.owner_id = m.user_id
         and mc.purpose = 'source_memory'
         and mc.relationship_id is null
         and mc.enabled
    )
    and not exists (
      select 1 from public.relationship_wish_cards c
       where c.relationship_id = r.id
         and c.sender_id = o.mango
         and (
           c.created_at >= o.card_since
           or (
             c.kind = 'invitation'
             and c.status in ('sent', 'pending')
             and c.created_at >= now() - interval '7 days'
           )
         )
    )
), window_notes as materialized (
  select e.user_id, n.id, n.created_at, n.mood, n.content, sr.revision,
    case when sr.revision > 1 then greatest(n.created_at, n.updated_at) else n.created_at end as intent_at
  from eligible e
  join public.private_notes n on n.owner_id = e.user_id and n.created_at > e.window_since
  join private.source_revisions sr on sr.source_table = 'private_notes' and sr.source_id = n.id and not sr.deleted
  where private.memory_source_authorization('private_notes', n.id) is not null
), intents as (
  select user_id, intent_at, case
    when content !~ '[?？]' and compact ~ '^(我|现在|请|帮我|你|已经|从现在开始|想|希望|可以|麻烦){0,5}((解除|取消|关闭|退出)(免打扰|勿扰)(模式)?|(重新|继续|恢复|开启|打开|允许)(主动)?(关怀|关心我|关怀卡|给我发消息|给我发卡片)|(欢迎|可以)(再|继续|主动|来){0,4}(关心我|打扰我|给我发消息|给我发卡片|发消息给我))[了吧啦啊呀]*$' then 'resume'
    when compact ~ '(免打扰|勿扰|不(想|希望|愿意)(再)?被打扰|想(自己|一个人)静静|(不用|不必|不要|别|不想|不希望|不需要|不愿意|请勿|禁止|不允许|不可以|暂停|停止|关闭|取消|关掉|停掉)(你|再|来|主动|继续|给我|向我|对我|收到|接受|被|恢复|开启|重新|任何|推送|总是|一直|每天|进行|发送|发){0,6}(关心我|关怀|找我|打扰|消息|卡片|关怀卡|私信|提醒|推送|联系我|发卡))'
      and (
        compact ~* '(关怀|关怀卡|关心我|发卡|卡片|mango|猫狗)'
        or compact !~* '((老板|领导|主管|同事|客户|甲方|中介|推销|广告|营销|商家|物业|快递|外卖|前任|他|她|手机|微信|qq|钉钉|飞书|工作群|群里?|工作|公司|邮箱|邮件|短信|电话|闹钟|app|系统).{0,8}(消息|提醒|推送|私信|打扰|联系|免打扰|勿扰)|(看|回|回复|点开|理|接)(手机|微信|钉钉|飞书|工作群|群里?|工作|任何)?(消息|私信|提醒|电话))'
      )
      then 'quiet'
    end as intent
  from window_notes
  cross join lateral (select regexp_replace(content, '[[:space:]，。！？、：；…,.!?:;　—-]+', '', 'g') compact) x
), boundaries as (
  select user_id,
    max(intent_at) filter (where intent = 'quiet') as pause_at,
    max(intent_at) filter (where intent = 'resume') as resume_at
  from intents group by user_id
), active as materialized (
  select e.user_id, e.relationship_id,
    greatest(e.signal_after, b.resume_at) as signal_after,
    e.last_mango_evaluated_at,
    e.eval_cooled
  from eligible e
  left join boundaries b on b.user_id = e.user_id
  where b.pause_at is null or b.resume_at > b.pause_at
), notes as materialized (
  select n.* from active e join window_notes n on n.user_id = e.user_id and n.created_at > e.signal_after
), note_stats as (
  select n.user_id,
    max(n.created_at) as latest,
    bool_or(
      n.mood in ('疲倦', '哭泣', '纠结', '生气', '愤怒', 'CPU烧了', '做错事')
      or coalesce(n.content, '') ~* '(好累|太累|心累|有点累|很累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁|孤单|孤独|丧|emo|沮丧|失落|迷茫|无力|不开心|郁闷|难受|憋屈|心烦|头大|想哭)'
    ) as distress,
    bool_or(
      e.last_mango_evaluated_at is not null
      and n.created_at > e.last_mango_evaluated_at
      and (
        n.mood in ('疲倦', '哭泣', '纠结', '生气', '愤怒', 'CPU烧了', '做错事')
        or coalesce(n.content, '') ~* '(好累|太累|心累|有点累|很累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁|孤单|孤独|丧|emo|沮丧|失落|迷茫|无力|不开心|郁闷|难受|憋屈|心烦|头大|想哭)'
      )
    ) as fresh_distress
  from notes n
  join active e on e.user_id = n.user_id
  group by n.user_id
), todos as materialized (
  select e.user_id, p.id, p.created_at, p.content, sr.revision
  from active e
  join public.personal_items p on p.owner_id = e.user_id and p.kind = 'todo'
    and p.completed_at is null and p.created_at > e.signal_after
  join private.source_revisions sr on sr.source_table = 'personal_items' and sr.source_id = p.id and not sr.deleted
  where private.memory_source_authorization('personal_items', p.id) is not null
), qualified as (
  select e.user_id, e.relationship_id, greatest(n.latest, t.latest) as source_watermark
  from active e
  left join note_stats n on n.user_id = e.user_id
  left join (select user_id, max(created_at) as latest, count(*) as total from todos group by user_id) t on t.user_id = e.user_id
  where (e.eval_cooled and (coalesce(n.distress, false) or coalesce(t.total, 0) >= 3))
     or (not e.eval_cooled and coalesce(n.fresh_distress, false))
  order by source_watermark desc, e.user_id
  limit least(greatest(coalesce(p_limit, 5), 1), 30)
)
select coalesce(jsonb_agg(
  jsonb_build_object(
    'user_id', q.user_id,
    'relationship_id', q.relationship_id,
    'source_watermark', q.source_watermark,
    'source_refs', coalesce(n.refs, '[]'::jsonb) || coalesce(t.refs, '[]'::jsonb)
  )
  || case when p_owner is null then '{}'::jsonb else jsonb_build_object(
    'recent_emotions', coalesce(n.body, '[]'::jsonb),
    'open_todos', coalesce(t.body, '[]'::jsonb),
    'recent_cards', coalesce((
      select jsonb_agg(jsonb_build_object('kind', c.kind, 'status', c.status, 'content', c.public_content)
                       order by c.created_at desc, c.id)
      from (
        select w.id, w.kind, w.status, w.public_content, w.created_at
          from public.relationship_wish_cards w
         where w.relationship_id = q.relationship_id
           and w.recipient_id = q.user_id
           and w.sender_id = private.mango_companion_id()
           and w.status <> 'withdrawn'
         order by w.created_at desc, w.id
         limit 3
      ) c
    ), '[]'::jsonb),
    'personal_preferences', coalesce((
      select jsonb_agg(
        jsonb_build_object('field', pe.field, 'value', left(pe.value, 160))
        order by pe.field
      )
      from private.profile_entries pe
      where pe.owner_id = q.user_id
        and exists (
          select 1 from private.memory_consents mc
           where mc.owner_id = q.user_id
             and mc.relationship_id is null
             and mc.purpose = 'profile_memory'
             and mc.enabled
             and 'profile_entries' = any(mc.source_tables)
        )
        and not exists (
          select 1 from private.memory_suppressions sup
           where sup.owner_id = q.user_id
             and sup.source_table = 'profile_entries'
             and sup.source_id = pe.id
        )
    ), '[]'::jsonb),
    'confirmed_memories', coalesce((
      select jsonb_agg(
        jsonb_build_object('content', left(cm.content, 180), 'field', cm.field)
        order by cm.updated_at desc, cm.id
      )
      from (
        select m.id, m.content, m.updated_at,
               case when m.context_tag = 'chat' then 'chat' else 'inferred' end as field
          from private.memory_units m
         where m.owner_id = q.user_id
           and m.scope_type = 'personal'
           and m.confirmation_state = 'confirmed'
           and m.lifecycle_state = 'active'
           and m.content is not null
           and (m.valid_until is null or m.valid_until > clock_timestamp())
           and (m.relationship_id is null or m.relationship_id = q.relationship_id)
           and not exists (
             select 1 from private.memory_sources ps
              where ps.memory_id = m.id and ps.source_table = 'profile_entries'
           )
           and (
             (
               m.context_tag = 'chat'
               and exists (select 1 from private.chat_memory_settings g where g.owner_id = q.user_id and g.enabled)
               and private.chat_memory_allowed(m.id, q.user_id, q.relationship_id)
             )
             or (
               m.context_tag is distinct from 'chat'
               and private.memory_unit_valid(m.id)
               and private.portrait_in_scope(m.id, q.user_id, q.relationship_id, 'personal_chat')
             )
           )
         order by m.updated_at desc, m.id
         limit 5
      ) cm
    ), '[]'::jsonb)
  ) end
  order by q.source_watermark desc, q.user_id), '[]'::jsonb)
from qualified q
cross join lateral (
  select jsonb_agg(jsonb_build_object('table', 'private_notes', 'id', id, 'revision', revision,
    'authorization', private.memory_source_authorization('private_notes', id)) order by created_at desc, id) refs,
    jsonb_agg(jsonb_build_object('id', id, 'mood', mood, 'content', left(content, 200), 'created_at', created_at,
      'revision', revision) order by created_at desc, id) filter (where p_owner is not null) body
  from (select * from notes where user_id = q.user_id order by created_at desc, id limit 8) x
) n
cross join lateral (
  select jsonb_agg(jsonb_build_object('table', 'personal_items', 'id', id, 'revision', revision,
    'authorization', private.memory_source_authorization('personal_items', id)) order by created_at desc, id) refs,
    jsonb_agg(jsonb_build_object('id', id, 'content', left(content, 120), 'created_at', created_at,
      'revision', revision) order by created_at desc, id) filter (where p_owner is not null) body
  from (select * from todos where user_id = q.user_id order by created_at desc, id limit 8) x
) t;
$$;

revoke all on function private.mango_care_batch(uuid, integer, integer, integer)
  from public, anon, authenticated, service_role;

-- ============================================================================
-- 10. private.space_badges + public.get_space_summary:
--     for solo companion spaces (is_companion = true), surface recent (72h)
--     unresponded Mango care `message` cards in `received` without altering
--     two-person space badge counts
-- ============================================================================
create or replace function private.space_badges(p_ids uuid[], p_list boolean)
returns table(id uuid, viewer uuid, companion boolean, badge jsonb)
language plpgsql
stable
security invoker
set search_path = ''
as $$
begin
  return query
  with allowed as materialized (
    select r.id, m.user_id viewer, r.is_companion
    from public.relationship_members m
    join public.relationships r on r.id = m.relationship_id
    where m.user_id = (select auth.uid()) and r.status = 'active' and r.id = any(p_ids)
  ), people as (
    select s.id, count(*) members,
      max(coalesce(p.avatar, 0)) filter (where m.user_id <> s.viewer) as avatar
    from allowed s join public.relationship_members m on m.relationship_id = s.id
    left join public.profiles p on p.id = m.user_id and m.user_id <> s.viewer
    group by s.id
  ), received as (
    select s.id, count(*) n
    from allowed s
    join public.relationship_wish_cards c
      on c.relationship_id = s.id
     and c.recipient_id = s.viewer
     and c.status = 'sent'
     and (
       c.kind = 'invitation'
       or (
         s.is_companion is true
         and c.kind = 'message'
         and c.created_at >= now() - interval '72 hours'
         and not exists (
           select 1 from public.wish_card_replies w
            where w.card_id = c.id and w.author_id = s.viewer
         )
       )
     )
    group by s.id
  ), pending as (
    -- This view already filters contributions and votes by auth.uid().
    select s.id, count(*) n
    from allowed s join public.negotiation_attention t on t.relationship_id = s.id
    group by s.id
  ), ongoing as (
    select s.id, count(*) n
    from allowed s join public.lightweight_agreements a on a.relationship_id = s.id
    where p_list and not (a.sender_done and a.recipient_done)
    group by s.id
  )
  select s.id, s.viewer, s.is_companion,
    jsonb_build_object(
      'members', p.members,
      'peerAvatar', p.avatar,
      'alerts', coalesce(t.n, 0),
      'received', coalesce(c.n, 0)
    )
    || case when p_list then jsonb_build_object('open', coalesce(a.n, 0)) else '{}'::jsonb end
  from allowed s
  join people p using (id)
  left join received c using (id)
  left join pending t using (id)
  left join ongoing a using (id);
end $$;

revoke all on function private.space_badges(uuid[], boolean)
  from public, anon, authenticated, service_role;

create or replace function public.get_space_summary(p_relationship uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_is_companion boolean := false;
  v_members integer := 0;
  v_open integer := 0;
  v_received integer := 0;
  v_emotion_count integer := 0;
  v_upcoming jsonb := '[]'::jsonb;
begin
  if v_uid is null or not private.is_member(p_relationship) then
    raise exception 'FORBIDDEN';
  end if;

  select coalesce(r.is_companion, false)
    into v_is_companion
    from public.relationships r
   where r.id = p_relationship;

  select count(*)::int
    into v_members
    from public.relationship_members
   where relationship_id = p_relationship;

  select count(*)::int
    into v_open
    from public.lightweight_agreements
   where relationship_id = p_relationship
     and (not sender_done or not recipient_done);

  select coalesce(
    jsonb_agg(jsonb_build_object('id', t.id, 'title', t.title)),
    '[]'::jsonb
  )
    into v_upcoming
    from (
      select id, title
        from public.lightweight_agreements
       where relationship_id = p_relationship
         and (not sender_done or not recipient_done)
       order by created_at desc
       limit 3
    ) t;

  select count(*)::int
    into v_received
    from public.relationship_wish_cards c
   where c.relationship_id = p_relationship
     and c.recipient_id = v_uid
     and c.status = 'sent'
     and (
       c.kind = 'invitation'
       or (
         v_is_companion is true
         and c.kind = 'message'
         and c.created_at >= now() - interval '72 hours'
         and not exists (
           select 1 from public.wish_card_replies w
            where w.card_id = c.id and w.author_id = v_uid
         )
       )
     );

  select count(*)::int
    into v_emotion_count
    from public.private_notes
   where relationship_id = p_relationship
     and owner_id = v_uid;

  return jsonb_build_object(
    'members', v_members,
    'open', v_open,
    'received', v_received,
    'upcoming', v_upcoming,
    'emotionCount', v_emotion_count
  );
end;
$$;

revoke all on function public.get_space_summary(uuid)
  from public, anon, service_role;
grant execute on function public.get_space_summary(uuid)
  to authenticated;

notify pgrst, 'reload schema';
commit;
