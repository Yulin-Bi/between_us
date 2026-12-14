-- 128. Read through the same user RLS policies as the individual REST queries.
-- Keep space_card_list, direct table reads and their existing grants intact.
begin;
set local lock_timeout = '5s';

create or replace function public.space_directory() returns jsonb
language plpgsql stable security invoker set search_path = '' as $$
begin
  return (
    with visible as (
      select r.id,r.name,r.type,r.is_companion,r.pairing_locked,r.created_at
      from public.relationship_members m join public.relationships r on r.id=m.relationship_id
      where m.user_id=(select auth.uid()) and r.status='active'
    )
    select jsonb_build_object(
      'spaces',coalesce(jsonb_agg(to_jsonb(v)-'created_at'
        order by v.is_companion desc,v.created_at,v.id),'[]'),
      'cards',public.space_card_list(array_agg(v.id))
    ) from visible v
  );
end $$;

-- A member without a visible profile still has a generic label in the UI.
create or replace function public.space_member_profiles(p_relationship uuid)
returns table(user_id uuid, display_name text, avatar integer)
language sql stable security invoker set search_path = '' as $$
  select m.user_id,p.display_name,p.avatar
  from public.relationship_members m left join public.profiles p on p.id=m.user_id
  where m.relationship_id=p_relationship
  order by m.joined_at,m.user_id
$$;

-- The inbox counter is independent of the chosen tab and day. Only the
-- first page needs it. All pages include one extra row for the next cursor.
create or replace function public.wish_card_page(
  p_relationship uuid, p_filter text default 'all',
  p_start timestamptz default null, p_end timestamptz default null,
  p_before_at timestamptz default null, p_before_id uuid default null
) returns jsonb
language plpgsql stable security invoker set search_path = '' as $$
declare
  viewer uuid := auth.uid();
begin
  if p_filter is null or p_filter not in ('received','sent','all')
    or (p_start is null) <> (p_end is null) or p_start >= p_end
    or (p_before_at is null) <> (p_before_id is null)
  then raise exception 'INVALID_CARD_PAGE' using errcode='22023'; end if;
  return (
    with page as (
      select c.id,c.relationship_id,c.sender_id,c.recipient_id,c.public_content,c.revision,
        c.status,c.kind,c.created_at,c.updated_at,c.adjustment_round
      from public.relationship_wish_cards c
      where c.relationship_id=p_relationship
        and (p_filter='all' or (p_filter='sent' and c.sender_id=viewer)
          or (p_filter='received' and c.recipient_id=viewer))
        and (p_start is null or (c.created_at>=p_start and c.created_at<p_end))
        and (p_before_at is null or (c.created_at,c.id)<(p_before_at,p_before_id))
      order by c.created_at desc,c.id desc limit 16
    )
    select jsonb_build_object(
      'items',coalesce(jsonb_agg(page order by page.created_at desc,page.id desc),'[]'),
      'waiting',case when p_before_at is null then (
        select count(*) from public.relationship_wish_cards w
        where w.relationship_id=p_relationship and w.recipient_id=viewer
          and w.status='sent' and w.kind<>'message'
      ) end
    ) from page
  );
end $$;

revoke all on function public.space_directory(), public.space_member_profiles(uuid),
  public.wish_card_page(uuid,text,timestamptz,timestamptz,timestamptz,uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.space_directory(), public.space_member_profiles(uuid),
  public.wish_card_page(uuid,text,timestamptz,timestamptz,timestamptz,uuid)
  to authenticated;
notify pgrst,'reload schema';
commit;
