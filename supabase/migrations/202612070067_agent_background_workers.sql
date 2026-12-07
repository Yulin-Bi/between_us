-- Service-role RPCs backing openJiuwen background workers:
-- 1) publish_evolved_relationship_advice: publishes privacy-audited ACEMemory dynamic advice
-- 2) list_confirmed_memories_for_vectors: lists authorized confirmed memories for pgvector sync & pruning
-- 3) list_cross_source_candidates: gathers consented memo + emotion + chat context for MemUpdateChecker consolidation
-- 4) list_mango_care_candidates: identifies companion-space users eligible for Mango proactive care (with cooldown)
begin;

create or replace function public.publish_evolved_relationship_advice(
  p_job uuid,
  p_token uuid,
  p_action text,
  p_title text,
  p_body text
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  j private.advice_jobs;
  s private.advice_input_snapshots;
  cfg private.advice_runtime;
  mid uuid;
  x jsonb;
  clean_action text := coalesce(btrim(p_action), 'none');
  clean_title text := btrim(coalesce(p_title, ''));
  clean_body text := btrim(coalesce(p_body, ''));
begin
  perform private.lock_ai_state();
  select * into j from private.advice_jobs where id = p_job;
  select * into s from private.advice_input_snapshots where id = p_job;
  if j.token = p_token and j.status = 'done' then
    return false;
  end if;
  if private.advice_input_valid(p_job, p_token) is not true or s.memory_snapshot is null then
    raise exception 'STALE_CONTEXT';
  end if;
  if clean_action not in ('none', 'offer_company', 'give_space', 'light_activity', 'gentle_check_in') then
    raise exception 'INVALID_SIGNAL';
  end if;

  select * into cfg from private.advice_runtime;
  if clean_action <> 'none' then
    if length(clean_title) not between 1 and 40 or length(clean_body) not between 1 and 500 then
      raise exception 'INVALID_ADVICE';
    end if;
    if not exists (
      select 1
      from private.advice_deliveries d
      where d.owner_id = j.owner_id
        and d.target_id = j.target_id
        and d.relationship_id = j.relationship_id
        and d.action = clean_action
        and d.delivered_at > clock_timestamp() - make_interval(days => cfg.repeat_days)
    ) then
      insert into public.relationship_advice (
        relationship_id, source_user_id, target_user_id, title, advice, policy_version, created_at
      )
      values (
        j.relationship_id, j.owner_id, j.target_id, clean_title, clean_body, s.policy_version, s.window_start
      )
      returning id into mid;

      insert into private.advice_deliveries
      values (mid, j.owner_id, j.target_id, j.relationship_id, clean_action, clock_timestamp());

      select jsonb_agg(ref || jsonb_build_object('table', 'private_notes'))
        into x
        from jsonb_array_elements(j.sources) ref;
      perform private.record_context('relationship_advice', mid, j.target_id, j.relationship_id, x);
      perform private.attach_memory_context('relationship_advice', mid, s.memory_snapshot);
    end if;
  end if;

  update private.advice_source_events
     set processed_at = clock_timestamp()
   where id = any(j.event_ids);

  insert into public.relationship_advice_settings (relationship_id, owner_id, enabled, last_analyzed_at)
  values (j.relationship_id, j.owner_id, true, clock_timestamp())
  on conflict (relationship_id, owner_id) do update
    set last_analyzed_at = excluded.last_analyzed_at;

  update private.advice_jobs
     set status = 'done',
         result_id = mid
   where id = p_job;

  return mid is not null;
end $$;

create or replace function public.list_confirmed_memories_for_vectors(
  p_limit integer default 200
) returns jsonb
language sql
security definer
set search_path = ''
stable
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
      order by m.updated_at desc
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
    order by m.updated_at desc
    limit least(greatest(coalesce(p_limit, 200), 1), 500)
  ) m;
$$;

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
          select jsonb_agg(jsonb_build_object('kind', p.kind, 'content', p.content, 'created_at', p.created_at) order by p.created_at desc)
          from (
            select kind, content, created_at
            from public.personal_items
            where owner_id = u.user_id and created_at >= v_since_at
            order by created_at desc
            limit 15
          ) p
        ), '[]'::jsonb),
        'emotions', coalesce((
          select jsonb_agg(jsonb_build_object('mood', n.mood, 'content', n.content, 'created_at', n.created_at) order by n.created_at desc)
          from (
            select mood, content, created_at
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
          select jsonb_agg(jsonb_build_object('id', m.id, 'content', m.content, 'type', m.memory_type) order by m.updated_at desc)
          from (
            select id, content, memory_type, updated_at
            from private.memory_units
            where scope_type = 'personal'
              and owner_id = u.user_id
              and confirmation_state = 'confirmed'
              and lifecycle_state = 'active'
              and private.memory_unit_valid(id) is true
            order by updated_at desc
            limit 20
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

create or replace function public.list_mango_care_candidates(
  p_cooldown_hours integer default 48,
  p_limit integer default 10
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  mango_uid constant uuid := '00000000-0000-4000-8000-0000000000a1'::uuid;
  cooldown_since timestamptz := now() - make_interval(hours => least(greatest(coalesce(p_cooldown_hours, 48), 1), 720));
  window_since timestamptz := now() - interval '72 hours';
  max_users integer := least(greatest(coalesce(p_limit, 10), 1), 30);
  out_json jsonb;
begin
  with candidates as (
    select m.user_id, r.id as relationship_id
    from public.relationships r
    join public.relationship_members m
      on m.relationship_id = r.id
     and m.user_id <> mango_uid
    where r.is_companion is true
      and r.status = 'active'
      and not exists (select 1 from public.deletion_requests d where d.user_id = m.user_id)
      and not exists (
        select 1
        from public.relationship_wish_cards c
        where c.relationship_id = r.id
          and c.sender_id = mango_uid
          and c.created_at >= cooldown_since
      )
    limit max_users
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'user_id', c.user_id,
        'relationship_id', c.relationship_id,
        'recent_emotions', coalesce((
          select jsonb_agg(jsonb_build_object('mood', n.mood, 'content', left(n.content, 200), 'created_at', n.created_at) order by n.created_at desc)
          from (
            select mood, content, created_at
            from public.private_notes
            where owner_id = c.user_id and created_at >= window_since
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
              and created_at >= window_since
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
  from candidates c;

  return out_json;
end $$;

revoke all on function
  public.publish_evolved_relationship_advice(uuid, uuid, text, text, text),
  public.list_confirmed_memories_for_vectors(integer),
  public.list_cross_source_candidates(integer, integer),
  public.list_mango_care_candidates(integer, integer)
  from public, anon, authenticated;

grant execute on function
  public.publish_evolved_relationship_advice(uuid, uuid, text, text, text),
  public.list_confirmed_memories_for_vectors(integer),
  public.list_cross_source_candidates(integer, integer),
  public.list_mango_care_candidates(integer, integer)
  to service_role;

commit;
