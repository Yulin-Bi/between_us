-- Sharing applies only to a submitted contribution and to the exact revision seen.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

alter table public.negotiation_contributions
  add column brief_revision uuid not null default gen_random_uuid();
-- A legacy switch did not identify the text to which consent was given.
update public.negotiation_contributions set share_with_peer=false where share_with_peer;
alter table public.negotiations add column activity_revision bigint not null default 0;

create function private.advance_brief_revision() returns trigger
language plpgsql set search_path='' as $$
begin
  if (new.consent_version,new.private_draft,new.approved_brief,new.approved_at,new.revoked_at)
    is distinct from (old.consent_version,old.private_draft,old.approved_brief,old.approved_at,old.revoked_at)
    or new.approved_at is null or new.revoked_at is not null then
    new.share_with_peer := false;
  end if;
  new.brief_revision := gen_random_uuid();
  return new;
end $$;
revoke all on function private.advance_brief_revision() from public,anon,authenticated,service_role;
create trigger advance_brief_revision before update on public.negotiation_contributions
  for each row execute function private.advance_brief_revision();

-- A sharing/vote notification does not change the proposal or its provenance.
drop trigger joint_negotiation_parent on public.negotiations;
create trigger joint_negotiation_parent after update on public.negotiations
  for each row when ((to_jsonb(old)-'activity_revision') is distinct from (to_jsonb(new)-'activity_revision'))
  execute function private.joint_parent_changed();

-- A draft switch is local to its editor. Apply it together with approval,
-- after checking that a different tab did not replace the submitted text.
create or replace function private.negotiation_action(action text,payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  nid uuid;
  uid uuid:=auth.uid();
  n public.negotiations;
  revision uuid;
  result jsonb;
begin
  if action in ('create','start') and exists (
    select from public.relationships where id=(payload->>'relationshipId')::uuid and is_companion
  ) then raise exception 'FORBIDDEN'; end if;
  if action not in ('draft','approve') then
    return private.negotiation_action_before_companion(action,payload);
  end if;
  perform private.lock_ai_state();
  nid := (payload->>'negotiationId')::uuid;
  select * into n from public.negotiations where id=nid for update;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  -- Waiting for the write gate may span the entire remaining consent window.
  if n.expires_at<=clock_timestamp() then raise exception 'CONFLICT'; end if;
  select brief_revision into revision from public.negotiation_contributions
    where negotiation_id=nid and user_id=uid;
  if revision is distinct from (payload->>'briefRevision')::uuid then
    raise exception 'CONFLICT';
  end if;
  result := private.negotiation_action_before_companion(action,payload);
  if action='approve' and payload->'shareWithPeer'='true'::jsonb then
    update public.negotiation_contributions set share_with_peer=true
      where negotiation_id=nid and user_id=uid and consent_version=n.current_version
        and approved_at is not null and revoked_at is null and approved_brief=payload->>'brief';
    if not found then raise exception 'CONFLICT'; end if;
  end if;
  return result;
end $$;

drop function public.set_negotiation_share_brief(uuid,boolean);
create function public.set_negotiation_share_brief(
  p_negotiation_id uuid,p_share boolean,p_version int,p_revision uuid
) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id=p_negotiation_id for update;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  if n.current_version is distinct from p_version or p_share is null or
    (p_share and (n.status not in ('COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED')
      or n.expires_at<=clock_timestamp() or
      not exists(select from public.relationship_members where relationship_id=n.relationship_id and user_id<>uid))) then
    raise exception 'CONFLICT';
  end if;
  update public.negotiation_contributions set share_with_peer=p_share
    where negotiation_id=n.id and user_id=uid and brief_revision=p_revision
      and consent_version=p_version and approved_at is not null and revoked_at is null
      and nullif(approved_brief,'') is not null;
  if not found then raise exception 'CONFLICT'; end if;
  -- Notify members on the already-published parent, without publishing any private fields.
  update public.negotiations set activity_revision=activity_revision+1 where id=n.id;
  return jsonb_build_object('negotiationId',n.id,'shareWithPeer',p_share);
end $$;
revoke all on function public.set_negotiation_share_brief(uuid,boolean,int,uuid) from public,anon,service_role;
grant execute on function public.set_negotiation_share_brief(uuid,boolean,int,uuid) to authenticated;

create or replace function public.get_peer_shared_brief(p_negotiation_id uuid)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations; peer_name text; submitted boolean; shared_text text;
begin
  select * into n from public.negotiations where id=p_negotiation_id;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  select nullif(trim(p.display_name),''), c.user_id is not null,
         case when c.share_with_peer then c.approved_brief end
    into peer_name,submitted,shared_text
    from public.relationship_members m
    left join public.profiles p on p.id=m.user_id
    left join public.negotiation_contributions c on c.user_id=m.user_id and c.negotiation_id=n.id
      and c.consent_version=n.current_version and c.approved_at is not null and c.revoked_at is null
      and nullif(c.approved_brief,'') is not null
      and n.status in ('COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED')
      and n.expires_at>clock_timestamp()
    where m.relationship_id=n.relationship_id and m.user_id<>uid;
  return jsonb_build_object('peerName',coalesce(peer_name,'对方'),
    'hasSubmitted',coalesce(submitted,false),'shared',shared_text is not null,'brief',shared_text);
end $$;

-- Fetch the token and the owner projection in the same statement snapshot.
create or replace function public.get_negotiation_detail(p_negotiation_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare n public.negotiations; detail jsonb; revision uuid; attempts int; shareable boolean;
begin
  select * into n from public.negotiations where id=p_negotiation_id;
  if auth.uid() is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  if (n.expires_at<=clock_timestamp() and n.status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING'))
    or (n.status='GENERATING' and (n.generation_started_at is null or n.generation_started_at<=now()-interval '2 minutes')) then
    perform private.reconcile_negotiation(n.id);
  end if;
  select private.negotiation_detail_084(t.id),c.brief_revision,t.expires_at,
    (select count(*) from private.negotiation_charges q where q.negotiation_id=t.id and q.version=t.current_version)
  into detail,revision,n.expires_at,attempts
  from public.negotiations t left join public.negotiation_contributions c
    on c.negotiation_id=t.id and c.user_id=auth.uid()
  where t.id=p_negotiation_id;
  if detail is null then raise exception 'FORBIDDEN'; end if;
  shareable:=n.expires_at>clock_timestamp() and
    detail#>>'{n,status}' in ('COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED');
  if revision is not null then
    detail:=jsonb_set(detail,'{c,brief_revision}',to_jsonb(revision));
    if not shareable then detail:=jsonb_set(detail,'{c,share_with_peer}','false'); end if;
  end if;
  if not shareable then
    detail:=jsonb_set(detail,'{peerBrief}',(detail->'peerBrief') ||
      jsonb_build_object('hasSubmitted',false,'shared',false,'brief',null));
  end if;
  return jsonb_set(detail,'{n}',(detail->'n') || jsonb_build_object(
    'created_at',n.created_at,'expires_at',n.expires_at,
    'shareable',shareable,'retry_required',attempts>0,'attempt_count',attempts));
end $$;
notify pgrst,'reload schema';
commit;

