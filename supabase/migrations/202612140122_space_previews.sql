-- Build badges from the requested active memberships once, not by invoking
-- a summary and re-evaluating membership policies for every child row.
begin;
set local lock_timeout = '5s';

-- Called only by the three fixed-shape wrappers below. Their owner can read
-- through RLS, so every aggregate must start with the same authorized set.
create function private.space_badges(p_ids uuid[], p_list boolean)
returns table(id uuid, viewer uuid, companion boolean, badge jsonb)
language sql stable security invoker set search_path='' as $$
  with allowed as materialized (
    select r.id, m.user_id viewer, r.is_companion
    from public.relationship_members m
    join public.relationships r on r.id=m.relationship_id
    where m.user_id=(select auth.uid()) and r.status='active' and r.id=any(p_ids)
  ), people as (
    select s.id, count(*) members,
      max(coalesce(p.avatar,0)) filter(where m.user_id<>s.viewer) as avatar
    from allowed s join public.relationship_members m on m.relationship_id=s.id
    left join public.profiles p on p.id=m.user_id and m.user_id<>s.viewer
    group by s.id
  ), received as (
    select s.id, count(*) n
    from allowed s join public.relationship_wish_cards c on c.relationship_id=s.id
      and c.recipient_id=s.viewer and c.status='sent' and c.kind='invitation'
    group by s.id
  ), pending as (
    -- This view already filters contributions and votes by auth.uid().
    select s.id, count(*) n
    from allowed s join public.negotiation_attention t on t.relationship_id=s.id
    group by s.id
  ), ongoing as (
    select s.id, count(*) n
    from allowed s join public.lightweight_agreements a on a.relationship_id=s.id
    where p_list and not (a.sender_done and a.recipient_done)
    group by s.id
  )
  select s.id, s.viewer, s.is_companion,
    jsonb_build_object('members',p.members,'peerAvatar',p.avatar,
      'alerts',coalesce(t.n,0),'received',coalesce(c.n,0))
    || case when p_list then jsonb_build_object('open',coalesce(a.n,0)) else '{}'::jsonb end
  from allowed s join people p using(id)
  left join received c using(id) left join pending t using(id) left join ongoing a using(id);
$$;
revoke all on function private.space_badges(uuid[],boolean) from public,anon,authenticated,service_role;

-- The list renders no private note counts or agreement titles.
create function public.space_card_list(p_ids uuid[]) returns jsonb
language sql stable security definer set search_path='' as $$
  select coalesce(jsonb_object_agg(s.id,s.badge),'{}')
  from private.space_badges(p_ids,true) s;
$$;

-- Keep the original signature and response for installed clients. Only
-- this compatibility path needs the old upcoming and emotionCount fields.
create or replace function public.space_cards(p_ids uuid[]) returns jsonb
language sql stable security definer set search_path='' as $$
  with spaces as materialized (select * from private.space_badges(p_ids,true)), notes as (
    select s.id, count(*) n from spaces s
    join public.private_notes n on n.relationship_id=s.id and n.owner_id=s.viewer
    group by s.id
  )
  select coalesce(jsonb_object_agg(s.id,s.badge || jsonb_build_object(
    'emotionCount',coalesce(notes.n,0),
    'upcoming',coalesce((
      select jsonb_agg(jsonb_build_object('id',a.id,'title',a.title) order by a.created_at desc,a.id desc)
      from (select id,title,created_at from public.lightweight_agreements
        where relationship_id=s.id and not (sender_done and recipient_done)
        order by created_at desc,id desc limit 3) a
    ),'[]'))),'{}')
  from spaces s left join notes using(id);
$$;

-- This single stable read keeps the preview, counters and revision on the
-- same snapshot. Match both the card RLS predicate and the full page cursor.
create function public.space_home(p_relationship uuid) returns jsonb
language sql stable security definer set search_path='' as $$
  select s.badge || jsonb_build_object(
    'emotionCount',(select count(*) from public.private_notes n
      where n.relationship_id=s.id and n.owner_id=s.viewer),
    'clock',public.agenda_clock(s.id)
  ) || preview.data
  from private.space_badges(array[p_relationship],false) s
  cross join lateral (
    with visible as not materialized (
      select a.id, a.title, a.card_id, a.created_at, 'card'::text origin, false done,
        case when c.sender_id=s.viewer then a.sender_done else a.recipient_done end mine,
        case when c.sender_id=s.viewer then a.recipient_done else a.sender_done end peer
      from public.lightweight_agreements a join public.relationship_wish_cards c
        on c.id=a.card_id and c.relationship_id=a.relationship_id
      where a.relationship_id=s.id and s.viewer in(c.sender_id,c.recipient_id)
        and not (a.sender_done and a.recipient_done)
    ), page as (
      select * from visible order by created_at desc,id desc limit 3
    )
    select jsonb_build_object(
      'items',coalesce(jsonb_agg(page order by created_at desc,id desc),'[]'),
      'open',case when s.companion then (select count(*) from visible) end
    ) data from page
  ) preview;
$$;

revoke all on function public.space_card_list(uuid[]), public.space_home(uuid), public.space_cards(uuid[])
  from public,anon,service_role;
grant execute on function public.space_card_list(uuid[]), public.space_home(uuid), public.space_cards(uuid[])
  to authenticated;
notify pgrst,'reload schema';
commit;
