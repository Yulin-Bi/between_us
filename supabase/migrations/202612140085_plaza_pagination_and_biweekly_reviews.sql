-- 085: Plaza 20-item pagination + latest/hot sort, Echo Sea pagination,
--      and Bi-Weekly Sat/Sun Review Letters with higher valid-record gate.
--
-- 1) Plaza:
--    * `plaza_list_posts(p_limit, p_only_mine, p_sort, p_offset)` strictly caps
--      `p_limit` to 20 per page, supports `p_sort` ('latest' | 'hot'), and
--      paginates via `p_offset` while keeping comment payloads bounded.
--    * `drift_get_state()` caps initial history lists to 20 items each and
--      exposes `pickedHasMore` / `thrownHasMore`; `drift_list_history(...)`
--      loads subsequent pages of 20.
--
-- 2) Bi-weekly Review Letters (来信):
--    * Fixed cadence moves from 7/5 days to 14 days (every 2 weeks):
--        - `memo` (最近生活): 2nd week's Saturday at 08:00 Asia/Shanghai
--        - `emotion` (情绪回顾): 2nd week's Sunday at 08:00 Asia/Shanghai
--    * Valid-record minimum gate raised to >= 4 valid records (non-whitespace
--      length >= 2) AND >= 60 total non-whitespace characters within the window;
--      low-signal cycles return `gate.eligible = false` and do not consume
--      `private.ai_usage` quota.

begin;

-- ---------------------------------------------------------------------------
-- 1) Plaza paginated & sortable feed (strictly <= 20 rows per request)
-- ---------------------------------------------------------------------------
drop function if exists public.plaza_list_posts(integer, boolean);

create or replace function public.plaza_list_posts(
  p_limit integer default 20,
  p_only_mine boolean default false,
  p_sort text default 'latest',
  p_offset integer default 0
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  lim int := least(greatest(coalesce(p_limit, 20), 1), 20);
  off int := greatest(coalesce(p_offset, 0), 0);
  sort_mode text := case when p_sort = 'hot' then 'hot' else 'latest' end;
  result jsonb;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  with ranked as (
    select
      p.id,
      p.author_id,
      p.anonymous,
      p.body,
      p.created_at,
      pr.display_name,
      pr.avatar,
      coalesce(lc.cnt, 0) as likes_count,
      coalesce(cc.cnt, 0) as comments_count
    from public.plaza_posts p
    left join public.profiles pr on pr.id = p.author_id
    left join lateral (
      select count(*)::int as cnt
      from public.plaza_post_likes l
      where l.post_id = p.id
    ) lc on true
    left join lateral (
      select count(*)::int as cnt
      from public.plaza_comments c
      where c.post_id = p.id
    ) cc on true
    where (
        (p_only_mine and p.author_id = uid)
        or (
          not p_only_mine
          and not exists (
            select 1 from public.plaza_hidden_posts h
            where h.user_id = uid and h.post_id = p.id
          )
        )
      )
      and not exists (
        select 1 from public.deletion_requests dr where dr.user_id = p.author_id
      )
    order by
      case when sort_mode = 'hot' then (coalesce(lc.cnt, 0) * 2 + coalesce(cc.cnt, 0) * 3) else 0 end desc,
      p.created_at desc,
      p.id desc
    limit lim
    offset off
  ),
  ordered as (
    select
      row_number() over (
        order by
          case when sort_mode = 'hot' then (r.likes_count * 2 + r.comments_count * 3) else 0 end desc,
          r.created_at desc,
          r.id desc
      ) as sort_rank,
      jsonb_build_object(
        'id', r.id,
        'authorId', case when r.author_id = uid then 'me' else case when r.anonymous then 'anon' else r.author_id::text end end,
        'authorName', case
          when r.anonymous then '匿名旅人'
          else coalesce(nullif(trim(r.display_name), ''), '知间朋友')
        end,
        'authorAvatar', case
          when r.anonymous then -1
          else coalesce(r.avatar, 0)
        end,
        'anonymous', r.anonymous,
        'body', r.body,
        'createdAt', (extract(epoch from r.created_at) * 1000)::bigint,
        'likes', r.likes_count,
        'likedByMe', exists (
          select 1 from public.plaza_post_likes l where l.post_id = r.id and l.user_id = uid
        ),
        'commentCount', r.comments_count,
        'comments', coalesce((
          select jsonb_agg(
            jsonb_build_object(
              'id', c.id,
              'authorId', case when c.author_id = uid then 'me' else case when c.anonymous then 'anon' else c.author_id::text end end,
              'authorName', case
                when c.anonymous then '匿名旅人'
                else coalesce(nullif(trim(c.display_name), ''), '知间朋友')
              end,
              'authorAvatar', case
                when c.anonymous then -1
                else coalesce(c.avatar, 0)
              end,
              'anonymous', c.anonymous,
              'body', c.body,
              'createdAt', (extract(epoch from c.created_at) * 1000)::bigint
            )
            order by c.created_at asc
          )
          from (
            select
              pc.id,
              pc.author_id,
              pc.anonymous,
              pc.body,
              pc.created_at,
              cpr.display_name,
              cpr.avatar
            from public.plaza_comments pc
            left join public.profiles cpr on cpr.id = pc.author_id
            where pc.post_id = r.id
            order by pc.created_at desc
            limit 50
          ) c
        ), '[]'::jsonb)
      ) as item
    from ranked r
  )
  select coalesce(jsonb_agg(item order by sort_rank asc), '[]'::jsonb)
  into result
  from ordered;

  return result;
end;
$$;

revoke all on function public.plaza_list_posts(integer, boolean, text, integer) from public, anon;
grant execute on function public.plaza_list_posts(integer, boolean, text, integer) to authenticated;

-- ---------------------------------------------------------------------------
-- 2) Echo Sea: cap initial history lists to 20 + paginated history RPC
-- ---------------------------------------------------------------------------
create or replace function public.drift_get_state()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  st public.drift_user_state;
  active_obj jsonb;
  picked_arr jsonb;
  thrown_arr jsonb;
  picked_has_more boolean := false;
  thrown_has_more boolean := false;
  pool_count int;
  today_key text;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  st := private.reconcile_drift_user(uid, now());
  today_key := to_char(private.shanghai_today(now()), 'YYYY-MM-DD');

  select jsonb_build_object(
    'id', b.id,
    'mood', b.mood,
    'body', b.body,
    'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
    'pickedAt', (extract(epoch from b.picked_at) * 1000)::bigint,
    'deadlineAt', (extract(epoch from b.deadline_at) * 1000)::bigint,
    'status', b.status,
    'alias', b.sender_alias
  )
  into active_obj
  from public.drift_bottles b
  where b.picker_id = uid and b.status = 'pending'
  order by b.picked_at desc
  limit 1;

  with picked_rows as (
    select *
    from public.drift_bottles
    where picker_id = uid and status in ('replied', 'expired')
    order by coalesce(replied_at, picked_at, created_at) desc, id desc
    limit 21
  )
  select
    (count(*) > 20),
    coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', b.id,
          'mood', b.mood,
          'body', b.body,
          'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
          'pickedAt', (extract(epoch from b.picked_at) * 1000)::bigint,
          'deadlineAt', (extract(epoch from b.deadline_at) * 1000)::bigint,
          'replySeal', b.reply_seal,
          'replyBody', b.reply_body,
          'repliedAt', case when b.replied_at is not null then (extract(epoch from b.replied_at) * 1000)::bigint else null end,
          'status', b.status,
          'alias', b.sender_alias
        )
        order by coalesce(b.replied_at, b.picked_at, b.created_at) desc, b.id desc
      ) filter (where b.rn <= 20),
      '[]'::jsonb
    )
  into picked_has_more, picked_arr
  from (
    select
      *,
      row_number() over (order by coalesce(replied_at, picked_at, created_at) desc, id desc) as rn
    from picked_rows
  ) b;

  with thrown_rows as (
    select *
    from public.drift_bottles
    where sender_id = uid
    order by created_at desc, id desc
    limit 21
  )
  select
    (count(*) > 20),
    coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', b.id,
          'mood', b.mood,
          'body', b.body,
          'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
          'echoReply', case when b.status = 'replied' and b.reply_body is not null then
            jsonb_build_object(
              'seal', b.reply_seal,
              'body', b.reply_body,
              'repliedAt', (extract(epoch from b.replied_at) * 1000)::bigint,
              'alias', coalesce(b.picker_alias, '远方旅人'),
              'unread', (b.echo_read_at is null)
            )
          else null end
        )
        order by b.created_at desc, b.id desc
      ) filter (where b.rn <= 20),
      '[]'::jsonb
    )
  into thrown_has_more, thrown_arr
  from (
    select
      *,
      row_number() over (order by created_at desc, id desc) as rn
    from thrown_rows
  ) b;

  select count(*)::int into pool_count
  from public.drift_bottles b
  where b.status = 'floating'
    and b.sender_id <> uid
    and not exists (select 1 from public.deletion_requests dr where dr.user_id = b.sender_id);

  return jsonb_build_object(
    'activeBottle', active_obj,
    'pickedHistory', picked_arr,
    'thrownBottles', thrown_arr,
    'pickedHasMore', picked_has_more,
    'thrownHasMore', thrown_has_more,
    'poolCount', pool_count,
    'lastPickDate', case when st.last_pick_date is not null then to_char(st.last_pick_date, 'YYYY-MM-DD') else null end,
    'todayKey', today_key,
    'cooldownUntil', case when st.cooldown_until is not null then (extract(epoch from st.cooldown_until) * 1000)::bigint else null end
  );
end;
$$;

create or replace function public.drift_list_history(
  p_kind text,
  p_limit integer default 20,
  p_offset integer default 0
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  lim int := least(greatest(coalesce(p_limit, 20), 1), 20);
  off int := greatest(coalesce(p_offset, 0), 0);
  result jsonb;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if p_kind not in ('picked', 'thrown') then
    raise exception 'INVALID_KIND';
  end if;

  if p_kind = 'picked' then
    select coalesce(jsonb_agg(item order by rn asc), '[]'::jsonb)
    into result
    from (
      select
        row_number() over (order by coalesce(b.replied_at, b.picked_at, b.created_at) desc, b.id desc) as rn,
        jsonb_build_object(
          'id', b.id,
          'mood', b.mood,
          'body', b.body,
          'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
          'pickedAt', (extract(epoch from b.picked_at) * 1000)::bigint,
          'deadlineAt', (extract(epoch from b.deadline_at) * 1000)::bigint,
          'replySeal', b.reply_seal,
          'replyBody', b.reply_body,
          'repliedAt', case when b.replied_at is not null then (extract(epoch from b.replied_at) * 1000)::bigint else null end,
          'status', b.status,
          'alias', b.sender_alias
        ) as item
      from (
        select *
        from public.drift_bottles
        where picker_id = uid and status in ('replied', 'expired')
        order by coalesce(replied_at, picked_at, created_at) desc, id desc
        limit lim
        offset off
      ) b
    ) s;
  else
    select coalesce(jsonb_agg(item order by rn asc), '[]'::jsonb)
    into result
    from (
      select
        row_number() over (order by b.created_at desc, b.id desc) as rn,
        jsonb_build_object(
          'id', b.id,
          'mood', b.mood,
          'body', b.body,
          'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
          'echoReply', case when b.status = 'replied' and b.reply_body is not null then
            jsonb_build_object(
              'seal', b.reply_seal,
              'body', b.reply_body,
              'repliedAt', (extract(epoch from b.replied_at) * 1000)::bigint,
              'alias', coalesce(b.picker_alias, '远方旅人'),
              'unread', (b.echo_read_at is null)
            )
          else null end
        ) as item
      from (
        select *
        from public.drift_bottles
        where sender_id = uid
        order by created_at desc, id desc
        limit lim
        offset off
      ) b
    ) s;
  end if;

  return result;
end;
$$;

revoke all on function public.drift_list_history(text, integer, integer) from public, anon;
grant execute on function public.drift_list_history(text, integer, integer) to authenticated;

-- ---------------------------------------------------------------------------
-- 3) Bi-Weekly Review Letters: 2nd-week Saturday (memo) / Sunday (emotion)
--    + Raised valid-record gate (>= 4 valid records AND >= 60 non-ws chars)
-- ---------------------------------------------------------------------------
create or replace function private.next_biweekly_review_at(
  p_scope text,
  p_from timestamptz default now()
)
returns timestamptz
language plpgsql
stable
set search_path = ''
as $$
declare
  local_d date := (coalesce(p_from, now()) at time zone 'Asia/Shanghai')::date;
  cur_dow int := extract(isodow from local_d)::int; -- 1=Mon .. 7=Sun
  week1_mon date := local_d - (cur_dow - 1);
  target_sat date := week1_mon + 12; -- Saturday of next ISO week (2nd week)
  target_date date;
begin
  -- Always give at least > 1 full week (8..14 days to Saturday) so the first
  -- bi-weekly window collects meaningful records before delivering a letter.
  if target_sat - local_d <= 7 then
    target_sat := target_sat + 7;
  end if;
  target_date := case when p_scope = 'memo' then target_sat else target_sat + 1 end;
  return (target_date + time '08:00') at time zone 'Asia/Shanghai';
end;
$$;

revoke all on function private.next_biweekly_review_at(text, timestamptz)
  from public, anon, authenticated, service_role;

-- Replace old 7/5-day cadence with 14-day bi-weekly Sat/Sun cadence; preserve
-- all completed reviews and existing opt-in / opt-out preferences.
alter table public.ai_permissions drop constraint if exists ai_permissions_cadence_days_check;
drop trigger if exists review_runtime_guard on public.ai_permissions;

update public.review_jobs j
set status = 'cancelled',
    lease_token = null,
    lease_until = null
from public.ai_permissions p
where j.owner_id = p.owner_id
  and j.scope = p.scope
  and j.status in ('pending', 'running')
  and p.cadence_days <> 14;

update public.ai_permissions
set cadence_days = 14,
    next_run_at = case
      when auto_enabled then private.next_biweekly_review_at(scope, now())
      else null
    end
where cadence_days <> 14;

alter table public.ai_permissions alter column cadence_days set default 14;
alter table public.ai_permissions
  add constraint ai_permissions_cadence_days_check check (cadence_days = 14);

create or replace function private.initialize_review_cadence()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.cadence_days = 14;
  return new;
end;
$$;

create trigger review_runtime_guard
  before update on public.ai_permissions
  for each row execute function private.ensure_review_runtime();

create or replace function private.seed_analysis_defaults(p_owner uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  t timestamptz := clock_timestamp();
  n int;
  inserted int := 0;
begin
  perform private.lock_ai_state();
  if exists(select 1 from public.deletion_requests where user_id = p_owner) then
    return;
  end if;
  insert into private.memory_consents(owner_id, purpose, enabled, source_tables, since_at, is_default)
  values(p_owner, 'profile_memory', true, array['profile_entries'], t, true)
  on conflict do nothing;
  get diagnostics n = ROW_COUNT;
  inserted := inserted + n;

  insert into private.memory_consents(owner_id, purpose, enabled, source_tables, since_at, source_since, is_default)
  values(
    p_owner,
    'source_memory',
    true,
    array['personal_items', 'private_notes'],
    t,
    jsonb_build_object('personal_items', t, 'private_notes', t),
    true
  )
  on conflict do nothing;
  get diagnostics n = ROW_COUNT;
  inserted := inserted + n;

  insert into public.ai_permissions(owner_id, scope, enabled, auto_enabled, cadence_days, next_run_at, processing_since)
  select
    p_owner,
    scope,
    true,
    true,
    14,
    private.next_biweekly_review_at(scope, t),
    t
  from (values ('memo'), ('emotion')) v(scope)
  on conflict do nothing;
  get diagnostics n = ROW_COUNT;
  inserted := inserted + n;

  if inserted > 0 then
    insert into private.memory_audit(actor_id, operation, status)
    values(p_owner, 'analysis_defaults', 'initialized');
  end if;
end;
$$;

create or replace function private.configure_review_before_defaults(
  target_scope text,
  allow_processing boolean
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  p public.ai_permissions;
begin
  if uid is null or target_scope is null or target_scope not in ('memo', 'emotion') or allow_processing is null then
    raise exception 'FORBIDDEN';
  end if;
  insert into public.ai_permissions(owner_id, scope)
  values(uid, target_scope)
  on conflict do nothing;

  select * into p
  from public.ai_permissions
  where owner_id = uid and scope = target_scope
  for update;

  if p.enabled = allow_processing and p.auto_enabled = allow_processing then
    return;
  end if;

  update public.ai_permissions
  set enabled = allow_processing,
      auto_enabled = allow_processing,
      cadence_days = 14,
      version = version + 1,
      updated_at = now(),
      next_run_at = case
        when allow_processing then private.next_biweekly_review_at(target_scope, now())
        else null
      end
  where owner_id = uid and scope = target_scope;

  if not allow_processing then
    delete from public.private_insights where owner_id = uid and scope = target_scope;
  end if;
end;
$$;

create or replace function private.claim_review_job_pre_p0()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  p public.ai_permissions;
  j public.review_jobs;
  cutoff timestamptz;
  next_at timestamptz;
  target_dow int;
begin
  for p in
    select *
    from public.ai_permissions
    where enabled
      and auto_enabled
      and next_run_at <= now()
      and not exists(select 1 from public.deletion_requests d where d.user_id = ai_permissions.owner_id)
    order by next_run_at
    for update skip locked
    limit 20
  loop
    cutoff := ((now() at time zone 'Asia/Shanghai')::date + time '08:00') at time zone 'Asia/Shanghai';
    if cutoff > now() then
      cutoff := cutoff - interval '1 day';
    end if;

    insert into public.review_jobs(owner_id, scope, permission_version, period_start, period_end)
    values(p.owner_id, p.scope, p.version, cutoff - make_interval(days => p.cadence_days), cutoff)
    on conflict do nothing;

    target_dow := case when p.scope = 'memo' then 6 else 7 end;
    if p.next_run_at is not null
       and extract(isodow from (p.next_run_at at time zone 'Asia/Shanghai'))::int = target_dow
       and extract(hour from (p.next_run_at at time zone 'Asia/Shanghai'))::int = 8 then
      next_at := p.next_run_at;
      while next_at <= now() loop
        next_at := next_at + interval '14 days';
      end loop;
    else
      next_at := private.next_biweekly_review_at(p.scope, now());
    end if;

    update public.ai_permissions
    set next_run_at = next_at
    where owner_id = p.owner_id and scope = p.scope;
  end loop;

  update public.review_jobs
  set status = case when attempts >= 3 then 'failed' else 'pending' end,
      retry_at = now(),
      lease_token = null,
      error_code = 'WORKER_TIMEOUT'
  where status = 'running' and lease_until < now();

  select * into j
  from public.review_jobs
  where status = 'pending'
    and retry_at <= now()
    and not exists(select 1 from public.deletion_requests d where d.user_id = review_jobs.owner_id)
  order by created_at
  for update skip locked
  limit 1;

  if not found then
    return null;
  end if;

  update public.review_jobs
  set status = 'running',
      attempts = attempts + 1,
      lease_token = gen_random_uuid(),
      lease_until = now() + interval '5 minutes'
  where id = j.id
  returning * into j;

  return jsonb_build_object('id', j.id, 'token', j.lease_token);
end;
$$;

create or replace function private.review_job_context_pre_p0(jid uuid, token uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  j public.review_jobs;
  p public.ai_permissions;
  records jsonb;
  rids uuid[];
  used private.ai_usage;
  since_at timestamptz;
  previous public.personal_reviews;
  min_records int := 4;
  min_chars int := 60;
  valid_records int := 0;
  valid_chars int := 0;
  eligible boolean := false;
begin
  select * into j from public.review_jobs where id = jid;
  select * into p from public.ai_permissions where owner_id = j.owner_id and scope = j.scope for update;
  if not found or not p.enabled or not p.auto_enabled or p.version <> j.permission_version then
    raise exception 'FORBIDDEN';
  end if;

  select * into j
  from public.review_jobs
  where id = jid and lease_token = token and status = 'running' and lease_until > now()
  for update;
  if not found then
    raise exception 'CONFLICT';
  end if;

  select coalesce(max(period_end), j.period_start) into since_at
  from public.review_jobs
  where owner_id = j.owner_id
    and scope = j.scope
    and status in ('done', 'skipped')
    and period_end <= j.period_start;

  if j.scope = 'memo' then
    select
      jsonb_agg(
        jsonb_build_object(
          'kind', x.kind,
          'content', x.content,
          'due_at', x.due_at,
          'completed', x.completed_at is not null
        )
      ),
      coalesce(count(*) filter (where x.clean_len >= 2), 0)::int,
      coalesce(sum(x.clean_len) filter (where x.clean_len >= 2), 0)::int
    into records, valid_records, valid_chars
    from (
      select
        pi.*,
        char_length(regexp_replace(coalesce(pi.content, ''), '\s+', '', 'g')) as clean_len
      from public.personal_items pi
      where pi.owner_id = j.owner_id
        and pi.updated_at >= since_at
        and pi.updated_at < j.period_end
      order by pi.updated_at, pi.id
    ) x;
    rids := '{}';
  else
    select
      jsonb_agg(
        jsonb_build_object(
          'content', x.content,
          'mood', x.mood,
          'space', x.relationship_id
        )
      ),
      array_agg(distinct x.relationship_id),
      coalesce(count(*) filter (where x.clean_len >= 2), 0)::int,
      coalesce(sum(x.clean_len) filter (where x.clean_len >= 2), 0)::int
    into records, rids, valid_records, valid_chars
    from (
      select
        n.*,
        char_length(regexp_replace(coalesce(n.content, ''), '\s+', '', 'g')) as clean_len
      from public.private_notes n
      join public.relationships r on r.id = n.relationship_id and r.status = 'active'
      where n.owner_id = j.owner_id
        and n.updated_at >= since_at
        and n.updated_at < j.period_end
        and exists(
          select 1 from public.relationship_members m
          where m.relationship_id = r.id and m.user_id = j.owner_id
        )
      order by n.updated_at, n.id
    ) x;
  end if;

  eligible := (valid_records >= min_records and valid_chars >= min_chars);

  select * into previous
  from public.personal_reviews r
  where r.owner_id = j.owner_id
    and r.scope = j.scope
    and r.period_end <= j.period_start
    and not exists(
      select 1 from unnest(r.relationship_ids) rid
      where not exists(
        select 1
        from public.relationships rel
        join public.relationship_members m on m.relationship_id = rel.id
        where rel.id = rid and rel.status = 'active' and m.user_id = j.owner_id
      )
    )
  order by r.period_end desc, r.created_at desc, r.id desc
  limit 1;

  if previous.id is not null then
    select array_agg(distinct rid) into rids
    from unnest(coalesce(rids, '{}') || previous.relationship_ids) rid;
  end if;

  -- Only charge AI usage quota when the bi-weekly cycle actually passes the valid-record gate.
  if eligible then
    insert into private.ai_usage(user_id, calls, last_call)
    values(j.owner_id, 0, now() - interval '1 minute')
    on conflict do nothing;
    select * into used from private.ai_usage where user_id = j.owner_id and day = current_date for update;
    if used.calls >= 30 then
      raise exception 'RATE_LIMITED';
    end if;
    update private.ai_usage set calls = calls + 1, last_call = now()
    where user_id = j.owner_id and day = current_date;
  end if;

  return jsonb_build_object(
    'previous_review', case
      when previous.id is null then null
      else jsonb_build_object(
        'title', previous.title,
        'summary', previous.summary,
        'advice', previous.advice,
        'period_end', previous.period_end
      )
    end,
    'scope', j.scope,
    'records', coalesce(records, '[]'::jsonb),
    'relationship_ids', coalesce(rids, '{}'),
    'period_start', since_at,
    'period_end', j.period_end,
    'gate', jsonb_build_object(
      'min_records', min_records,
      'min_chars', min_chars,
      'valid_records', valid_records,
      'valid_chars', valid_chars,
      'eligible', eligible
    )
  );
end;
$$;

revoke all on function
  private.initialize_review_cadence(),
  private.seed_analysis_defaults(uuid),
  private.configure_review_before_defaults(text, boolean),
  private.claim_review_job_pre_p0(),
  private.review_job_context_pre_p0(uuid, uuid)
  from public, anon, authenticated, service_role;

commit;
