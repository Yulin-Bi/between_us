-- Unify openJiuwen cross-source memory consolidation with 知间's consent-first
-- `private.memory_units` ledger so every distilled memory is visible, confirmable,
-- editable, and forgettable in 「我的 → 个人画像」, and pgvector stays strictly a
-- 1:1 derived semantic index of confirmed memories.
begin;

create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 10
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  v_since_at timestamptz := now() - make_interval(hours => least(greatest(coalesce(p_hours, 72), 1), 720));
  max_users integer := least(greatest(coalesce(p_limit, 10), 1), 30);
  out_json jsonb;
begin
  with eligible_users as (
    select distinct c.owner_id as user_id
    from private.memory_consents c
    where c.purpose = 'profile_memory'
      and c.relationship_id is null
      and c.enabled is true
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
      and (
        exists (select 1 from public.personal_items p where p.owner_id = c.owner_id and p.created_at >= v_since_at)
        or exists (select 1 from public.private_notes n where n.owner_id = c.owner_id and n.created_at >= v_since_at)
        or exists (
          select 1 from public.agent_messages a
          where a.owner_id = c.owner_id
            and a.role = 'user'
            and a.created_at >= v_since_at
            and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
        )
      )
    limit max_users
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'user_id', u.user_id,
        'memos', coalesce((
          select jsonb_agg(jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content, 'created_at', p.created_at) order by p.created_at desc)
          from (
            select id, kind, content, created_at
            from public.personal_items
            where owner_id = u.user_id and created_at >= v_since_at
            order by created_at desc
            limit 15
          ) p
        ), '[]'::jsonb),
        'emotions', coalesce((
          select jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content, 'created_at', n.created_at) order by n.created_at desc)
          from (
            select id, mood, content, created_at
            from public.private_notes
            where owner_id = u.user_id and created_at >= v_since_at
            order by created_at desc
            limit 15
          ) n
        ), '[]'::jsonb),
        'chat_messages', coalesce((
          select jsonb_agg(jsonb_build_object('role', a.role, 'content', a.content, 'created_at', a.created_at) order by a.created_at desc)
          from (
            select role, content, created_at
            from public.agent_messages
            where owner_id = u.user_id
              and role = 'user'
              and created_at >= v_since_at
              and private.context_allowed('agent_message', id, owner_id, 'personal_chat') is true
            order by created_at desc
            limit 15
          ) a
        ), '[]'::jsonb),
        'existing_memories', coalesce((
          select jsonb_agg(jsonb_build_object('id', m.id, 'content', m.content, 'type', m.memory_type, 'state', m.confirmation_state) order by m.updated_at desc)
          from (
            select id, content, memory_type, confirmation_state, updated_at
            from private.memory_units
            where scope_type = 'personal'
              and owner_id = u.user_id
              and confirmation_state in ('confirmed', 'candidate')
              and lifecycle_state = 'active'
              and private.memory_unit_valid(id) is true
            order by updated_at desc
            limit 25
          ) m
        ), '[]'::jsonb)
      )
    ),
    '[]'::jsonb
  )
  into out_json
  from eligible_users u;

  return out_json;
end $$;

create or replace function public.upsert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_src_table text;
  v_src_id uuid;
  v_src_rev bigint;
  v_auth jsonb;
  x jsonb;
  c jsonb;
  raw_type text;
  mapped_type text;
  mapped_tag text;
  body text;
  quote text;
  mid uuid;
  inserted_count integer := 0;
begin
  perform private.lock_ai_state();
  if p_owner is null or jsonb_typeof(p_candidates) is distinct from 'array' then
    return 0;
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_owner) then
    return 0;
  end if;

  -- Pick the newest authorized, non-deleted personal source revision for provenance & cascading erasure.
  select s.source_table, s.source_id, s.revision, private.memory_source_authorization(s.source_table, s.source_id)
    into v_src_table, v_src_id, v_src_rev, v_auth
    from private.source_revisions s
   where s.owner_id = p_owner
     and s.source_table in ('personal_items', 'private_notes')
     and not s.deleted
     and private.memory_source_authorization(s.source_table, s.source_id) is not null
   order by s.origin_at desc, s.changed_at desc
   limit 1;

  if v_src_id is null or v_auth is null then
    return 0;
  end if;

  for x in select * from jsonb_array_elements(p_candidates) limit 5 loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      continue;
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      continue;
    end if;

    -- Skip exact duplicates already active/candidate for this user
    if exists (
      select 1
      from private.memory_units m
      where m.scope_type = 'personal'
        and m.owner_id = p_owner
        and m.lifecycle_state = 'active'
        and m.confirmation_state in ('confirmed', 'candidate')
        and lower(btrim(m.content)) = lower(body)
    ) then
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
    quote := left(btrim(coalesce(x->>'evidence_quote', body)), 140);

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
      confirmation_state,
      lifecycle_state
    )
    values (
      'personal',
      p_owner,
      null,
      mapped_type,
      body,
      v_auth,
      jsonb_build_array(jsonb_build_object('source_id', v_src_id, 'quote', quote)),
      mapped_tag,
      0.85,
      clock_timestamp() + interval '180 days',
      'ADD',
      'candidate',
      'active'
    )
    returning id into mid;

    insert into private.memory_sources (memory_id, source_table, source_id, source_version)
    values (mid, v_src_table, v_src_id, v_src_rev);

    for c in select * from jsonb_array_elements(coalesce(v_auth->'consents', '[]'::jsonb)) loop
      insert into private.memory_dependencies (memory_id, consent_id, consent_version)
      values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
      on conflict do nothing;
    end loop;

    insert into private.memory_audit (operation, memory_id, status)
    values ('ADD', mid, 'done');

    inserted_count := inserted_count + 1;
  end loop;

  return inserted_count;
end $$;

revoke all on function
  public.list_cross_source_candidates(integer, integer),
  public.upsert_cross_source_memory_candidates(uuid, jsonb)
  from public, anon, authenticated;

grant execute on function
  public.list_cross_source_candidates(integer, integer),
  public.upsert_cross_source_memory_candidates(uuid, jsonb)
  to service_role;

commit;
