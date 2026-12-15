-- Keep the one-minute posting and comment limits atomic across concurrent requests.
begin;
set local lock_timeout = '3s';

-- The leading column also serves the existing author lookups.
create index if not exists plaza_comments_author_recent on public.plaza_comments(author_id, created_at desc);
drop index if exists public.idx_plaza_comments_author;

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

  -- Check the per-author limit in a new statement after preceding commits.
  -- Separate post and comment budgets. Acquire this before any target post lock.
  perform private.assert_account_writable(uid);
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 14001));
  select count(*)::int into recent_count from (
    select 1 from public.plaza_posts
    where author_id = uid and created_at > now() - interval '60 seconds'
    limit 2
  ) recent;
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
    'cursorAt', row_post.created_at,
    'score', 0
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

  -- Check the per-author limit in a new statement after preceding commits.
  -- Separate post and comment budgets. Acquire this before any target post lock.
  perform private.assert_account_writable(uid);
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 14002));
  select count(*)::int into recent_count from (
    select 1 from public.plaza_comments
    where author_id = uid and created_at > now() - interval '60 seconds'
    limit 5
  ) recent;
  -- Recheck visibility before exposing rate errors, outside the scan.
  perform private.lock_visible_plaza_post(p_post_id, uid);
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

commit;
