-- 080: Optional peer visibility for negotiation briefs ("允许对方查看我的想法原文")
-- Design invariants:
-- 1. Existing negotiations stay strictly private by default (`share_with_peer = false`).
-- 2. Table RLS on `negotiation_contributions` stays caller-only so unsubmitted `private_draft`
--    can NEVER leak through direct PostgREST queries.
-- 3. Peer reading goes exclusively through `public.get_peer_shared_brief`, which requires:
--    - active membership in the negotiation's relationship,
--    - peer row has `share_with_peer = true`, AND
--    - peer row has been formally submitted (`approved_at IS NOT NULL AND revoked_at IS NULL`).

alter table public.negotiation_contributions
  add column if not exists share_with_peer boolean not null default false;

create or replace function public.set_negotiation_share_brief(
  p_negotiation_id uuid,
  p_share boolean
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_rel uuid;
  v_share boolean := coalesce(p_share, false);
begin
  if v_uid is null then
    raise exception 'FORBIDDEN';
  end if;

  select n.relationship_id
    into v_rel
    from public.negotiations n
   where n.id = p_negotiation_id;

  if v_rel is null or not private.is_member(v_rel) then
    raise exception 'FORBIDDEN';
  end if;

  insert into public.negotiation_contributions (
    negotiation_id,
    user_id,
    private_draft,
    share_with_peer
  )
  values (
    p_negotiation_id,
    v_uid,
    '',
    v_share
  )
  on conflict (negotiation_id, user_id)
  do update set share_with_peer = excluded.share_with_peer;

  return jsonb_build_object(
    'negotiationId', p_negotiation_id,
    'shareWithPeer', v_share
  );
end;
$$;

create or replace function public.get_peer_shared_brief(
  p_negotiation_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_rel uuid;
  v_ver integer;
  v_peer_id uuid;
  v_peer_name text;
  v_peer_share boolean := false;
  v_peer_submitted boolean := false;
  v_peer_brief text := null;
  v_latest_ver_brief text := null;
begin
  if v_uid is null then
    raise exception 'FORBIDDEN';
  end if;

  select n.relationship_id, n.current_version
    into v_rel, v_ver
    from public.negotiations n
   where n.id = p_negotiation_id;

  if v_rel is null or not private.is_member(v_rel) then
    raise exception 'FORBIDDEN';
  end if;

  select rm.user_id, coalesce(nullif(trim(p.display_name), ''), '对方')
    into v_peer_id, v_peer_name
    from public.relationship_members rm
    left join public.profiles p on p.id = rm.user_id
   where rm.relationship_id = v_rel
     and rm.user_id <> v_uid
   limit 1;

  if v_peer_id is null then
    return jsonb_build_object(
      'peerName', '对方',
      'hasSubmitted', false,
      'shared', false,
      'brief', null
    );
  end if;

  select
    coalesce(nc.share_with_peer, false),
    (nc.approved_at is not null and nc.revoked_at is null),
    coalesce(nullif(nc.approved_brief, ''), nullif(nc.private_draft, ''))
    into v_peer_share, v_peer_submitted, v_peer_brief
    from public.negotiation_contributions nc
   where nc.negotiation_id = p_negotiation_id
     and nc.user_id = v_peer_id;

  if not found then
    return jsonb_build_object(
      'peerName', v_peer_name,
      'hasSubmitted', false,
      'shared', false,
      'brief', null
    );
  end if;

  if v_peer_share and v_peer_submitted then
    select cv.brief
      into v_latest_ver_brief
      from public.contribution_versions cv
     where cv.negotiation_id = p_negotiation_id
       and cv.user_id = v_peer_id
     order by cv.version desc, cv.created_at desc
     limit 1;

    return jsonb_build_object(
      'peerName', v_peer_name,
      'hasSubmitted', true,
      'shared', true,
      'brief', coalesce(nullif(v_latest_ver_brief, ''), v_peer_brief)
    );
  end if;

  return jsonb_build_object(
    'peerName', v_peer_name,
    'hasSubmitted', v_peer_submitted,
    'shared', false,
    'brief', null
  );
end;
$$;

revoke all on function public.set_negotiation_share_brief(uuid, boolean) from public, anon;
grant execute on function public.set_negotiation_share_brief(uuid, boolean) to authenticated;

revoke all on function public.get_peer_shared_brief(uuid) from public, anon;
grant execute on function public.get_peer_shared_brief(uuid) to authenticated;
