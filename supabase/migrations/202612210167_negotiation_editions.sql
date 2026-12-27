-- The mediator still receives only approved_brief. The optional earlier text
-- belongs to the owner's version history, never to a proposal or its snapshot.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- Neither table is published to Realtime. Existing SELECT policies restrict
-- both tables to their owner. Legacy rows have no known original.
alter table public.contribution_versions add column if not exists original_brief text
  check (length(original_brief) between 1 and 2000 and original_brief ~ '[^[:space:]]');
alter table public.negotiation_contributions add column if not exists share_original boolean
  not null default false check (not share_original or share_with_peer);

create or replace function private.advance_brief_revision() returns trigger
language plpgsql set search_path='' as $$
begin
  if (new.consent_version,new.private_draft,new.approved_brief,new.approved_at,new.revoked_at)
    is distinct from (old.consent_version,old.private_draft,old.approved_brief,old.approved_at,old.revoked_at)
    or new.approved_at is null or new.revoked_at is not null then
    new.share_with_peer := false;
  end if;
  if not new.share_with_peer then new.share_original := false; end if;
  new.brief_revision := gen_random_uuid();
  return new;
end $$;

-- A replacement, even with identical confirmed wording, never inherits an
-- earlier original. A draft has no approved pair of texts.
create or replace function private.record_contribution_version() returns trigger
language plpgsql security definer set search_path='' as $$
declare v integer;
begin
  select current_version into v from public.negotiations where id = new.negotiation_id;
  insert into public.contribution_versions(negotiation_id,user_id,version,brief)
    values(new.negotiation_id,new.user_id,v,new.private_draft)
    on conflict(negotiation_id,user_id,version) do update
      set brief=excluded.brief, original_brief=null, created_at=excluded.created_at;
  return new;
end $$;

create or replace function private.negotiation_action(action text,payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  nid uuid;
  uid uuid:=auth.uid();
  n public.negotiations;
  revision uuid;
  result jsonb;
  original text;
  sharing boolean;
  use_original boolean;
begin
  if action in ('create','start') and exists (
    select from public.relationships where id=(payload->>'relationshipId')::uuid and is_companion
  ) then raise exception 'FORBIDDEN'; end if;
  if action not in ('draft','approve') then
    result := private.negotiation_action_before_companion(action,payload);
    if action='vote' and payload->>'decision'='revise' then
      -- 019 retains the other member's submission without updating private_draft.
      -- Copy exactly that edition. advance_brief_revision has closed sharing.
      insert into public.contribution_versions(negotiation_id,user_id,version,brief,original_brief)
        select c.negotiation_id,c.user_id,c.consent_version,c.approved_brief,h.original_brief
        from public.negotiation_contributions c
        left join public.contribution_versions h on h.negotiation_id=c.negotiation_id
          and h.user_id=c.user_id and h.version=c.consent_version-1 and h.brief=c.approved_brief
        where c.negotiation_id=(payload->>'negotiationId')::uuid and c.user_id<>uid
          and c.consent_version=(payload->>'version')::int+1
          and c.approved_at is not null and c.revoked_at is null and c.approved_brief is not null;
    end if;
    return result;
  end if;
  perform private.lock_ai_state();
  nid := (payload->>'negotiationId')::uuid;
  select * into n from public.negotiations where id=nid for update;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  if n.expires_at<=clock_timestamp() then raise exception 'CONFLICT'; end if;
  select brief_revision into revision from public.negotiation_contributions
    where negotiation_id=nid and user_id=uid;
  if revision is distinct from (payload->>'briefRevision')::uuid then
    raise exception 'CONFLICT';
  end if;
  if action='approve' then
    original := payload->>'originalBrief';
    if (original is not null and (jsonb_typeof(payload->'originalBrief')<>'string'
      or length(original)>2000 or original !~ '[^[:space:]]'))
      or jsonb_typeof(payload->'shareOriginal') not in ('boolean','null')
      or jsonb_typeof(payload->'shareWithPeer') not in ('boolean','null') then
      raise exception 'INVALID_INPUT';
    end if;
    sharing := coalesce(payload->'shareWithPeer'='true'::jsonb,false);
    use_original := sharing and coalesce(payload->'shareOriginal'='true'::jsonb,false);
    if use_original and original is null then raise exception 'INVALID_INPUT'; end if;
  end if;

  result := private.negotiation_action_before_companion(action,payload-'originalBrief'-'shareOriginal');
  if action='approve' then
    if original is not null then
      update public.contribution_versions set original_brief=original
        where negotiation_id=nid and user_id=uid and version=n.current_version
          and brief=payload->>'brief';
      if not found then raise exception 'CONFLICT'; end if;
    end if;
    -- Explicitly clear any old selection on a private reapproval, even if
    -- transaction timestamps and the approved text happen to be unchanged.
    update public.negotiation_contributions set share_with_peer=sharing, share_original=use_original
      where negotiation_id=nid and user_id=uid and consent_version=n.current_version
        and approved_at is not null and revoked_at is null and approved_brief=payload->>'brief'
        and (share_with_peer,share_original) is distinct from (sharing,use_original);
  end if;
  return result;
end $$;

create function public.set_negotiation_share_version(
  p_negotiation_id uuid,p_kind text,p_version integer,p_revision uuid
) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id=p_negotiation_id for update;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  if n.current_version is distinct from p_version or p_kind is null
    or p_kind not in ('private','confirmed','original')
    or (p_kind<>'private' and (n.status not in ('COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED')
      or n.expires_at<=clock_timestamp() or
      not exists(select from public.relationship_members where relationship_id=n.relationship_id and user_id<>uid))) then
    raise exception 'CONFLICT';
  end if;
  update public.negotiation_contributions c
    set share_with_peer=p_kind<>'private', share_original=p_kind='original'
    where c.negotiation_id=n.id and c.user_id=uid and c.brief_revision=p_revision
      and c.consent_version=p_version and c.approved_at is not null and c.revoked_at is null
      and nullif(c.approved_brief,'') is not null
      and (p_kind<>'original' or exists(
        select from public.contribution_versions h where h.negotiation_id=n.id and h.user_id=uid
          and h.version=p_version and h.brief=c.approved_brief and h.original_brief is not null));
  if not found then raise exception 'CONFLICT'; end if;
  update public.negotiations set activity_revision=activity_revision+1 where id=n.id;
  return jsonb_build_object('negotiationId',n.id,'shareWithPeer',p_kind<>'private','shareOriginal',p_kind='original');
end $$;
revoke all on function public.set_negotiation_share_version(uuid,text,integer,uuid) from public,anon,service_role;
grant execute on function public.set_negotiation_share_version(uuid,text,integer,uuid) to authenticated;

-- Old clients can close either selection, but can open only the exact
-- confirmed text they can preview. Preserve the original response shape.
create or replace function public.set_negotiation_share_brief(
  p_negotiation_id uuid,p_share boolean,p_version int,p_revision uuid
) returns jsonb language sql security definer set search_path='' as $$
  select public.set_negotiation_share_version(p_negotiation_id,
    case p_share when true then 'confirmed' when false then 'private' end,p_version,p_revision) - 'shareOriginal'
$$;

create or replace function public.get_peer_shared_brief(p_negotiation_id uuid)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations; peer_name text; submitted boolean; shared_text text;
begin
  select * into n from public.negotiations where id=p_negotiation_id;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  -- Never fall back to a different text when an original is missing.
  select nullif(trim(p.display_name),''), c.user_id is not null,
         case when c.share_with_peer and c.share_original then h.original_brief
              when c.share_with_peer then c.approved_brief end
    into peer_name,submitted,shared_text
    from public.relationship_members m
    left join public.profiles p on p.id=m.user_id
    left join public.negotiation_contributions c on c.user_id=m.user_id and c.negotiation_id=n.id
      and c.consent_version=n.current_version and c.approved_at is not null and c.revoked_at is null
      and nullif(c.approved_brief,'') is not null
      and n.status in ('COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED')
      and n.expires_at>clock_timestamp()
    left join public.contribution_versions h on c.share_with_peer and c.share_original
      and h.negotiation_id=n.id and h.user_id=c.user_id and h.version=n.current_version
      and h.brief=c.approved_brief
    where m.relationship_id=n.relationship_id and m.user_id<>uid;
  return jsonb_build_object('peerName',coalesce(peer_name,'对方'),
    'hasSubmitted',coalesce(submitted,false),'shared',shared_text is not null,'brief',shared_text);
end $$;

-- 104 still reconciles state and projects its fresh token in one snapshot.
-- This stable private query adds both texts only to the caller's history.
create or replace function private.negotiation_detail_084(p_negotiation_id uuid)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
  select * into n from public.negotiations where id=p_negotiation_id;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  return jsonb_build_object(
    'n',jsonb_build_object('id',n.id,'relationship_id',n.relationship_id,'created_by',n.created_by,
      'topic',n.topic,'status',n.status,'current_version',n.current_version),
    'c',(
      select jsonb_build_object('private_draft',c.private_draft,'approved_at',c.approved_at,
        'revoked_at',c.revoked_at,'consent_version',c.consent_version,'share_with_peer',c.share_with_peer,
        'share_original',c.share_with_peer and c.share_original and n.expires_at>clock_timestamp()
          and n.status in ('COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED'))
      from public.negotiation_contributions c where c.negotiation_id=n.id and c.user_id=uid
    ),
    'contributionVersions',coalesce((
      select jsonb_agg(jsonb_build_object('version',h.version,'brief',h.brief,
        'original_brief',h.original_brief,'created_at',h.created_at) order by h.version)
      from public.contribution_versions h where h.negotiation_id=n.id and h.user_id=uid
    ),'[]'::jsonb),
    'proposals',coalesce((
      select jsonb_agg(jsonb_build_object('id',p.id,'version',p.version,'title',p.title,
        'description',p.description,'rationale_public',p.rationale_public,
        'tasks_json',p.tasks_json,'status',p.status) order by p.version)
      from public.proposals p where p.negotiation_id=n.id
    ),'[]'::jsonb),
    'votes',coalesce((
      select jsonb_agg(jsonb_build_object('proposal_id',v.proposal_id,'user_id',v.user_id,'decision',v.decision))
      from public.proposal_votes v join public.proposals p on p.id=v.proposal_id
      where p.negotiation_id=n.id
    ),'[]'::jsonb),
    'peerBrief',public.get_peer_shared_brief(n.id)
  );
end $$;

notify pgrst, 'reload schema';
commit;
