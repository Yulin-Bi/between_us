-- 086: Plaza Moderation (real reports + auto-hide), Anti-Spam Rate Limits,
--      Comment Self-Deletion, Unread Activity Summary, & Aligned Length Caps.

begin;

-- ---------------------------------------------------------------------------
-- 1) Moderation status, real reports table, and user activity read watermark
-- ---------------------------------------------------------------------------
alter table public.plaza_posts
  add column if not exists moderation_status text not null default 'active'
  check (moderation_status in ('active', 'hidden'));

create index if not exists plaza_posts_active_created_idx
  on public.plaza_posts (created_at desc, id desc)
  where moderation_status = 'active';

create table if not exists public.plaza_reports (
  post_id uuid not null references public.plaza_posts(id) on delete cascade,
  reporter_id uuid not null references auth.users(id) on delete cascade,
  reason text not null default 'inappropriate'
    check (char_length(trim(reason)) between 1 and 200),
  created_at timestamptz not null default now(),
  primary key (post_id, reporter_id)
);

create index if not exists plaza_reports_created_idx
  on public.plaza_reports (created_at desc);

create table if not exists public.plaza_user_state (
  user_id uuid primary key references auth.users(id) on delete cascade,
  last_activity_read_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.plaza_reports enable row level security;
alter table public.plaza_user_state enable row level security;

revoke all on table public.plaza_reports from public, anon, authenticated;
revoke all on table public.plaza_user_state from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- 2) Update plaza_list_posts to exclude moderated-hidden posts
-- ---------------------------------------------------------------------------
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
    where p.moderation_status = 'active'
      and (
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

-- ---------------------------------------------------------------------------
-- 3) Rate-limited & length-aligned create post / add comment / throw bottle
-- ---------------------------------------------------------------------------
create or replace function public.plaza_create_post(
  p_body text,
  p_anonymous boolean default false
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  cleaned text := trim(coalesce(p_body, ''));
  recent_count int;
  row_post public.plaza_posts;
  prof public.profiles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 500 then
    raise exception 'INVALID_POST_BODY';
  end if;

  -- Lightweight anti-spam: at most 2 posts per 60 seconds per user
  select count(*)::int into recent_count
  from public.plaza_posts
  where author_id = uid
    and created_at > now() - interval '60 seconds';
  if recent_count >= 2 then
    raise exception 'RATE_LIMITED_POST';
  end if;

  insert into public.plaza_posts(author_id, body, anonymous)
  values (uid, cleaned, coalesce(p_anonymous, false))
  returning * into row_post;

  select * into prof from public.profiles where id = uid;

  return jsonb_build_object(
    'id', row_post.id,
    'authorId', 'me',
    'authorName', case when row_post.anonymous then '匿名旅人' else coalesce(nullif(trim(prof.display_name), ''), '知间朋友') end,
    'authorAvatar', case when row_post.anonymous then -1 else coalesce(prof.avatar, 0) end,
    'anonymous', row_post.anonymous,
    'body', row_post.body,
    'createdAt', (extract(epoch from row_post.created_at) * 1000)::bigint,
    'likes', 0,
    'likedByMe', false,
    'commentCount', 0,
    'comments', '[]'::jsonb
  );
end;
$$;

create or replace function public.plaza_add_comment(
  p_post_id uuid,
  p_body text,
  p_anonymous boolean default false
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  cleaned text := trim(coalesce(p_body, ''));
  recent_count int;
  c public.plaza_comments;
  prof public.profiles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 240 then
    raise exception 'INVALID_COMMENT_BODY';
  end if;
  if not exists (
    select 1 from public.plaza_posts
    where id = p_post_id and moderation_status = 'active'
  ) then
    raise exception 'POST_NOT_FOUND';
  end if;

  -- Lightweight anti-spam: at most 5 comments per 60 seconds per user
  select count(*)::int into recent_count
  from public.plaza_comments
  where author_id = uid
    and created_at > now() - interval '60 seconds';
  if recent_count >= 5 then
    raise exception 'RATE_LIMITED_COMMENT';
  end if;

  insert into public.plaza_comments(post_id, author_id, body, anonymous)
  values (p_post_id, uid, cleaned, coalesce(p_anonymous, false))
  returning * into c;

  select * into prof from public.profiles where id = uid;

  return jsonb_build_object(
    'id', c.id,
    'authorId', 'me',
    'authorName', case when c.anonymous then '匿名旅人' else coalesce(nullif(trim(prof.display_name), ''), '知间朋友') end,
    'authorAvatar', case when c.anonymous then -1 else coalesce(prof.avatar, 0) end,
    'anonymous', c.anonymous,
    'body', c.body,
    'createdAt', (extract(epoch from c.created_at) * 1000)::bigint
  );
end;
$$;

create or replace function public.plaza_delete_comment(p_comment_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  affected int;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  delete from public.plaza_comments
  where id = p_comment_id and author_id = uid;
  get diagnostics affected = row_count;
  if affected = 0 then
    raise exception 'FORBIDDEN';
  end if;
end;
$$;

-- ---------------------------------------------------------------------------
-- 4) Real Plaza report RPC (records report, hides for reporter, auto-hides >=3)
-- ---------------------------------------------------------------------------
create or replace function public.plaza_report_post(
  p_post_id uuid,
  p_reason text default 'inappropriate'
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  cleaned_reason text := left(coalesce(nullif(trim(p_reason), ''), 'inappropriate'), 200);
  report_count int := 0;
  auto_hidden boolean := false;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if not exists (select 1 from public.plaza_posts where id = p_post_id) then
    return jsonb_build_object('reported', false, 'autoHidden', false);
  end if;

  insert into public.plaza_reports(post_id, reporter_id, reason)
  values (p_post_id, uid, cleaned_reason)
  on conflict (post_id, reporter_id) do nothing;

  insert into public.plaza_hidden_posts(user_id, post_id)
  values (uid, p_post_id)
  on conflict do nothing;

  select count(*)::int into report_count
  from public.plaza_reports
  where post_id = p_post_id;

  if report_count >= 3 then
    update public.plaza_posts
    set moderation_status = 'hidden'
    where id = p_post_id and moderation_status = 'active';
    auto_hidden := true;
  end if;

  return jsonb_build_object(
    'reported', true,
    'autoHidden', auto_hidden
  );
end;
$$;

-- ---------------------------------------------------------------------------
-- 5) Plaza unread activity summary & mark-read RPCs
-- ---------------------------------------------------------------------------
create or replace function public.plaza_get_activity_summary()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  since_at timestamptz;
  unread_comments int := 0;
  unread_likes int := 0;
  latest_post_id uuid;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  insert into public.plaza_user_state(user_id, last_activity_read_at)
  values (uid, now() - interval '7 days')
  on conflict (user_id) do nothing;

  select last_activity_read_at into since_at
  from public.plaza_user_state
  where user_id = uid;

  select count(*)::int into unread_comments
  from public.plaza_comments c
  join public.plaza_posts p on p.id = c.post_id
  where p.author_id = uid
    and p.moderation_status = 'active'
    and c.author_id <> uid
    and c.created_at > since_at;

  select count(*)::int into unread_likes
  from public.plaza_post_likes l
  join public.plaza_posts p on p.id = l.post_id
  where p.author_id = uid
    and p.moderation_status = 'active'
    and l.user_id <> uid
    and l.created_at > since_at;

  select post_id into latest_post_id
  from (
    select c.post_id, c.created_at
    from public.plaza_comments c
    join public.plaza_posts p on p.id = c.post_id
    where p.author_id = uid
      and p.moderation_status = 'active'
      and c.author_id <> uid
      and c.created_at > since_at
    union all
    select l.post_id, l.created_at
    from public.plaza_post_likes l
    join public.plaza_posts p on p.id = l.post_id
    where p.author_id = uid
      and p.moderation_status = 'active'
      and l.user_id <> uid
      and l.created_at > since_at
  ) events
  order by created_at desc
  limit 1;

  return jsonb_build_object(
    'unreadComments', unread_comments,
    'unreadLikes', unread_likes,
    'totalUnread', unread_comments + unread_likes,
    'latestPostId', latest_post_id
  );
end;
$$;

create or replace function public.plaza_mark_activity_read()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  insert into public.plaza_user_state(user_id, last_activity_read_at, updated_at)
  values (uid, now(), now())
  on conflict (user_id) do update
    set last_activity_read_at = now(),
        updated_at = now();
end;
$$;

-- ---------------------------------------------------------------------------
-- 6) Drift throw daily cap (max 5 bottles / Asia/Shanghai day)
-- ---------------------------------------------------------------------------
create or replace function public.drift_throw_bottle(
  p_mood text,
  p_body text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := now();
  today_d date := private.shanghai_today(now_ts);
  cleaned text := trim(coalesce(p_body, ''));
  thrown_today int := 0;
  st public.drift_user_state;
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 500 then
    raise exception 'INVALID_BOTTLE_BODY';
  end if;

  st := private.reconcile_drift_user(uid, now_ts);
  if st.cooldown_until is not null and st.cooldown_until > now_ts then
    raise exception 'COOLDOWN_ACTIVE';
  end if;

  select count(*)::int into thrown_today
  from public.drift_bottles
  where sender_id = uid
    and (created_at at time zone 'Asia/Shanghai')::date = today_d;
  if thrown_today >= 5 then
    raise exception 'DAILY_THROW_LIMIT';
  end if;

  insert into public.drift_bottles(sender_id, sender_alias, mood, body, status)
  values (uid, private.random_drift_alias(), p_mood, cleaned, 'floating')
  returning * into b;

  return jsonb_build_object(
    'id', b.id,
    'mood', b.mood,
    'body', b.body,
    'createdAt', (extract(epoch from b.created_at) * 1000)::bigint
  );
end;
$$;

-- ---------------------------------------------------------------------------
-- 7) Account deletion cleanup for new plaza_reports & plaza_user_state tables
-- ---------------------------------------------------------------------------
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

-- Permissions
revoke all on function public.plaza_delete_comment(uuid) from public, anon;
grant execute on function public.plaza_delete_comment(uuid) to authenticated;

revoke all on function public.plaza_report_post(uuid, text) from public, anon;
grant execute on function public.plaza_report_post(uuid, text) to authenticated;

revoke all on function public.plaza_get_activity_summary() from public, anon;
grant execute on function public.plaza_get_activity_summary() to authenticated;

revoke all on function public.plaza_mark_activity_read() from public, anon;
grant execute on function public.plaza_mark_activity_read() to authenticated;

revoke all on function public.execute_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;

commit;
