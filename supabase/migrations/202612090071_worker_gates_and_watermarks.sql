-- Production worker gates & per-user consumption watermarks:
-- 1) `private.user_worker_state` tracks per-user consolidation & Mango care watermarks
--    so already-consumed memos/emotions/chats are NEVER fed into the LLM twice.
-- 2) `list_cross_source_candidates` enforces a 72h (3-day) per-user cooldown,
--    strict `created_at > last_memory_source_at` incremental window, minimum new activity
--    volume/character gate, and a pending-candidate backlog cap.
-- 3) `list_mango_care_candidates` enforces a 72h card cooldown, 24h evaluation cooldown
--    (even when `should_send = false`), no stacked pending cards, strict unconsumed-signal
--    watermark, and high-signal distress/overload trigger gates before invoking the LLM.
begin;

create table if not exists private.user_worker_state (
  user_id uuid primary key references auth.users(id) on delete cascade,
  last_memory_consolidated_at timestamptz,
  last_memory_source_at timestamptz,
  last_mango_evaluated_at timestamptz,
  last_mango_source_at timestamptz,
  updated_at timestamptz not null default now()
);

revoke all on table private.user_worker_state from public, anon, authenticated;

drop function if exists public.list_cross_source_candidates(integer, integer);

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
    where c.purpose = 'profile_memory'
      and c.relationship_id is null
      and c.enabled is true
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
  ),
  user_watermarks as (
    select
      u.user_id,
      ws.last_memory_consolidated_at,
      -- Strictly consume only records newer than last_memory_source_at;
      -- for first-time users, look back up to 14 days.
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
  user_activity as (
    select
      w.user_id,
      w.source_after,
      (
        select count(*)::integer
        from public.personal_items p
        where p.owner_id = w.user_id and p.created_at > w.source_after
      )
      + (
        select count(*)::integer
        from public.private_notes n
        where n.owner_id = w.user_id and n.created_at > w.source_after
      )
      + (
        select count(*)::integer
        from public.agent_messages a
        where a.owner_id = w.user_id
          and a.role = 'user'
          and a.created_at > w.source_after
          and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
      ) as new_item_count,
      coalesce((
        select sum(length(btrim(coalesce(p.content, ''))))::integer
        from public.personal_items p
        where p.owner_id = w.user_id and p.created_at > w.source_after
      ), 0)
      + coalesce((
        select sum(length(btrim(coalesce(n.content, ''))))::integer
        from public.private_notes n
        where n.owner_id = w.user_id and n.created_at > w.source_after
      ), 0)
      + coalesce((
        select sum(length(btrim(coalesce(a.content, ''))))::integer
        from public.agent_messages a
        where a.owner_id = w.user_id
          and a.role = 'user'
          and a.created_at > w.source_after
          and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
      ), 0) as new_total_chars,
      greatest(
        coalesce((select max(p.created_at) from public.personal_items p where p.owner_id = w.user_id and p.created_at > w.source_after), '-infinity'::timestamptz),
        coalesce((select max(n.created_at) from public.private_notes n where n.owner_id = w.user_id and n.created_at > w.source_after), '-infinity'::timestamptz),
        coalesce((
          select max(a.created_at) from public.agent_messages a
          where a.owner_id = w.user_id
            and a.role = 'user'
            and a.created_at > w.source_after
            and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
        ), '-infinity'::timestamptz)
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
          select jsonb_agg(jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content, 'created_at', p.created_at) order by p.created_at desc)
          from (
            select id, kind, content, created_at
            from public.personal_items
            where owner_id = u.user_id and created_at > u.source_after
            order by created_at desc
            limit 15
          ) p
        ), '[]'::jsonb),
        'emotions', coalesce((
          select jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content, 'created_at', n.created_at) order by n.created_at desc)
          from (
            select id, mood, content, created_at
            from public.private_notes
            where owner_id = u.user_id and created_at > u.source_after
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
              and created_at > u.source_after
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
  from ranked_users u;

  return out_json;
end $$;

create or replace function public.mark_cross_source_consolidated(
  p_owner uuid,
  p_source_watermark timestamptz default null
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_mark timestamptz := coalesce(p_source_watermark, now());
begin
  if p_owner is null then
    return;
  end if;
  insert into private.user_worker_state (
    user_id,
    last_memory_consolidated_at,
    last_memory_source_at,
    updated_at
  )
  values (p_owner, now(), v_mark, now())
  on conflict (user_id) do update
    set last_memory_consolidated_at = now(),
        last_memory_source_at = greatest(
          coalesce(private.user_worker_state.last_memory_source_at, '-infinity'::timestamptz),
          v_mark
        ),
        updated_at = now();
end $$;

drop function if exists public.list_mango_care_candidates(integer, integer);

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
      -- 1) No card sent by Mango within card cooldown (default 72h)
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.created_at >= card_cooldown_since
      )
      -- 2) Do not stack a new care card while a previous Mango card is still pending
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.status = 'pending'
      )
      -- 3) Respect evaluation cooldown even when previous evaluation returned should_send=false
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
      ) as open_recent_todo_count,
      (
        select count(*)::integer
        from public.agent_messages a
        where a.owner_id = e.user_id
          and a.role = 'user'
          and a.created_at > e.signal_after
          and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
          and length(btrim(coalesce(a.content, ''))) >= 12
          and coalesce(a.content, '') ~ '(好累|太累|崩溃|焦虑|压力|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁|忙疯)'
      ) as distress_chat_count,
      greatest(
        coalesce((select max(n.created_at) from public.private_notes n where n.owner_id = e.user_id and n.created_at > e.signal_after), '-infinity'::timestamptz),
        coalesce((select max(p.created_at) from public.personal_items p where p.owner_id = e.user_id and p.kind = 'todo' and p.completed_at is null and p.created_at > e.signal_after), '-infinity'::timestamptz),
        coalesce((
          select max(a.created_at) from public.agent_messages a
          where a.owner_id = e.user_id
            and a.role = 'user'
            and a.created_at > e.signal_after
            and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
        ), '-infinity'::timestamptz)
      ) as latest_signal_at
    from eligible_spaces e
  ),
  qualified as (
    select *
    from signal_scored
    where latest_signal_at > '-infinity'::timestamptz
      and (
        -- High-signal gate: must have explicit distress emotion, distress chat,
        -- OR heavy todo backlog (>= 3) paired with at least one unconsumed signal.
        distress_emotion_count >= 1
        or distress_chat_count >= 1
        or (
          open_recent_todo_count >= 3
          and (
            exists (select 1 from public.private_notes n where n.owner_id = signal_scored.user_id and n.created_at > signal_scored.signal_after)
            or exists (
              select 1 from public.agent_messages a
              where a.owner_id = signal_scored.user_id
                and a.role = 'user'
                and a.created_at > signal_scored.signal_after
                and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
            )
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
            where owner_id = c.user_id and created_at > c.signal_after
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
            order by created_at desc
            limit 8
          ) p
        ), '[]'::jsonb),
        'recent_chat', coalesce((
          select jsonb_agg(jsonb_build_object('content', left(a.content, 180), 'created_at', a.created_at) order by a.created_at desc)
          from (
            select content, created_at
            from public.agent_messages
            where owner_id = c.user_id
              and role = 'user'
              and created_at > c.signal_after
              and private.context_allowed('agent_message', id, owner_id, 'personal_chat') is true
            order by created_at desc
            limit 6
          ) a
        ), '[]'::jsonb)
      )
    ),
    '[]'::jsonb
  )
  into out_json
  from qualified c;

  return out_json;
end $$;

create or replace function public.mark_mango_care_evaluated(
  p_owner uuid,
  p_source_watermark timestamptz default null
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_mark timestamptz := coalesce(p_source_watermark, now());
begin
  if p_owner is null then
    return;
  end if;
  insert into private.user_worker_state (
    user_id,
    last_mango_evaluated_at,
    last_mango_source_at,
    updated_at
  )
  values (p_owner, now(), v_mark, now())
  on conflict (user_id) do update
    set last_mango_evaluated_at = now(),
        last_mango_source_at = greatest(
          coalesce(private.user_worker_state.last_mango_source_at, '-infinity'::timestamptz),
          v_mark
        ),
        updated_at = now();
end $$;

revoke all on function
  public.list_cross_source_candidates(integer, integer, integer, integer, integer),
  public.mark_cross_source_consolidated(uuid, timestamptz),
  public.list_mango_care_candidates(integer, integer, integer),
  public.mark_mango_care_evaluated(uuid, timestamptz)
  from public, anon, authenticated;

grant execute on function
  public.list_cross_source_candidates(integer, integer, integer, integer, integer),
  public.mark_cross_source_consolidated(uuid, timestamptz),
  public.list_mango_care_candidates(integer, integer, integer),
  public.mark_mango_care_evaluated(uuid, timestamptz)
  to service_role;

commit;
