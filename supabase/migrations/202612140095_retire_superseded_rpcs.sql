-- Retire obsolete API signatures after the switch to cursor-based reads.
-- No table data is changed. Keep the original migrations replayable.
begin;
set local lock_timeout='3s';

-- Validate only this archive entry. Keep the owner, consent, revision and
-- relationship checks in personal_portraits and the source projection below.
create or replace function public.get_memory_sources(p_id uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); m private.memory_units; result jsonb;
begin
 perform private.lock_ai_state();
 if uid is null or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 select * into m from private.memory_units where id=p_id;
 if not found then raise exception 'FORBIDDEN';end if;
 if m.scope_type='personal' then
  if m.owner_id is distinct from uid then raise exception 'FORBIDDEN';end if;
  if m.lifecycle_state='archived' then
   if (public.personal_portraits(true,null,null,p_id) #>> '{memories,0,id}') is distinct from p_id::text then
    raise exception 'STALE_CONTEXT';
   end if;
  elsif private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 elsif m.scope_type='shared' then
  if not private.is_member(m.relationship_id) or m.memory_type<>'pattern' then raise exception 'FORBIDDEN';end if;
  if private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 else raise exception 'FORBIDDEN';end if;

 select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'content',r.record->>'content','created_at',r.record->>'at') order by v.origin_at,s.source_id),'[]') into result
 from private.memory_sources s
 join private.source_revisions v on v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted
 cross join lateral (select private.extraction_record(s.source_table,s.source_id) as record) r
 where s.memory_id=p_id and private.memory_source_authorization(s.source_table,s.source_id)=m.authorization_snapshot
  and ((m.scope_type='personal' and s.source_table in ('personal_items','private_notes') and v.owner_id=uid)
    or (m.scope_type='shared' and s.source_table in ('relationship_wish_cards','lightweight_agreements','proposals') and v.relationship_id=m.relationship_id))
  and r.record->>'content' is not null;
 return result;
end $$;

-- Newly created posts use the same fields and timestamp precision as the latest feed.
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
    'cursorAt', row_post.created_at,
    'score', 0
  );
end;
$$;

-- Intentionally no CASCADE. Unexpected dependencies must stop this migration.
drop function public.get_archived_personal_memories();
drop function public.plaza_list_posts(integer,boolean,text,integer);
drop function public.chat_threads_overview(uuid);
drop function public.list_confirmed_memories_for_vectors(integer,integer,uuid);
drop function public.chat_context_history(uuid,uuid);
drop function public.publish_relationship_advice(uuid,uuid,uuid,text,text,timestamptz);

notify pgrst, 'reload schema';
commit;
