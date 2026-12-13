-- 083 (Stage 3): Flatten multi-layer hot RPC wrappers (eliminating 3x JSONB unroll/re-join)
-- and introduce single-RTT `public.get_space_summary` (replacing 4 PostgREST calls & retired `shared_tasks` scan).

-- 1. Flatten memory_unit_valid_before_comparisons (single memory_units lookup instead of 2)
--    and short-circuit recursive CTE in memory_unit_valid when no comparison dependency exists.
create or replace function private.memory_unit_valid_before_comparisons(p_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
      from private.memory_units m
     where m.id = p_id
       and m.lifecycle_state = 'active'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and exists (
         select 1 from private.memory_sources s0 where s0.memory_id = m.id
       )
       and not exists (
         select 1
           from private.memory_sources s
          where s.memory_id = m.id
            and (
              not exists (
                select 1
                  from private.source_revisions v
                 where v.source_table = s.source_table
                   and v.source_id = s.source_id
                   and v.revision = s.source_version
                   and not v.deleted
              )
              or private.memory_source_authorization(s.source_table, s.source_id)
                   is distinct from m.authorization_snapshot
            )
       )
  );
$$;

create or replace function private.memory_unit_valid(p_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select private.memory_unit_valid_before_comparisons(p_id)
    and (
      not exists (
        select 1
          from private.memory_comparison_dependencies d0
         where d0.memory_id = p_id
      )
      or not exists (
        with recursive inputs(id, version) as (
          select input_memory_id, input_version
            from private.memory_comparison_dependencies
           where memory_id = p_id
          union
          select e.input_memory_id, e.input_version
            from private.memory_comparison_dependencies e
            join inputs i on e.memory_id = i.id
        )
        select 1
          from inputs i
         where i.id = p_id
            or not exists (
              select 1
                from private.memory_units m
               where m.id = i.id
                 and m.version = i.version
                 and private.memory_unit_valid_before_comparisons(m.id)
            )
      )
    );
$$;

-- 2. Flatten public.get_personal_memory(): replaces 3-layer onion
--    (get_personal_memory -> get_personal_memory_before_learning -> get_personal_memory_p2)
--    with a single direct query hitting idx_memory_units_owner_active.
create or replace function public.get_personal_memory()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  st private.preference_state;
  answers jsonb;
  memories jsonb;
  analysis_on boolean;
  is_paused boolean;
begin
  if uid is null then
    raise exception 'FORBIDDEN';
  end if;

  select * into st
    from private.preference_state
   where owner_id = uid;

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

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'content', m.content,
        'type', m.memory_type,
        'version', m.version,
        'relationship_id', m.relationship_id,
        'confirmation_state', m.confirmation_state,
        'lifecycle_state', m.lifecycle_state,
        'updated_at', m.updated_at,
        'source_kind', case when src.has_profile then 'user_confirmed' else 'inferred' end,
        'source_refs', coalesce(src.refs, '[]'::jsonb),
        'factual_basis', m.factual_basis,
        'context_tag', m.context_tag,
        'confidence', m.confidence,
        'valid_until', m.valid_until,
        'operation', m.operation,
        'related_memory', m.related_memory,
        'related_memory_version', m.related_memory_version
      )
      order by m.updated_at desc
    ),
    '[]'::jsonb
  )
    into memories
    from private.memory_units m
    left join lateral (
      select
        coalesce(bool_or(s.source_table = 'profile_entries'), false) as has_profile,
        coalesce(
          jsonb_agg(
            jsonb_build_object(
              'table', s.source_table,
              'id', s.source_id,
              'version', s.source_version
            )
          ),
          '[]'::jsonb
        ) as refs
        from private.memory_sources s
       where s.memory_id = m.id
    ) src on true
   where m.owner_id = uid
     and m.lifecycle_state = 'active'
     and m.content is not null
     and private.memory_unit_valid(m.id);

  select coalesce(
    (
      select c.enabled and 'profile_entries' = any(c.source_tables)
        from private.memory_consents c
       where c.owner_id = uid
         and c.purpose = 'profile_memory'
         and c.relationship_id is null
       limit 1
    ),
    false
  ) into analysis_on;

  select exists (
    select 1 from public.deletion_requests d where d.user_id = uid
  ) into is_paused;

  return jsonb_build_object(
    'version', coalesce(st.version, 0),
    'onboarding_status', coalesce(st.onboarding_status, 'existing'),
    'analysis_enabled', analysis_on,
    'paused', is_paused,
    'entries', answers,
    'memories', memories
  );
end;
$$;

-- 3. Flatten public.list_memory_consents(): single query with LEFT JOIN, zero JSONB unroll.
create or replace function public.list_memory_consents()
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', c.id,
        'purpose', c.purpose,
        'relationship_id', c.relationship_id,
        'enabled', c.enabled,
        'version', c.version,
        'source_tables', c.source_tables,
        'since_at', c.since_at,
        'effective_enabled',
          c.enabled and (
            c.purpose in ('profile_memory', 'source_memory')
            or c.membership_epoch = e.epoch
          )
      )
    ),
    '[]'::jsonb
  )
    from private.memory_consents c
    left join private.membership_epochs e
      on e.relationship_id = c.relationship_id
   where c.owner_id = (select auth.uid())
     and c.purpose <> 'cross_user_advice';
$$;

-- 4. Optimize public.shared_memory_state & public.shared_memory_overview to hit partial index.
create or replace function public.shared_memory_state(p_relationship uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  enabled boolean;
  peer_enabled boolean;
  members integer;
  items jsonb := '[]'::jsonb;
begin
  if uid is null or not private.is_member(p_relationship) then
    raise exception 'FORBIDDEN';
  end if;

  select count(*) into members
    from public.relationship_members
   where relationship_id = p_relationship;

  select
    coalesce(bool_or(c.enabled and c.membership_epoch = e.epoch) filter (where c.owner_id = uid), false),
    coalesce(bool_or(c.enabled and c.membership_epoch = e.epoch) filter (where c.owner_id <> uid), false)
    into enabled, peer_enabled
    from private.memory_consents c
    join private.membership_epochs e on e.relationship_id = c.relationship_id
    join public.relationship_members r
      on r.relationship_id = c.relationship_id
     and r.user_id = c.owner_id
   where c.relationship_id = p_relationship
     and c.purpose = 'space_memory';

  if members = 2
     and enabled
     and peer_enabled
     and not exists (
       select 1
         from public.relationship_members r
         join public.deletion_requests d on d.user_id = r.user_id
        where r.relationship_id = p_relationship
     )
  then
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', m.id,
          'content', m.content,
          'type', m.memory_type,
          'version', m.version,
          'confirmation_state', m.confirmation_state,
          'updated_at', m.updated_at,
          'factual_basis', m.factual_basis,
          'confirmed_by_me',
            m.confirmation_state = 'confirmed'
            or exists (
              select 1
                from private.memory_confirmations mc
               where mc.memory_id = m.id
                 and mc.user_id = uid
                 and mc.version = m.version
            ),
          'source_refs', coalesce(src.refs, '[]'::jsonb)
        )
        order by m.updated_at desc, m.id
      ),
      '[]'::jsonb
    )
      into items
      from private.memory_units m
      left join lateral (
        select jsonb_agg(
          jsonb_build_object(
            'table', s.source_table,
            'id', s.source_id,
            'version', s.source_version
          )
        ) as refs
          from private.memory_sources s
         where s.memory_id = m.id
      ) src on true
     where m.scope_type = 'shared'
       and m.relationship_id = p_relationship
       and m.lifecycle_state = 'active'
       and m.content is not null
       and m.memory_type = 'pattern'
       and private.memory_unit_valid(m.id);
  end if;

  return jsonb_build_object(
    'enabled', enabled,
    'peer_enabled', peer_enabled,
    'member_count', members,
    'items', items
  );
end;
$$;

-- 5. Single-RTT Space Summary RPC (replaces 4 PostgREST queries + eliminates retired `shared_tasks` scan)
create or replace function public.get_space_summary(p_relationship uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_members integer := 0;
  v_open integer := 0;
  v_received integer := 0;
  v_emotion_count integer := 0;
  v_upcoming jsonb := '[]'::jsonb;
begin
  if v_uid is null or not private.is_member(p_relationship) then
    raise exception 'FORBIDDEN';
  end if;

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
    from public.relationship_wish_cards
   where relationship_id = p_relationship
     and recipient_id = v_uid
     and status = 'sent'
     and kind = 'invitation';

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

revoke all on function public.get_space_summary(uuid) from public, anon;
grant execute on function public.get_space_summary(uuid) to authenticated;
