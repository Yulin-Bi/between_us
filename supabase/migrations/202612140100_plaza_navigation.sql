-- The existing account watermark remains the baseline for activity already read.
-- New acknowledgements cover only one owned, visible post up to the time it was opened.
begin;
set local lock_timeout = '3s';

alter table public.plaza_posts add column activity_read_through timestamptz;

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
      where c.author_id <> uid and c.created_at > p.seen
    union all
    select p.id, l.created_at, false from mine p
      join public.plaza_post_likes l on l.post_id = p.id
      where l.user_id <> uid and l.created_at > p.seen
  )
  select jsonb_build_object(
    'unreadComments', count(*) filter (where is_comment),
    'unreadLikes', count(*) filter (where not is_comment),
    'totalUnread', count(*),
    'latestPostId', (select id from events order by created_at desc, id desc limit 1)
  ) into result from events;
  return result;
end $$;

create function public.plaza_activity_post(p_post uuid) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  result jsonb;
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  select jsonb_build_object(
    'through', statement_timestamp(),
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

drop function public.plaza_mark_activity_read();
create function public.plaza_mark_activity_read(p_post uuid, p_through timestamptz) returns void
language plpgsql security definer set search_path = '' as $$
declare uid uuid := auth.uid();
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  if p_through is null or p_through > statement_timestamp() then raise exception 'INVALID_TIMESTAMP'; end if;
  update public.plaza_posts p
     set activity_read_through = greatest(p.activity_read_through, p_through)
   where p.id = p_post and p.author_id = uid and p.moderation_status = 'active'
     and not exists (select from public.deletion_requests where user_id = uid)
     and not exists (select from public.plaza_hidden_posts h where h.user_id = uid and h.post_id = p.id);
  if not found then raise exception 'POST_NOT_FOUND'; end if;
end $$;

revoke all on function public.plaza_activity_post(uuid), public.plaza_mark_activity_read(uuid, timestamptz)
  from public, anon, service_role;
grant execute on function public.plaza_activity_post(uuid), public.plaza_mark_activity_read(uuid, timestamptz)
  to authenticated;
notify pgrst, 'reload schema';
commit;
