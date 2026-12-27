-- Acknowledgements reference immutable events from a visible page. Retain the
-- old time watermarks solely as the baseline for previously read activity.
begin;
set local lock_timeout = '3s';

alter table public.plaza_comments add column activity_read_at timestamptz;
alter table public.plaza_post_likes
  add column event_id uuid not null default gen_random_uuid(),
  add column activity_read_at timestamptz;

-- The PK covers all likes by post. Only unread candidates need timestamp access.
create index plaza_likes_unseen on public.plaza_post_likes(post_id, created_at desc)
  include (user_id, event_id) where activity_read_at is null;
create index plaza_comments_unseen on public.plaza_comments(post_id, created_at desc)
  include (author_id) where activity_read_at is null;

create or replace function public.plaza_get_activity_summary() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  since_at timestamptz;
  result jsonb;
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  insert into public.plaza_user_state(user_id, last_activity_read_at)
    values (uid, now() - interval '7 days') on conflict (user_id) do nothing;
  select last_activity_read_at into since_at from public.plaza_user_state where user_id = uid;

  with mine as materialized (
    select p.id, greatest(since_at, p.activity_read_through) as seen
    from public.plaza_posts p
    where p.author_id = uid and p.moderation_status = 'active'
      and not exists (select from public.deletion_requests where user_id = uid)
      and not exists (select from public.plaza_hidden_posts h where h.user_id = uid and h.post_id = p.id)
  ), events as (
    select p.id, c.created_at, true as is_comment from mine p
      join public.plaza_comments c on c.post_id = p.id
      where c.activity_read_at is null and c.author_id <> uid and c.created_at > p.seen
    union all
    select p.id, l.created_at, false from mine p
      join public.plaza_post_likes l on l.post_id = p.id
      where l.activity_read_at is null and l.user_id <> uid and l.created_at > p.seen
  )
  select jsonb_build_object(
    'unreadComments', count(*) filter (where is_comment),
    'unreadLikes', count(*) filter (where not is_comment),
    'totalUnread', count(*),
    'latestPostId', (select id from events order by created_at desc, id desc limit 1)
  ) into result from events;
  return result;
end $$;

create or replace function public.plaza_activity_post(p_post uuid) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  result jsonb;
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  select jsonb_build_object(
    -- The displayed count and its exact unread members share one MVCC snapshot.
    -- A re-like by the same account has a different opaque event ID.
    'likeIds', coalesce((
      select jsonb_agg(l.event_id)
      from public.plaza_post_likes l
      where l.post_id = p.id and l.activity_read_at is null and l.user_id <> uid
        and l.created_at > greatest(p.activity_read_through,
          coalesce((select last_activity_read_at from public.plaza_user_state where user_id = uid),
            now() - interval '7 days'))
    ), '[]'::jsonb),
    'post', jsonb_build_object(
      'id', p.id, 'authorId', 'me',
      'authorName', case when p.anonymous then '匿名旅人' else coalesce(nullif(trim(pr.display_name), ''), '知间朋友') end,
      'authorAvatar', case when p.anonymous then -1 else coalesce(pr.avatar, 0) end,
      'anonymous', p.anonymous, 'body', p.body, 'createdAt', (extract(epoch from p.created_at)*1000)::bigint,
      'likes', p.like_total, 'commentCount', p.comment_total,
      'likedByMe', exists(select from public.plaza_post_likes l where l.post_id = p.id and l.user_id = uid),
      'cursorAt', p.created_at, 'score', 0
    )
  ) into result
  from public.plaza_posts p left join public.profiles pr on pr.id = p.author_id
  where p.id = p_post and p.author_id = uid and p.moderation_status = 'active'
    and not exists (select from public.deletion_requests where user_id = uid)
    and not exists (select from public.plaza_hidden_posts h where h.user_id = uid and h.post_id = p.id);
  if not found then raise exception 'POST_NOT_FOUND'; end if;
  return result;
end $$;

drop function public.plaza_mark_activity_read(uuid, timestamptz);
create function public.plaza_mark_activity_read(p_post uuid, p_comments uuid[], p_likes uuid[])
returns void language plpgsql security definer set search_path = '' as $$
declare uid uuid := private.check_request_identity();
begin
  if not exists (
    select from public.plaza_posts p
    where p.id = p_post and p.author_id = uid and p.moderation_status = 'active'
      and not exists (select from public.deletion_requests where user_id = uid)
      and not exists (select from public.plaza_hidden_posts h where h.user_id = uid and h.post_id = p.id)
  ) then raise exception 'POST_NOT_FOUND'; end if;
  if cardinality(p_comments) > 0 then
    update public.plaza_comments set activity_read_at = statement_timestamp()
    where post_id = p_post and id = any(p_comments) and author_id <> uid and activity_read_at is null;
  end if;
  if cardinality(p_likes) > 0 then
    update public.plaza_post_likes set activity_read_at = statement_timestamp()
    where post_id = p_post and event_id = any(p_likes) and user_id <> uid and activity_read_at is null;
  end if;
end $$;

-- Serialize reporters on the subject post, never a global gate. Count in a
-- separate statement after lock acquisition so earlier commits are visible.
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
  perform private.assert_account_writable(uid);
  perform 1 from public.plaza_posts where id = p_post_id for no key update;
  if not found then
    return jsonb_build_object('reported', false, 'autoHidden', false);
  end if;

  insert into public.plaza_reports(post_id, reporter_id, reason)
  values (p_post_id, uid, cleaned_reason)
  on conflict (post_id, reporter_id) do nothing;

  insert into public.plaza_hidden_posts(user_id, post_id)
  values (uid, p_post_id)
  on conflict do nothing;

  select count(*) into report_count from (
    select 1 from public.plaza_reports where post_id = p_post_id limit 3
  ) as first_reports;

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

-- Lock once before evaluating visibility. This also serializes toggles by the
-- same user with moderation changes. 092 owns both counters.
create function private.lock_visible_plaza_post(p_post uuid, uid uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare author uuid;
begin
  perform private.assert_account_writable(uid);
  select author_id into author from public.plaza_posts
  where id = p_post and moderation_status = 'active' for no key update;
  if not found or exists (select from public.deletion_requests where user_id in (uid, author))
    or exists (select from public.plaza_hidden_posts where user_id = uid and post_id = p_post)
  then raise exception 'POST_NOT_FOUND'; end if;
end $$;
revoke all on function private.lock_visible_plaza_post(uuid, uuid) from public,anon,authenticated,service_role;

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
  perform private.lock_visible_plaza_post(p_post_id, uid);

  delete from public.plaza_post_likes
  where post_id = p_post_id and user_id = uid;
  existed := found;

  if not existed then
    insert into public.plaza_post_likes(post_id, user_id)
    values (p_post_id, uid)
    on conflict do nothing;
  end if;

  select like_total into cnt from public.plaza_posts where id = p_post_id;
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
  perform private.lock_visible_plaza_post(p_post_id, uid);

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
  perform private.assert_account_writable(uid);
  perform 1 from public.plaza_posts where id = p_post_id for no key update;
  if not found then
    return;
  end if;
  insert into public.plaza_hidden_posts(user_id, post_id)
  values (uid, p_post_id)
  on conflict do nothing;
end;
$$;

-- Load history only inside the selected tab. A very late reply belongs at the
-- top of the activity list even when its bottle was thrown many pages ago.
create index drift_unread_echo on public.drift_bottles(sender_id, replied_at desc, id desc)
  where status = 'replied' and echo_read_at is null and reply_body is not null;
create index drift_thrown_events on public.drift_bottles(sender_id, (coalesce(replied_at, created_at)) desc, id desc);
create index drift_picked_events on public.drift_bottles(picker_id, (coalesce(replied_at, picked_at, created_at)) desc, id desc)
  where status in ('replied','expired');

create or replace function public.drift_get_state() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := clock_timestamp();
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  -- Entry pages do not create or lock user rows on routine reads.
  if exists (select from public.drift_bottles
      where picker_id = uid and status = 'pending' and deadline_at < now_ts) then
    perform private.reconcile_drift_user(uid, now_ts);
  end if;

  -- Count and preview must reflect the same snapshot even if another device
  -- acknowledges the latest echo or changes the pending pickup concurrently.
  return (
    select jsonb_build_object(
      'activeBottle', (
        select jsonb_build_object(
          'id', b.id, 'pickId', b.pick_id, 'mood', b.mood, 'body', b.body,
          'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
          'pickedAt', (extract(epoch from b.picked_at) * 1000)::bigint,
          'deadlineAt', (extract(epoch from b.deadline_at) * 1000)::bigint,
          'status', b.status, 'alias', b.sender_alias
        )
        from public.drift_bottles b
        where b.picker_id = uid and b.status = 'pending' and b.deadline_at > clock_timestamp()
        order by b.picked_at desc limit 1
      ),
      'unreadEchoCount', (
        select count(*) from public.drift_bottles
        where sender_id = uid and status = 'replied' and echo_read_at is null and reply_body is not null
      ),
      'latestEcho', (
        select jsonb_build_object('id', id, 'body', reply_body)
        from public.drift_bottles
        where sender_id = uid and status = 'replied' and echo_read_at is null and reply_body is not null
        order by replied_at desc, id desc limit 1
      ),
      'lastPickDate', st.last_pick_date, 'todayKey', private.shanghai_today(now_ts),
      'cooldownUntil', case when st.cooldown_until > now_ts then (extract(epoch from st.cooldown_until) * 1000)::bigint end
    )
    from (values (uid)) viewer(id)
    left join public.drift_user_state st on st.user_id = viewer.id
  );
end $$;
drop function private.drift_state_with_history();

drop function public.drift_list_history(text,integer,integer);
create function public.drift_list_history(p_kind text, p_before timestamptz, p_id uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
set plan_cache_mode = force_custom_plan as $$
declare uid uuid := auth.uid(); result jsonb;
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  if (p_before is null) <> (p_id is null) then raise exception 'INVALID_CURSOR'; end if;
  if p_kind = 'picked' then
    with page as materialized (
      select *, coalesce(replied_at, picked_at, created_at) as event_at
      from public.drift_bottles where picker_id = uid and status in ('replied', 'expired')
        and (p_before is null or (coalesce(replied_at, picked_at, created_at), id) < (p_before, p_id))
      order by event_at desc, id desc limit 21
    )
    select coalesce(jsonb_agg(jsonb_build_object(
          'cursorAt', b.event_at,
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
        ) order by b.event_at desc, b.id desc), '[]'::jsonb) into result from page b;
  elsif p_kind = 'thrown' then
    with page as materialized (
      select *, coalesce(replied_at, created_at) as event_at
      from public.drift_bottles where sender_id = uid
        and (p_before is null or (coalesce(replied_at, created_at), id) < (p_before, p_id))
      order by event_at desc, id desc limit 21
    )
    select coalesce(jsonb_agg(jsonb_build_object(
          'cursorAt', b.event_at,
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
            ) end
        ) order by b.event_at desc, b.id desc), '[]'::jsonb) into result from page b;
  else
    raise exception 'INVALID_KIND';
  end if;
  return result;
end $$;

drop function public.drift_mark_echo_read(uuid);
create function public.drift_mark_echo_read(p_ids uuid[]) returns void
language plpgsql security definer set search_path = '' as $$
declare uid uuid := private.check_request_identity();
begin
  update public.drift_bottles set echo_read_at = statement_timestamp()
  where sender_id = uid and id = any(p_ids) and status = 'replied'
    and echo_read_at is null and reply_body is not null;
end $$;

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
  now_ts timestamptz;
  today_d date;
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

  st := private.reconcile_drift_user(uid, clock_timestamp());
  now_ts := clock_timestamp();
  today_d := private.shanghai_today(now_ts);
  if st.cooldown_until is not null and st.cooldown_until > now_ts then
    raise exception 'COOLDOWN_ACTIVE';
  end if;

  select count(*)::int into thrown_today
  from public.drift_bottles
  where sender_id = uid
    and created_at >= (today_d::timestamp at time zone 'Asia/Shanghai')
    and created_at < ((today_d + 1)::timestamp at time zone 'Asia/Shanghai');
  if thrown_today >= 5 then
    raise exception 'DAILY_THROW_LIMIT';
  end if;

  insert into public.drift_bottles(sender_id, sender_alias, mood, body, status, created_at)
  values (uid, private.random_drift_alias(), p_mood, cleaned, 'floating', now_ts)
  returning * into b;

  return jsonb_build_object(
    'id', b.id,
    'mood', b.mood,
    'body', b.body,
    'createdAt', (extract(epoch from b.created_at) * 1000)::bigint
  );
end;
$$;

revoke all on function public.plaza_mark_activity_read(uuid,uuid[],uuid[]),
  public.drift_list_history(text,timestamptz,uuid), public.drift_mark_echo_read(uuid[])
  from public,anon,authenticated,service_role;
grant execute on function public.plaza_mark_activity_read(uuid,uuid[],uuid[]),
  public.drift_list_history(text,timestamptz,uuid), public.drift_mark_echo_read(uuid[]) to authenticated;

notify pgrst, 'reload schema';
commit;
