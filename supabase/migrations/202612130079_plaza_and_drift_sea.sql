-- 079: Online Plaza (广场发言/评论/点赞/隐藏) & Echo Sea (匿名漂流瓶)
-- Strict identity isolation:
--   * Direct SELECT on plaza/drift tables is denied to clients; all client reads & writes
--     flow through audited SECURITY DEFINER RPCs that enforce auth.uid(), mask anonymous
--     identities, enforce daily pick quotas (Asia/Shanghai day), 5-minute release refunds,
--     and 24h overdue -> 3-day cooldown penalties.

begin;

-- ---------------------------------------------------------------------------
-- 1) Plaza tables
-- ---------------------------------------------------------------------------
create table if not exists public.plaza_posts (
  id uuid primary key default gen_random_uuid(),
  author_id uuid not null references auth.users(id) on delete cascade,
  body text not null check (char_length(trim(body)) between 1 and 800),
  anonymous boolean not null default false,
  created_at timestamptz not null default now()
);

create index if not exists plaza_posts_created_idx
  on public.plaza_posts (created_at desc, id desc);
create index if not exists plaza_posts_author_idx
  on public.plaza_posts (author_id, created_at desc);

create table if not exists public.plaza_post_likes (
  post_id uuid not null references public.plaza_posts(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (post_id, user_id)
);

create index if not exists plaza_post_likes_user_idx
  on public.plaza_post_likes (user_id);

create table if not exists public.plaza_comments (
  id uuid primary key default gen_random_uuid(),
  post_id uuid not null references public.plaza_posts(id) on delete cascade,
  author_id uuid not null references auth.users(id) on delete cascade,
  body text not null check (char_length(trim(body)) between 1 and 400),
  anonymous boolean not null default false,
  created_at timestamptz not null default now()
);

create index if not exists plaza_comments_post_idx
  on public.plaza_comments (post_id, created_at asc);

create table if not exists public.plaza_hidden_posts (
  user_id uuid not null references auth.users(id) on delete cascade,
  post_id uuid not null references public.plaza_posts(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, post_id)
);

-- ---------------------------------------------------------------------------
-- 2) Echo Sea (anonymous drift bottles) tables
-- ---------------------------------------------------------------------------
create table if not exists public.drift_bottles (
  id uuid primary key default gen_random_uuid(),
  sender_id uuid not null references auth.users(id) on delete cascade,
  sender_alias text not null check (char_length(trim(sender_alias)) between 1 and 40),
  mood text not null check (
    mood in (
      '平静','开心','兴奋','期待','有点累','难过',
      '想念','纠结','生气','委屈','害羞','自豪','惊喜'
    )
  ),
  body text not null check (char_length(trim(body)) between 1 and 500),
  status text not null default 'floating' check (
    status in ('floating','pending','replied','expired','reported')
  ),
  picker_id uuid references auth.users(id) on delete set null,
  picker_alias text,
  picked_at timestamptz,
  deadline_at timestamptz,
  reply_seal text check (
    reply_seal is null or reply_seal in ('拍拍肩','抱抱你','送片星光')
  ),
  reply_body text check (
    reply_body is null or char_length(trim(reply_body)) between 1 and 500
  ),
  replied_at timestamptz,
  echo_read_at timestamptz,
  created_at timestamptz not null default now()
);

create index if not exists drift_bottles_floating_idx
  on public.drift_bottles (created_at desc)
  where status = 'floating';
create index if not exists drift_bottles_picker_idx
  on public.drift_bottles (picker_id, status, picked_at desc);
create index if not exists drift_bottles_sender_idx
  on public.drift_bottles (sender_id, created_at desc);

create table if not exists public.drift_user_state (
  user_id uuid primary key references auth.users(id) on delete cascade,
  last_pick_date date,
  cooldown_until timestamptz,
  updated_at timestamptz not null default now()
);

-- Enable strict RLS (deny direct table access; force audited RPCs)
alter table public.plaza_posts enable row level security;
alter table public.plaza_post_likes enable row level security;
alter table public.plaza_comments enable row level security;
alter table public.plaza_hidden_posts enable row level security;
alter table public.drift_bottles enable row level security;
alter table public.drift_user_state enable row level security;

revoke all on table public.plaza_posts from public, anon, authenticated;
revoke all on table public.plaza_post_likes from public, anon, authenticated;
revoke all on table public.plaza_comments from public, anon, authenticated;
revoke all on table public.plaza_hidden_posts from public, anon, authenticated;
revoke all on table public.drift_bottles from public, anon, authenticated;
revoke all on table public.drift_user_state from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- 3) Internal helpers
-- ---------------------------------------------------------------------------
create or replace function private.shanghai_today(p_now timestamptz default now())
returns date
language sql
stable
set search_path = ''
as $$
  select (p_now at time zone 'Asia/Shanghai')::date;
$$;

create or replace function private.random_drift_alias()
returns text
language plpgsql
volatile
set search_path = ''
as $$
declare
  prefixes text[] := array[
    '海边旅人', '夜航船客', '听风的人', '晚潮来信',
    '星光拾荒者', '云端过客', '灯塔守夜人', '浮屿微风'
  ];
  idx int;
  num int;
begin
  idx := 1 + floor(random() * array_length(prefixes, 1))::int;
  num := 10 + floor(random() * 89)::int;
  return prefixes[least(idx, array_length(prefixes, 1))] || ' #' || num::text;
end;
$$;

create or replace function private.reconcile_drift_user(p_user uuid, p_now timestamptz default now())
returns public.drift_user_state
language plpgsql
security definer
set search_path = ''
as $$
declare
  st public.drift_user_state;
  max_penalty timestamptz;
begin
  insert into public.drift_user_state(user_id)
  values (p_user)
  on conflict (user_id) do nothing;

  select * into st
  from public.drift_user_state
  where user_id = p_user
  for update;

  -- Expire any pending bottles past their 24h reply deadline
  with expired_rows as (
    update public.drift_bottles
    set status = 'expired'
    where picker_id = p_user
      and status = 'pending'
      and deadline_at is not null
      and deadline_at < p_now
    returning deadline_at + interval '3 days' as penalty_until
  )
  select max(penalty_until) into max_penalty from expired_rows;

  if max_penalty is not null then
    update public.drift_user_state
    set cooldown_until = greatest(coalesce(cooldown_until, max_penalty), max_penalty),
        updated_at = p_now
    where user_id = p_user
    returning * into st;
  end if;

  if st.cooldown_until is not null and st.cooldown_until <= p_now then
    update public.drift_user_state
    set cooldown_until = null,
        updated_at = p_now
    where user_id = p_user
    returning * into st;
  end if;

  return st;
end;
$$;

revoke all on function private.shanghai_today(timestamptz) from public, anon, authenticated;
revoke all on function private.random_drift_alias() from public, anon, authenticated;
revoke all on function private.reconcile_drift_user(uuid, timestamptz) from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- 4) Plaza RPCs
-- ---------------------------------------------------------------------------
create or replace function public.plaza_list_posts(
  p_limit integer default 40,
  p_only_mine boolean default false
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  lim int := least(greatest(coalesce(p_limit, 40), 1), 100);
  result jsonb;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  select coalesce(jsonb_agg(item order by created_at_ms desc), '[]'::jsonb)
  into result
  from (
    select
      (extract(epoch from p.created_at) * 1000)::bigint as created_at_ms,
      jsonb_build_object(
        'id', p.id,
        'authorId', case when p.author_id = uid then 'me' else case when p.anonymous then 'anon' else p.author_id::text end end,
        'authorName', case
          when p.anonymous then '匿名旅人'
          else coalesce(nullif(trim(pr.display_name), ''), '知间朋友')
        end,
        'authorAvatar', case
          when p.anonymous then -1
          else coalesce(pr.avatar, 0)
        end,
        'anonymous', p.anonymous,
        'body', p.body,
        'createdAt', (extract(epoch from p.created_at) * 1000)::bigint,
        'likes', (select count(*)::int from public.plaza_post_likes l where l.post_id = p.id),
        'likedByMe', exists (
          select 1 from public.plaza_post_likes l where l.post_id = p.id and l.user_id = uid
        ),
        'comments', coalesce((
          select jsonb_agg(
            jsonb_build_object(
              'id', c.id,
              'authorId', case when c.author_id = uid then 'me' else case when c.anonymous then 'anon' else c.author_id::text end end,
              'authorName', case
                when c.anonymous then '匿名旅人'
                else coalesce(nullif(trim(cpr.display_name), ''), '知间朋友')
              end,
              'authorAvatar', case
                when c.anonymous then -1
                else coalesce(cpr.avatar, 0)
              end,
              'anonymous', c.anonymous,
              'body', c.body,
              'createdAt', (extract(epoch from c.created_at) * 1000)::bigint
            )
            order by c.created_at asc
          )
          from public.plaza_comments c
          left join public.profiles cpr on cpr.id = c.author_id
          where c.post_id = p.id
        ), '[]'::jsonb)
      ) as item
    from public.plaza_posts p
    left join public.profiles pr on pr.id = p.author_id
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
    order by p.created_at desc, p.id desc
    limit lim
  ) sub;

  return result;
end;
$$;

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
  row_post public.plaza_posts;
  prof public.profiles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 800 then
    raise exception 'INVALID_POST_BODY';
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
    'comments', '[]'::jsonb
  );
end;
$$;

create or replace function public.plaza_delete_post(p_post_id uuid)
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
  delete from public.plaza_posts
  where id = p_post_id and author_id = uid;
  get diagnostics affected = row_count;
  if affected = 0 then
    raise exception 'FORBIDDEN';
  end if;
end;
$$;

create or replace function public.plaza_toggle_like(p_post_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  existed boolean;
  cnt int;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if not exists (select 1 from public.plaza_posts where id = p_post_id) then
    raise exception 'POST_NOT_FOUND';
  end if;

  delete from public.plaza_post_likes
  where post_id = p_post_id and user_id = uid;
  existed := found;

  if not existed then
    insert into public.plaza_post_likes(post_id, user_id)
    values (p_post_id, uid)
    on conflict do nothing;
  end if;

  select count(*)::int into cnt from public.plaza_post_likes where post_id = p_post_id;
  return jsonb_build_object('likedByMe', not existed, 'likes', cnt);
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
  c public.plaza_comments;
  prof public.profiles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 400 then
    raise exception 'INVALID_COMMENT_BODY';
  end if;
  if not exists (select 1 from public.plaza_posts where id = p_post_id) then
    raise exception 'POST_NOT_FOUND';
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

create or replace function public.plaza_hide_post(p_post_id uuid)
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
  if not exists (select 1 from public.plaza_posts where id = p_post_id) then
    return;
  end if;
  insert into public.plaza_hidden_posts(user_id, post_id)
  values (uid, p_post_id)
  on conflict do nothing;
end;
$$;

-- ---------------------------------------------------------------------------
-- 5) Echo Sea (Drift Bottle) RPCs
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

  select coalesce(jsonb_agg(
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
    order by coalesce(b.replied_at, b.picked_at, b.created_at) desc
  ), '[]'::jsonb)
  into picked_arr
  from (
    select * from public.drift_bottles
    where picker_id = uid and status in ('replied', 'expired')
    order by coalesce(replied_at, picked_at, created_at) desc
    limit 30
  ) b;

  select coalesce(jsonb_agg(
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
    order by b.created_at desc
  ), '[]'::jsonb)
  into thrown_arr
  from (
    select * from public.drift_bottles
    where sender_id = uid
    order by created_at desc
    limit 30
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
    'poolCount', pool_count,
    'lastPickDate', case when st.last_pick_date is not null then to_char(st.last_pick_date, 'YYYY-MM-DD') else null end,
    'todayKey', today_key,
    'cooldownUntil', case when st.cooldown_until is not null then (extract(epoch from st.cooldown_until) * 1000)::bigint else null end
  );
end;
$$;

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
  cleaned text := trim(coalesce(p_body, ''));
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

  st := private.reconcile_drift_user(uid, now());
  if st.cooldown_until is not null and st.cooldown_until > now() then
    raise exception 'COOLDOWN_ACTIVE';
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

create or replace function public.drift_pick_bottle()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := now();
  today_d date := private.shanghai_today(now_ts);
  st public.drift_user_state;
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;

  st := private.reconcile_drift_user(uid, now_ts);
  if st.cooldown_until is not null and st.cooldown_until > now_ts then
    raise exception 'COOLDOWN_ACTIVE';
  end if;

  if exists (
    select 1 from public.drift_bottles where picker_id = uid and status = 'pending'
  ) then
    raise exception 'PENDING_BOTTLE_EXISTS';
  end if;

  if st.last_pick_date is not null and st.last_pick_date >= today_d then
    raise exception 'DAILY_PICK_LIMIT';
  end if;

  select * into b
  from public.drift_bottles
  where status = 'floating'
    and sender_id <> uid
    and not exists (select 1 from public.deletion_requests dr where dr.user_id = sender_id)
  order by random()
  limit 1
  for update skip locked;

  if not found then
    raise exception 'SEA_EMPTY';
  end if;

  update public.drift_bottles
  set status = 'pending',
      picker_id = uid,
      picker_alias = private.random_drift_alias(),
      picked_at = now_ts,
      deadline_at = now_ts + interval '24 hours'
  where id = b.id
  returning * into b;

  update public.drift_user_state
  set last_pick_date = today_d,
      updated_at = now_ts
  where user_id = uid;

  return jsonb_build_object(
    'id', b.id,
    'mood', b.mood,
    'body', b.body,
    'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
    'pickedAt', (extract(epoch from b.picked_at) * 1000)::bigint,
    'deadlineAt', (extract(epoch from b.deadline_at) * 1000)::bigint,
    'status', b.status,
    'alias', b.sender_alias
  );
end;
$$;

create or replace function public.drift_reply_bottle(
  p_bottle_id uuid,
  p_body text,
  p_seal text default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := now();
  cleaned text := trim(coalesce(p_body, ''));
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 500 then
    raise exception 'INVALID_REPLY_BODY';
  end if;

  perform private.reconcile_drift_user(uid, now_ts);

  select * into b
  from public.drift_bottles
  where id = p_bottle_id and picker_id = uid and status = 'pending'
  for update;

  if not found then
    raise exception 'BOTTLE_NOT_PENDING';
  end if;

  if b.deadline_at is not null and b.deadline_at < now_ts then
    perform private.reconcile_drift_user(uid, now_ts);
    raise exception 'BOTTLE_EXPIRED';
  end if;

  update public.drift_bottles
  set status = 'replied',
      reply_seal = nullif(trim(coalesce(p_seal, '')), ''),
      reply_body = cleaned,
      replied_at = now_ts,
      echo_read_at = null
  where id = b.id
  returning * into b;

  return jsonb_build_object(
    'id', b.id,
    'status', b.status,
    'replySeal', b.reply_seal,
    'replyBody', b.reply_body,
    'repliedAt', (extract(epoch from b.replied_at) * 1000)::bigint
  );
end;
$$;

create or replace function public.drift_release_bottle(p_bottle_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := now();
  today_d date := private.shanghai_today(now_ts);
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  perform private.reconcile_drift_user(uid, now_ts);

  select * into b
  from public.drift_bottles
  where id = p_bottle_id and picker_id = uid and status = 'pending'
  for update;

  if not found then
    raise exception 'BOTTLE_NOT_PENDING';
  end if;

  if b.picked_at is null or now_ts - b.picked_at > interval '5 minutes' then
    raise exception 'RELEASE_WINDOW_CLOSED';
  end if;

  update public.drift_bottles
  set status = 'floating',
      picker_id = null,
      picker_alias = null,
      picked_at = null,
      deadline_at = null
  where id = b.id;

  update public.drift_user_state
  set last_pick_date = case when last_pick_date = today_d then null else last_pick_date end,
      updated_at = now_ts
  where user_id = uid;
end;
$$;

create or replace function public.drift_report_bottle(p_bottle_id uuid)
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

  update public.drift_bottles
  set status = 'reported'
  where id = p_bottle_id
    and picker_id = uid
    and status = 'pending';

  get diagnostics affected = row_count;
  if affected = 0 then
    raise exception 'BOTTLE_NOT_PENDING';
  end if;
end;
$$;

create or replace function public.drift_mark_echo_read(p_bottle_id uuid default null)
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

  update public.drift_bottles
  set echo_read_at = now()
  where sender_id = uid
    and status = 'replied'
    and echo_read_at is null
    and (p_bottle_id is null or id = p_bottle_id);
end;
$$;

-- Grants for all Plaza & Drift RPCs (authenticated only)
revoke all on function public.plaza_list_posts(integer, boolean) from public, anon;
grant execute on function public.plaza_list_posts(integer, boolean) to authenticated;

revoke all on function public.plaza_create_post(text, boolean) from public, anon;
grant execute on function public.plaza_create_post(text, boolean) to authenticated;

revoke all on function public.plaza_delete_post(uuid) from public, anon;
grant execute on function public.plaza_delete_post(uuid) to authenticated;

revoke all on function public.plaza_toggle_like(uuid) from public, anon;
grant execute on function public.plaza_toggle_like(uuid) to authenticated;

revoke all on function public.plaza_add_comment(uuid, text, boolean) from public, anon;
grant execute on function public.plaza_add_comment(uuid, text, boolean) to authenticated;

revoke all on function public.plaza_hide_post(uuid) from public, anon;
grant execute on function public.plaza_hide_post(uuid) to authenticated;

revoke all on function public.drift_get_state() from public, anon;
grant execute on function public.drift_get_state() to authenticated;

revoke all on function public.drift_throw_bottle(text, text) from public, anon;
grant execute on function public.drift_throw_bottle(text, text) to authenticated;

revoke all on function public.drift_pick_bottle() from public, anon;
grant execute on function public.drift_pick_bottle() to authenticated;

revoke all on function public.drift_reply_bottle(uuid, text, text) from public, anon;
grant execute on function public.drift_reply_bottle(uuid, text, text) to authenticated;

revoke all on function public.drift_release_bottle(uuid) from public, anon;
grant execute on function public.drift_release_bottle(uuid) to authenticated;

revoke all on function public.drift_report_bottle(uuid) from public, anon;
grant execute on function public.drift_report_bottle(uuid) to authenticated;

revoke all on function public.drift_mark_echo_read(uuid) from public, anon;
grant execute on function public.drift_mark_echo_read(uuid) to authenticated;

-- ---------------------------------------------------------------------------
-- 6) Include Plaza & Echo Sea cleanup in execute_account_deletion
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

  -- Clean plaza & drift bottle data owned by the deleting user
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

  -- Clean user's companion space playbooks & shared vectors before deleting the companion space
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

commit;
