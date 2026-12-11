-- 075: Audit Follow-Up Hardening (6 P1 + 1 P2 closure from review of 69a0c54)
-- Fixes:
--   1. P1-1: Require complete `p_source_refs` snapshot (drop legacy fallback) AND verify
--            `p_existing_memory_refs` (id + version + validity) in `upsert_cross_source_memory_candidates`,
--            raising `STALE_CONTEXT` on any mismatch so caller distinguishes stale from normal dedup.
--   2. P1-2: Expose `existing_memory_refs` (and `version` on `existing_memories`) in `list_cross_source_candidates`
--            so Worker preserves watermark on `STALE_CONTEXT`.
--   3. P1-3: Only unanswered Mango invitations (`kind = 'invitation'`) block subsequent Mango care
--            beyond the 72h cooldown; ordinary warm messages (`kind = 'message'`) obey cooldown only.
--   4. P1-4: Return `source_refs` in `list_mango_care_candidates` and re-verify `source_memory` consent,
--            cooldown/pending-invitation gate, and every input source ref inside `send_mango_care_card`
--            under `private.lock_ai_state()`.
--   5. P1-5: Include `version` in `list_confirmed_memories_for_vectors` and add
--            `verify_confirmed_memory_versions(p_items)` for post-embedding / pre-write ledger recheck.
--   6. P1-6: Bind `/v1/advice/feedback` ACE evolution to an officially submitted `public.advice_feedback`
--            row owned by `auth.uid()` (as `target_user_id`) and deduplicate retries via
--            `private.advice_feedback_evolutions`.

-- ---------------------------------------------------------------------------
-- 1) P1-1 & P1-2: Complete source + existing_memories snapshot verification
-- ---------------------------------------------------------------------------
create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15,
  p_min_items integer default 3,
  p_min_chars integer default 60,
  p_max_pending_candidates integer default 6
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  v_cooldown_hours integer := least(greatest(coalesce(p_hours, 72), 1), 720);
  v_cooldown_since timestamptz := now() - make_interval(hours => v_cooldown_hours);
  v_default_lookback timestamptz := now() - interval '14 days';
  v_min_items integer := least(greatest(coalesce(p_min_items, 3), 1), 50);
  v_min_chars integer := least(greatest(coalesce(p_min_chars, 60), 0), 5000);
  v_max_pending integer := least(greatest(coalesce(p_max_pending_candidates, 6), 1), 50);
  max_users integer := least(greatest(coalesce(p_limit, 15), 1), 50);
  out_json jsonb;
begin
  with consented_users as (
    select distinct c.owner_id as user_id
    from private.memory_consents c
    where c.purpose = 'source_memory'
      and c.relationship_id is null
      and c.enabled is true
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
  ),
  user_watermarks as (
    select
      u.user_id,
      ws.last_memory_consolidated_at,
      greatest(coalesce(ws.last_memory_source_at, '-infinity'::timestamptz), v_default_lookback) as source_after,
      (
        select count(*)::integer
        from private.memory_units m
        where m.scope_type = 'personal'
          and m.owner_id = u.user_id
          and m.confirmation_state = 'candidate'
          and m.lifecycle_state = 'active'
          and private.memory_unit_valid(m.id) is true
      ) as pending_candidates
    from consented_users u
    left join private.user_worker_state ws on ws.user_id = u.user_id
    where (ws.last_memory_consolidated_at is null or ws.last_memory_consolidated_at <= v_cooldown_since)
  ),
  authorized_memos as (
    select
      p.owner_id as user_id,
      p.id,
      p.kind,
      p.content,
      p.created_at,
      sr.revision
    from user_watermarks w
    join public.personal_items p
      on p.owner_id = w.user_id
     and p.created_at > w.source_after
    join private.source_revisions sr
      on sr.source_table = 'personal_items'
     and sr.source_id = p.id
     and sr.deleted is false
    where w.pending_candidates < v_max_pending
      and private.memory_source_authorization('personal_items', p.id) is not null
  ),
  authorized_notes as (
    select
      n.owner_id as user_id,
      n.id,
      n.mood,
      n.content,
      n.created_at,
      sr.revision
    from user_watermarks w
    join public.private_notes n
      on n.owner_id = w.user_id
     and n.created_at > w.source_after
    join private.source_revisions sr
      on sr.source_table = 'private_notes'
     and sr.source_id = n.id
     and sr.deleted is false
    where w.pending_candidates < v_max_pending
      and private.memory_source_authorization('private_notes', n.id) is not null
  ),
  user_activity as (
    select
      w.user_id,
      w.source_after,
      (select count(*)::integer from authorized_memos m where m.user_id = w.user_id)
      + (select count(*)::integer from authorized_notes n where n.user_id = w.user_id) as new_item_count,
      coalesce((select sum(length(btrim(coalesce(m.content, ''))))::integer from authorized_memos m where m.user_id = w.user_id), 0)
      + coalesce((select sum(length(btrim(coalesce(n.content, ''))))::integer from authorized_notes n where n.user_id = w.user_id), 0) as new_total_chars,
      greatest(
        coalesce((select max(m.created_at) from authorized_memos m where m.user_id = w.user_id), '-infinity'::timestamptz),
        coalesce((select max(n.created_at) from authorized_notes n where n.user_id = w.user_id), '-infinity'::timestamptz)
      ) as latest_source_at
    from user_watermarks w
    where w.pending_candidates < v_max_pending
  ),
  ranked_users as (
    select
      user_id,
      source_after,
      new_item_count,
      new_total_chars,
      latest_source_at
    from user_activity
    where new_item_count >= v_min_items
      and new_total_chars >= v_min_chars
      and latest_source_at > '-infinity'::timestamptz
    order by latest_source_at desc
    limit max_users
  ),
  ranked_existing_memories as (
    select
      m.owner_id as user_id,
      m.id,
      m.version,
      m.content,
      m.memory_type,
      m.confirmation_state,
      m.updated_at,
      row_number() over (partition by m.owner_id order by m.updated_at desc, m.id asc) as rn
    from ranked_users u
    join private.memory_units m
      on m.scope_type = 'personal'
     and m.owner_id = u.user_id
     and m.confirmation_state in ('confirmed', 'candidate')
     and m.lifecycle_state = 'active'
     and private.memory_unit_valid(m.id) is true
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'user_id', u.user_id,
        'source_watermark', u.latest_source_at,
        'new_item_count', u.new_item_count,
        'new_total_chars', u.new_total_chars,
        'memos', coalesce((
          select jsonb_agg(jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content, 'created_at', p.created_at, 'revision', p.revision) order by p.created_at desc)
          from (
            select id, kind, content, created_at, revision
            from authorized_memos
            where user_id = u.user_id
            order by created_at desc
            limit 15
          ) p
        ), '[]'::jsonb),
        'emotions', coalesce((
          select jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content, 'created_at', n.created_at, 'revision', n.revision) order by n.created_at desc)
          from (
            select id, mood, content, created_at, revision
            from authorized_notes
            where user_id = u.user_id
            order by created_at desc
            limit 15
          ) n
        ), '[]'::jsonb),
        'chat_messages', '[]'::jsonb,
        'source_refs', coalesce((
          select jsonb_agg(ref_obj)
          from (
            select jsonb_build_object('table', 'personal_items', 'id', id, 'revision', revision) as ref_obj
            from (
              select id, revision from authorized_memos where user_id = u.user_id order by created_at desc limit 15
            ) m_refs
            union all
            select jsonb_build_object('table', 'private_notes', 'id', id, 'revision', revision) as ref_obj
            from (
              select id, revision from authorized_notes where user_id = u.user_id order by created_at desc limit 15
            ) n_refs
          ) all_refs
        ), '[]'::jsonb),
        'existing_memories', coalesce((
          select jsonb_agg(
            jsonb_build_object('id', m.id, 'version', m.version, 'content', m.content, 'type', m.memory_type, 'state', m.confirmation_state)
            order by m.updated_at desc, m.id asc
          )
          from ranked_existing_memories m
          where m.user_id = u.user_id and m.rn <= 25
        ), '[]'::jsonb),
        'existing_memory_refs', coalesce((
          select jsonb_agg(
            jsonb_build_object('id', m.id, 'version', m.version)
            order by m.updated_at desc, m.id asc
          )
          from ranked_existing_memories m
          where m.user_id = u.user_id and m.rn <= 25
        ), '[]'::jsonb)
      )
    ),
    '[]'::jsonb
  )
  into out_json
  from ranked_users u;

  return out_json;
end $$;

revoke all on function public.list_cross_source_candidates(integer, integer, integer, integer, integer) from public, anon, authenticated;
grant execute on function public.list_cross_source_candidates(integer, integer, integer, integer, integer) to service_role;

drop function if exists public.upsert_cross_source_memory_candidates(uuid, jsonb, jsonb);

create or replace function public.upsert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb,
  p_existing_memory_refs jsonb default '[]'::jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_verified_refs jsonb := '[]'::jsonb;
  v_primary_auth jsonb := null;
  v_primary_src_id uuid := null;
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
  quote text;
  mid uuid;
  inserted_count integer := 0;
begin
  perform private.lock_ai_state();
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

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null then
      raise exception 'STALE_CONTEXT';
    end if;

    if v_primary_auth is null then
      v_primary_auth := v_cur_auth;
      v_primary_src_id := v_ref_id;
    end if;
    v_all_consents := v_all_consents || coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := v_verified_refs || jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev)
    );
  end loop;

  -- Re-verify EVERY existing memory that entered the LLM prompt (id + version + validity).
  if p_existing_memory_refs is not null then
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
  end if;

  if v_primary_auth is null or jsonb_array_length(v_verified_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  for x in select * from jsonb_array_elements(p_candidates) limit 5 loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      continue;
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      continue;
    end if;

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
      v_primary_auth,
      jsonb_build_array(jsonb_build_object('source_id', v_primary_src_id, 'quote', quote)),
      mapped_tag,
      0.85,
      clock_timestamp() + interval '180 days',
      'ADD',
      'candidate',
      'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(v_verified_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint)
      on conflict do nothing;
    end loop;

    for c in select * from jsonb_array_elements(v_all_consents) loop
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

revoke all on function public.upsert_cross_source_memory_candidates(uuid, jsonb, jsonb, jsonb) from public, anon, authenticated;
grant execute on function public.upsert_cross_source_memory_candidates(uuid, jsonb, jsonb, jsonb) to service_role;

-- ---------------------------------------------------------------------------
-- 2) P1-3 & P1-4: Mango care candidate cooldown vs invitation + send-time re-verification
-- ---------------------------------------------------------------------------
create or replace function public.list_mango_care_candidates(
  p_cooldown_hours integer default 72,
  p_eval_cooldown_hours integer default 24,
  p_limit integer default 5
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  mango_uid constant uuid := '00000000-0000-4000-8000-0000000000a1'::uuid;
  card_cooldown_since timestamptz := now() - make_interval(hours => least(greatest(coalesce(p_cooldown_hours, 72), 1), 720));
  eval_cooldown_since timestamptz := now() - make_interval(hours => least(greatest(coalesce(p_eval_cooldown_hours, 24), 1), 720));
  window_since timestamptz := now() - interval '72 hours';
  max_users integer := least(greatest(coalesce(p_limit, 5), 1), 30);
  out_json jsonb;
begin
  with eligible_spaces as (
    select
      m.user_id,
      r.id as relationship_id,
      greatest(coalesce(ws.last_mango_source_at, '-infinity'::timestamptz), window_since) as signal_after
    from public.relationships r
    join public.relationship_members m
      on m.relationship_id = r.id
     and m.user_id <> mango_uid
    left join private.user_worker_state ws on ws.user_id = m.user_id
    where r.is_companion is true
      and r.status = 'active'
      and not exists (select 1 from public.deletion_requests d where d.user_id = m.user_id)
      and exists (
        select 1
        from private.memory_consents mc
        where mc.owner_id = m.user_id
          and mc.purpose = 'source_memory'
          and mc.relationship_id is null
          and mc.enabled is true
      )
      -- 72h cooldown applies to all Mango cards (both warm messages & invitations)
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.created_at >= card_cooldown_since
      )
      -- Long-term pending gate ONLY applies to unanswered invitations, NOT ordinary warm messages
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.kind = 'invitation'
          and c.status in ('sent', 'pending')
      )
      and (ws.last_mango_evaluated_at is null or ws.last_mango_evaluated_at <= eval_cooldown_since)
  ),
  authorized_emotions as (
    select
      e.user_id,
      n.id,
      n.mood,
      n.content,
      n.created_at,
      sr.revision,
      row_number() over (partition by e.user_id order by n.created_at desc, n.id asc) as rn
    from eligible_spaces e
    join public.private_notes n
      on n.owner_id = e.user_id
     and n.created_at > e.signal_after
    join private.source_revisions sr
      on sr.source_table = 'private_notes'
     and sr.source_id = n.id
     and sr.deleted is false
    where private.memory_source_authorization('private_notes', n.id) is not null
  ),
  authorized_todos as (
    select
      e.user_id,
      p.id,
      p.content,
      p.created_at,
      sr.revision,
      row_number() over (partition by e.user_id order by p.created_at desc, p.id asc) as rn
    from eligible_spaces e
    join public.personal_items p
      on p.owner_id = e.user_id
     and p.kind = 'todo'
     and p.completed_at is null
    join private.source_revisions sr
      on sr.source_table = 'personal_items'
     and sr.source_id = p.id
     and sr.deleted is false
    where private.memory_source_authorization('personal_items', p.id) is not null
  ),
  signal_scored as (
    select
      e.user_id,
      e.relationship_id,
      e.signal_after,
      (
        select count(*)::integer
        from authorized_emotions n
        where n.user_id = e.user_id
          and (
            n.mood in ('有点累', '难过', '纠结', '生气', '委屈', 'tired', 'sad', 'anxious', 'angry', 'hurt', 'stressed')
            or coalesce(n.content, '') ~ '(好累|太累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁)'
          )
      ) as distress_emotion_count,
      (
        select count(*)::integer
        from authorized_todos p
        where p.user_id = e.user_id
          and p.created_at >= window_since
      ) as open_recent_todo_count,
      greatest(
        coalesce((select max(n.created_at) from authorized_emotions n where n.user_id = e.user_id), '-infinity'::timestamptz),
        coalesce((select max(p.created_at) from authorized_todos p where p.user_id = e.user_id and p.created_at > e.signal_after), '-infinity'::timestamptz)
      ) as latest_signal_at
    from eligible_spaces e
  ),
  qualified as (
    select *
    from signal_scored
    where latest_signal_at > '-infinity'::timestamptz
      and (
        distress_emotion_count >= 1
        or (
          open_recent_todo_count >= 3
          and exists (select 1 from authorized_emotions n where n.user_id = signal_scored.user_id)
        )
      )
    order by latest_signal_at desc
    limit max_users
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'user_id', c.user_id,
        'relationship_id', c.relationship_id,
        'source_watermark', c.latest_signal_at,
        'recent_emotions', coalesce((
          select jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', left(n.content, 200), 'created_at', n.created_at, 'revision', n.revision) order by n.created_at desc, n.id asc)
          from authorized_emotions n
          where n.user_id = c.user_id and n.rn <= 8
        ), '[]'::jsonb),
        'open_todos', coalesce((
          select jsonb_agg(jsonb_build_object('id', p.id, 'content', left(p.content, 120), 'created_at', p.created_at, 'revision', p.revision) order by p.created_at desc, p.id asc)
          from authorized_todos p
          where p.user_id = c.user_id and p.rn <= 8
        ), '[]'::jsonb),
        'recent_chat', '[]'::jsonb,
        'source_refs', coalesce((
          select jsonb_agg(ref_obj)
          from (
            select jsonb_build_object('table', 'private_notes', 'id', n.id, 'revision', n.revision) as ref_obj
            from authorized_emotions n
            where n.user_id = c.user_id and n.rn <= 8
            union all
            select jsonb_build_object('table', 'personal_items', 'id', p.id, 'revision', p.revision) as ref_obj
            from authorized_todos p
            where p.user_id = c.user_id and p.rn <= 8
          ) all_refs
        ), '[]'::jsonb)
      )
    ),
    '[]'::jsonb
  )
  into out_json
  from qualified c;

  return out_json;
end $$;

revoke all on function public.list_mango_care_candidates(integer, integer, integer) from public, anon, authenticated;
grant execute on function public.list_mango_care_candidates(integer, integer, integer) to service_role;

drop function if exists public.send_mango_care_card(uuid, text, text);

create or replace function public.send_mango_care_card(
  p_user uuid,
  p_kind text,
  p_content text,
  p_source_refs jsonb default null
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  mango uuid := private.mango_companion_id();
  rid uuid;
  cid uuid := gen_random_uuid();
  v_ref jsonb;
  v_ref_table text;
  v_ref_id uuid;
  v_ref_rev bigint;
  v_cur_rev bigint;
  v_cur_auth jsonb;
begin
  perform private.lock_ai_state();
  if p_user is null or p_kind not in ('message', 'invitation')
     or length(btrim(coalesce(p_content, ''))) not between 1 and 600 then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_user) then
    raise exception 'STALE_CONTEXT';
  end if;
  if not exists (
    select 1
    from private.memory_consents mc
    where mc.owner_id = p_user
      and mc.purpose = 'source_memory'
      and mc.relationship_id is null
      and mc.enabled is true
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Re-verify every input record snapshot that drove this proactive care card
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
     where s.owner_id = p_user
       and s.source_table = v_ref_table
       and s.source_id = v_ref_id
       and s.deleted is false;

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null then
      raise exception 'STALE_CONTEXT';
    end if;
  end loop;

  select r.id into rid
  from public.relationships r
  join public.relationship_members rm on rm.relationship_id = r.id and rm.user_id = p_user
  where r.is_companion = true and r.status = 'active'
  order by r.created_at asc
  limit 1;

  if rid is null then
    raise exception 'NOT_FOUND';
  end if;

  -- Prevent duplicate unanswered invitation under concurrent runs
  if exists (
    select 1
    from public.relationship_wish_cards c
    where c.relationship_id = rid
      and c.sender_id = mango
      and c.kind = 'invitation'
      and c.status in ('sent', 'pending')
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into public.relationship_wish_cards (id, relationship_id, sender_id, recipient_id, public_content, kind)
  values (cid, rid, mango, p_user, btrim(p_content), p_kind);

  return cid;
end;
$$;

revoke all on function public.send_mango_care_card(uuid, text, text, jsonb) from public, anon, authenticated;
grant execute on function public.send_mango_care_card(uuid, text, text, jsonb) to service_role;

-- ---------------------------------------------------------------------------
-- 3) P1-5: Expose version in vector ledger listing + pre-write version verifier
-- ---------------------------------------------------------------------------
create or replace function public.list_confirmed_memories_for_vectors(
  p_limit integer default 200,
  p_offset integer default 0,
  p_user uuid default null
)
returns jsonb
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
        'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end,
        'updated_at', m.updated_at
      )
      order by m.id asc
    ),
    '[]'::jsonb
  )
  from (
    select m.*
    from private.memory_units m
    where m.confirmation_state = 'confirmed'
      and m.lifecycle_state = 'active'
      and private.memory_unit_valid(m.id) is true
      and not exists (
        select 1
        from private.memory_sources ms
        where ms.memory_id = m.id
          and ms.source_table = 'profile_entries'
      )
      and (
        m.owner_id is null
        or not exists (
          select 1 from public.deletion_requests d where d.user_id = m.owner_id
        )
      )
      and (
        p_user is null
        or m.owner_id = p_user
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
    offset greatest(coalesce(p_offset, 0), 0)
  ) m;
$$;

revoke all on function public.list_confirmed_memories_for_vectors(integer, integer, uuid) from public, anon, authenticated;
grant execute on function public.list_confirmed_memories_for_vectors(integer, integer, uuid) to service_role;

create or replace function public.verify_confirmed_memory_versions(
  p_items jsonb
)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    jsonb_agg(m.id::text),
    '[]'::jsonb
  )
  from jsonb_to_recordset(coalesce(p_items, '[]'::jsonb)) as req(id uuid, version bigint)
  join private.memory_units m
    on m.id = req.id
   and m.version = req.version
  where m.confirmation_state = 'confirmed'
    and m.lifecycle_state = 'active'
    and private.memory_unit_valid(m.id) is true
    and not exists (
      select 1
      from private.memory_sources ms
      where ms.memory_id = m.id
        and ms.source_table = 'profile_entries'
    )
    and (
      m.owner_id is null
      or not exists (
        select 1 from public.deletion_requests d where d.user_id = m.owner_id
      )
    );
$$;

revoke all on function public.verify_confirmed_memory_versions(jsonb) from public, anon, authenticated;
grant execute on function public.verify_confirmed_memory_versions(jsonb) to service_role;

-- ---------------------------------------------------------------------------
-- 4) P1-6: Advice feedback ownership verification & ACE evolution deduplication
-- ---------------------------------------------------------------------------
create table if not exists private.advice_feedback_evolutions (
  advice_id uuid not null references public.relationship_advice on delete cascade,
  user_id uuid not null references auth.users on delete cascade,
  feedback text not null,
  reason text not null default '',
  evolved_at timestamptz not null default clock_timestamp(),
  primary key (advice_id, user_id)
);

revoke all on table private.advice_feedback_evolutions from public, anon, authenticated, service_role;

create or replace function public.claim_advice_feedback_evolution(
  p_advice uuid,
  p_relationship uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  a public.relationship_advice;
  f public.advice_feedback;
  e private.advice_feedback_evolutions;
  v_reason text;
begin
  perform private.lock_ai_state();
  if uid is null or p_advice is null or p_relationship is null then
    raise exception 'FORBIDDEN';
  end if;
  if not private.is_member(p_relationship)
     or exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;

  select * into a
    from public.relationship_advice
   where id = p_advice
     and relationship_id = p_relationship
     and target_user_id = uid;

  if not found then
    raise exception 'FORBIDDEN';
  end if;

  select * into f
    from public.advice_feedback
   where advice_id = p_advice
     and user_id = uid;

  if not found then
    raise exception 'FEEDBACK_NOT_FOUND';
  end if;

  v_reason := coalesce(f.reason, '');

  select * into e
    from private.advice_feedback_evolutions
   where advice_id = p_advice
     and user_id = uid
     for update;

  if found and e.feedback = f.feedback and e.reason = v_reason then
    return jsonb_build_object(
      'claimed', false,
      'duplicate', true,
      'vote', f.feedback,
      'reason', v_reason,
      'applied_rule_ids', coalesce(to_jsonb(a.applied_rule_ids), '[]'::jsonb),
      'suggestion_text', coalesce(a.advice, '')
    );
  end if;

  insert into private.advice_feedback_evolutions (advice_id, user_id, feedback, reason, evolved_at)
  values (p_advice, uid, f.feedback, v_reason, clock_timestamp())
  on conflict (advice_id, user_id) do update
    set feedback = excluded.feedback,
        reason = excluded.reason,
        evolved_at = excluded.evolved_at;

  return jsonb_build_object(
    'claimed', true,
    'duplicate', false,
    'vote', f.feedback,
    'reason', v_reason,
    'applied_rule_ids', coalesce(to_jsonb(a.applied_rule_ids), '[]'::jsonb),
    'suggestion_text', coalesce(a.advice, '')
  );
end $$;

revoke all on function public.claim_advice_feedback_evolution(uuid, uuid) from public, anon, service_role;
grant execute on function public.claim_advice_feedback_evolution(uuid, uuid) to authenticated;
