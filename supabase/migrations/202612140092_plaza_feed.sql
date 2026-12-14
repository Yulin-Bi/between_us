-- Backfill and attach counters in one transaction so no committed reaction is lost.
begin;
set local lock_timeout='3s';
lock table public.plaza_comments,public.plaza_post_likes in share row exclusive mode;
alter table public.plaza_posts
 add column like_total integer not null default 0 check (like_total>=0),
 add column comment_total integer not null default 0 check (comment_total>=0);

update public.plaza_posts p set
 like_total=(select count(*) from public.plaza_post_likes l where l.post_id=p.id),
 comment_total=(select count(*) from public.plaza_comments c where c.post_id=p.id);
create index plaza_hot_cursor on public.plaza_posts
 ((like_total*2+comment_total*3) desc,created_at desc,id desc) where moderation_status='active';
create index plaza_comment_cursor on public.plaza_comments(post_id,created_at desc,id desc);
drop index if exists public.plaza_comments_post_idx;

create function private.count_plaza_reaction() returns trigger
language plpgsql security definer set search_path='' as $$
declare is_like boolean:=tg_table_name='plaza_post_likes';
begin
 if tg_op in ('DELETE','UPDATE') then
   update public.plaza_posts set like_total=like_total-is_like::int,
     comment_total=comment_total-(not is_like)::int where id=old.post_id;
 end if;
 if tg_op in ('INSERT','UPDATE') then
   update public.plaza_posts set like_total=like_total+is_like::int,
     comment_total=comment_total+(not is_like)::int where id=new.post_id;
 end if;
 return null;
end $$;
revoke all on function private.count_plaza_reaction() from public,anon,authenticated,service_role;
create trigger plaza_like_count after insert or delete or update of post_id on public.plaza_post_likes
 for each row execute function private.count_plaza_reaction();
create trigger plaza_comment_count after insert or delete or update of post_id on public.plaza_comments
 for each row execute function private.count_plaza_reaction();

-- Plan the two orders separately even after repeated calls on pooled connections.
create function public.plaza_feed(p_only_mine boolean, p_sort text, p_before timestamptz, p_id uuid, p_score integer)
returns jsonb language plpgsql stable security definer set search_path='' set plan_cache_mode=force_custom_plan as $$
declare uid uuid:=auth.uid(); hot boolean:=coalesce(p_sort='hot',false); result jsonb;
begin
 if uid is null then raise exception 'UNAUTHORIZED';end if;
 with page as materialized (
  select p.*,case when hot then (p.like_total*2+p.comment_total*3) else 0 end as score
  from public.plaza_posts p where p.moderation_status='active'
   and (case when p_only_mine then p.author_id=uid else not exists(
         select from public.plaza_hidden_posts h where h.user_id=uid and h.post_id=p.id) end)
   and not exists(select from public.deletion_requests d where d.user_id=p.author_id)
   and (p_before is null or case when hot
        then (p.like_total*2+p.comment_total*3,p.created_at,p.id)<(p_score,p_before,p_id)
        else (p.created_at,p.id)<(p_before,p_id) end)
  order by score desc,p.created_at desc,p.id desc limit 20
 )
 select coalesce(jsonb_agg(jsonb_build_object(
   'id',p.id,'authorId',case when p.author_id=uid then 'me' when p.anonymous then 'anon' else p.author_id::text end,
   'authorName',case when p.anonymous then '匿名旅人' else coalesce(nullif(trim(pr.display_name),''),'知间朋友') end,
   'authorAvatar',case when p.anonymous then -1 else coalesce(pr.avatar,0) end,
   'anonymous',p.anonymous,'body',p.body,'createdAt',(extract(epoch from p.created_at)*1000)::bigint,
   'likes',p.like_total,'commentCount',p.comment_total,
   'likedByMe',exists(select from public.plaza_post_likes l where l.post_id=p.id and l.user_id=uid),
   'cursorAt',p.created_at,'score',p.score
 ) order by p.score desc,p.created_at desc,p.id desc),'[]') into result
 from page p left join public.profiles pr on pr.id=p.author_id;
 return result;
end $$;

create function public.plaza_comment_page(p_post uuid,p_before timestamptz,p_id uuid)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); result jsonb;
begin
 if uid is null then raise exception 'UNAUTHORIZED';end if;
 if not exists(
  select from public.plaza_posts p where p.id=p_post and p.moderation_status='active'
   and not exists(select from public.deletion_requests d where d.user_id=p.author_id)
   and not exists(select from public.plaza_hidden_posts h where h.user_id=uid and h.post_id=p.id)
 ) then raise exception 'POST_NOT_FOUND';end if;
 with page as materialized (
   select pc.* from public.plaza_comments pc where pc.post_id=p_post
    and (p_before is null or (pc.created_at,pc.id)<(p_before,p_id))
   order by pc.created_at desc,pc.id desc limit 20
 )
 select coalesce(jsonb_agg(jsonb_build_object(
   'id',c.id,'authorId',case when c.author_id=uid then 'me' when c.anonymous then 'anon' else c.author_id::text end,
   'authorName',case when c.anonymous then '匿名旅人' else coalesce(nullif(trim(pr.display_name),''),'知间朋友') end,
   'authorAvatar',case when c.anonymous then -1 else coalesce(pr.avatar,0) end,
   'anonymous',c.anonymous,'body',c.body,'createdAt',(extract(epoch from c.created_at)*1000)::bigint,
   'cursorAt',c.created_at
 ) order by c.created_at desc,c.id desc),'[]') into result
 from page c left join public.profiles pr on pr.id=c.author_id;
 return result;
end $$;
revoke all on function public.plaza_feed(boolean,text,timestamptz,uuid,int),public.plaza_comment_page(uuid,timestamptz,uuid)
 from public,anon,service_role;
grant execute on function public.plaza_feed(boolean,text,timestamptz,uuid,int),public.plaza_comment_page(uuid,timestamptz,uuid)
 to authenticated;
notify pgrst,'reload schema';
commit;
