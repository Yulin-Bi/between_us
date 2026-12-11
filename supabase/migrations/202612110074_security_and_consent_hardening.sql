-- 074: Security, Consent & Operational Hardening (Batch 1 Audit Remediation)
-- Fixes:
--   P0-01: Enforce per-record `private.memory_source_authorization` in `list_cross_source_candidates`
--          and verify/record actual `p_source_refs` provenance in `upsert_cross_source_memory_candidates`.
--   P0-04: Prevent deletion/withdrawal race by locking `public.deletion_requests`, revoking direct
--          client writes, and verifying `scheduled_at <= now()` inside `execute_account_deletion`.
--   P1-05: Expose `public.verify_relationship_membership(p_relationship)` for strict member checks.
--   P1-07: Add optional `p_user` filter to `list_confirmed_memories_for_vectors` for per-user foreground sync.
--   P1-08: Enforce per-record `private.memory_source_authorization` in `list_mango_care_candidates`.
--   P1-10: Add `public.set_review_runtime_ready(p_ready)` for Python scheduler readiness self-healing.

-- ---------------------------------------------------------------------------
-- 1) P0-01: Per-record source authorization in cross-source consolidation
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
        -- Strictly omit agent_messages from background profile_memory consolidation until a dedicated chat-to-profile consent exists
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
  from ranked_users u;

  return out_json;
end $$;

revoke all on function public.list_cross_source_candidates(integer, integer, integer, integer, integer) from public, anon, authenticated;
grant execute on function public.list_cross_source_candidates(integer, integer, integer, integer, integer) to service_role;

drop function if exists public.upsert_cross_source_memory_candidates(uuid, jsonb);

create or replace function public.upsert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb default null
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

  if p_source_refs is not null and jsonb_typeof(p_source_refs) = 'array' and jsonb_array_length(p_source_refs) > 0 then
    -- Atomically re-verify EVERY actual source that was sent to the LLM.
    -- If ANY source was deleted, edited, suppressed, or revoked mid-flight, abort cleanly!
    for v_ref in select * from jsonb_array_elements(p_source_refs) loop
      v_ref_table := v_ref->>'table';
      v_ref_id := (v_ref->>'id')::uuid;
      v_ref_rev := (v_ref->>'revision')::bigint;
      if v_ref_table not in ('personal_items', 'private_notes') or v_ref_id is null or v_ref_rev is null then
        return 0;
      end if;

      select s.revision, private.memory_source_authorization(s.source_table, s.source_id)
        into v_cur_rev, v_cur_auth
        from private.source_revisions s
       where s.owner_id = p_owner
         and s.source_table = v_ref_table
         and s.source_id = v_ref_id
         and s.deleted is false;

      if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null then
        return 0;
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
  else
    -- Legacy fallback if caller didn't pass p_source_refs
    select s.source_table, s.source_id, s.revision, private.memory_source_authorization(s.source_table, s.source_id)
      into v_ref_table, v_ref_id, v_cur_rev, v_cur_auth
      from private.source_revisions s
     where s.owner_id = p_owner
       and s.source_table in ('personal_items', 'private_notes')
       and not s.deleted
       and private.memory_source_authorization(s.source_table, s.source_id) is not null
     order by s.origin_at desc, s.changed_at desc
     limit 1;

    if v_ref_id is null or v_cur_auth is null then
      return 0;
    end if;
    v_primary_auth := v_cur_auth;
    v_primary_src_id := v_ref_id;
    v_all_consents := coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev)
    );
  end if;

  if v_primary_auth is null or jsonb_array_length(v_verified_refs) = 0 then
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

    -- Link ALL actual input sources so deleting/revoking ANY source immediately invalidates this candidate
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

revoke all on function public.upsert_cross_source_memory_candidates(uuid, jsonb, jsonb) from public, anon, authenticated;
grant execute on function public.upsert_cross_source_memory_candidates(uuid, jsonb, jsonb) to service_role;

-- ---------------------------------------------------------------------------
-- 2) P0-04: Race-free account deletion & locked request/withdraw RPCs
-- ---------------------------------------------------------------------------
alter table public.deletion_requests
  add column if not exists status text not null default 'pending'
  check (status in ('pending', 'executing'));

-- Clients may only read their own deletion_requests; mutations MUST go through locked RPCs
revoke insert, update, delete on public.deletion_requests from authenticated;
grant select on public.deletion_requests to authenticated;

create or replace function public.request_account_deletion()
returns timestamptz
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  v_sched timestamptz;
  v_status text;
begin
  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;
  perform private.lock_ai_state();
  select status into v_status from public.deletion_requests where user_id = uid for update;
  if v_status = 'executing' then
    raise exception 'DELETION_IN_PROGRESS';
  end if;
  insert into public.deletion_requests(user_id, requested_at, scheduled_at, status)
  values (uid, now(), now() + interval '7 days', 'pending')
  on conflict (user_id) do update
    set requested_at = now(),
        scheduled_at = now() + interval '7 days',
        status = 'pending'
  returning scheduled_at into v_sched;
  return v_sched;
end;
$$;

revoke all on function public.request_account_deletion() from public, anon;
grant execute on function public.request_account_deletion() to authenticated;

create or replace function public.withdraw_account_deletion()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  v_status text;
begin
  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;
  perform private.lock_ai_state();
  select status into v_status from public.deletion_requests where user_id = uid for update;
  if not found then
    return;
  end if;
  if v_status = 'executing' then
    raise exception 'DELETION_IN_PROGRESS';
  end if;
  delete from public.deletion_requests where user_id = uid and status = 'pending';
end;
$$;

revoke all on function public.withdraw_account_deletion() from public, anon;
grant execute on function public.withdraw_account_deletion() to authenticated;

create or replace function public.execute_account_deletion(p_user uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_req public.deletion_requests;
begin
  perform private.lock_ai_state();

  -- Atomically lock and re-verify the deletion request so a concurrent withdrawal
  -- or re-scheduled 7-day window can NEVER be overwritten by a stale worker batch.
  select * into v_req
  from public.deletion_requests
  where user_id = p_user
  for update;

  if not found or (v_req.status <> 'executing' and v_req.scheduled_at > now()) then
    raise exception 'DELETION_NOT_DUE';
  end if;

  update public.deletion_requests
  set status = 'executing'
  where user_id = p_user;

  delete from private.ace_advice_playbooks
  where relationship_id in (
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
  perform private.execute_account_deletion_before_solo(p_user);
end;
$$;

revoke all on function public.execute_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;

-- ---------------------------------------------------------------------------
-- 3) P1-05: Strict authenticated relationship membership check RPC
-- ---------------------------------------------------------------------------
create or replace function public.verify_relationship_membership(p_relationship uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select auth.uid() is not null and private.is_member(p_relationship);
$$;

revoke all on function public.verify_relationship_membership(uuid) from public, anon;
grant execute on function public.verify_relationship_membership(uuid) to authenticated;

-- ---------------------------------------------------------------------------
-- 4) P1-07: Optional per-user filter on `list_confirmed_memories_for_vectors`
-- ---------------------------------------------------------------------------
drop function if exists public.list_confirmed_memories_for_vectors(integer, integer);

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

-- ---------------------------------------------------------------------------
-- 5) P1-08: Per-record authorization checks in `list_mango_care_candidates`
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
      -- Require user to have enabled source memory analysis consent
      and exists (
        select 1
        from private.memory_consents mc
        where mc.owner_id = m.user_id
          and mc.purpose = 'source_memory'
          and mc.relationship_id is null
          and mc.enabled is true
      )
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.created_at >= card_cooldown_since
      )
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.status in ('sent', 'pending')
      )
      and (ws.last_mango_evaluated_at is null or ws.last_mango_evaluated_at <= eval_cooldown_since)
  ),
  signal_scored as (
    select
      e.user_id,
      e.relationship_id,
      e.signal_after,
      (
        select count(*)::integer
        from public.private_notes n
        where n.owner_id = e.user_id
          and n.created_at > e.signal_after
          and private.memory_source_authorization('private_notes', n.id) is not null
          and (
            n.mood in ('有点累', '难过', '纠结', '生气', '委屈', 'tired', 'sad', 'anxious', 'angry', 'hurt', 'stressed')
            or coalesce(n.content, '') ~ '(好累|太累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁)'
          )
      ) as distress_emotion_count,
      (
        select count(*)::integer
        from public.personal_items p
        where p.owner_id = e.user_id
          and p.kind = 'todo'
          and p.completed_at is null
          and p.created_at >= window_since
          and private.memory_source_authorization('personal_items', p.id) is not null
      ) as open_recent_todo_count,
      greatest(
        coalesce((
          select max(n.created_at) from public.private_notes n
          where n.owner_id = e.user_id
            and n.created_at > e.signal_after
            and private.memory_source_authorization('private_notes', n.id) is not null
        ), '-infinity'::timestamptz),
        coalesce((
          select max(p.created_at) from public.personal_items p
          where p.owner_id = e.user_id
            and p.kind = 'todo'
            and p.completed_at is null
            and p.created_at > e.signal_after
            and private.memory_source_authorization('personal_items', p.id) is not null
        ), '-infinity'::timestamptz)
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
          and exists (
            select 1 from public.private_notes n
            where n.owner_id = signal_scored.user_id
              and n.created_at > signal_scored.signal_after
              and private.memory_source_authorization('private_notes', n.id) is not null
          )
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
          select jsonb_agg(jsonb_build_object('mood', n.mood, 'content', left(n.content, 200), 'created_at', n.created_at) order by n.created_at desc)
          from (
            select mood, content, created_at
            from public.private_notes
            where owner_id = c.user_id
              and created_at > c.signal_after
              and private.memory_source_authorization('private_notes', id) is not null
            order by created_at desc
            limit 8
          ) n
        ), '[]'::jsonb),
        'open_todos', coalesce((
          select jsonb_agg(jsonb_build_object('content', left(p.content, 120), 'created_at', p.created_at) order by p.created_at desc)
          from (
            select content, created_at
            from public.personal_items
            where owner_id = c.user_id
              and kind = 'todo'
              and completed_at is null
              and private.memory_source_authorization('personal_items', id) is not null
            order by created_at desc
            limit 8
          ) p
        ), '[]'::jsonb),
        'recent_chat', '[]'::jsonb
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

-- ---------------------------------------------------------------------------
-- 6) P1-10: Self-healing review_runtime readiness RPC for Python scheduler
-- ---------------------------------------------------------------------------
create or replace function public.set_review_runtime_ready(p_ready boolean default true)
returns void
language sql
security definer
set search_path = ''
as $$
  insert into public.review_runtime(id, ready)
  values (true, coalesce(p_ready, true))
  on conflict (id) do update
    set ready = excluded.ready;
$$;

revoke all on function public.set_review_runtime_ready(boolean) from public, anon, authenticated;
grant execute on function public.set_review_runtime_ready(boolean) to service_role;
