-- Flatten all 17 historical Matryoshka wrapper chains into clean single-layer
-- functions with identical semantics, lock ordering, and ACLs, and drop all
-- 37 intermediate *_pre_p0 / *_p0a / *_p0b / *_p1 / *_p2 / *_before_* / *_084 /
-- *_086 / *_168 / *_171 wrapper functions.
begin;
set local lock_timeout = '4s';
select private.lock_ai_state();

-- ============================================================================
-- 1. public.execute_account_deletion (flattened from 9 layers)
-- ============================================================================
create or replace function public.execute_account_deletion(p_user uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  req public.deletion_requests;
begin
  if p_user is null then
    raise exception 'DELETION_NOT_DUE';
  end if;

  perform private.lock_ai_state();
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_user::text, 96001));

  select * into req
  from public.deletion_requests
  where user_id = p_user
  for update;

  if not found then
    if exists (select from private.account_deletion_fences where user_id = p_user and completed) then
      return;
    end if;
    raise exception 'DELETION_NOT_DUE';
  end if;

  if req.status <> 'executing' and req.scheduled_at > now() then
    raise exception 'DELETION_NOT_DUE';
  end if;

  insert into private.account_deletion_fences(user_id)
  values (p_user)
  on conflict do nothing;

  perform private.seal_former_pairs(array(
    select r.id
    from public.relationships r
    join public.relationship_members m on m.relationship_id = r.id
    where m.user_id = p_user
      and r.status = 'active'
      and not r.is_companion
      and exists (
        select from public.relationship_members other
        where other.relationship_id = r.id and other.user_id <> p_user
      )
  ));

  perform private.clear_chat_memories(p_user);
  delete from private.chat_memory_settings where owner_id = p_user;

  update public.deletion_requests
  set status = 'executing'
  where user_id = p_user;

  -- Drop this owner's recovery records once before SET NULL cascades.
  delete from private.chat_requests where owner_id = p_user;

  -- Plaza & drift bottle cleanup
  delete from public.plaza_reports where reporter_id = p_user;
  delete from public.plaza_user_state where user_id = p_user;
  delete from public.plaza_hidden_posts where user_id = p_user;
  delete from public.plaza_post_likes where user_id = p_user;
  delete from public.plaza_comments where author_id = p_user;
  delete from public.plaza_posts where author_id = p_user;
  delete from public.drift_bottles where sender_id = p_user;
  update public.drift_bottles
  set status = 'floating',
      picker_id = null,
      picker_alias = null,
      picked_at = null,
      deadline_at = null
  where picker_id = p_user and status = 'pending';
  update public.drift_bottles
  set picker_id = null
  where picker_id = p_user and status <> 'pending';
  delete from public.drift_user_state where user_id = p_user;

  -- Companion playbooks, vectors, worker state, and companion spaces
  delete from private.ace_advice_playbooks
  where relationship_id in (
    select id from public.relationships where created_by = p_user and is_companion = true
  );

  if to_regclass('private.openjiuwen_memory_vectors') is not null then
    execute 'delete from private.openjiuwen_memory_vectors
             where user_id = $1
                or scope_id = $2
                or scope_id in (
                  select ''shared:'' || id::text
                  from public.relationships
                  where created_by = $3 and is_companion = true
                )'
      using p_user::text, 'personal:' || p_user::text, p_user;
  end if;

  delete from private.user_worker_state where user_id = p_user;
  delete from public.relationships where created_by = p_user and is_companion = true;

  -- Advice feedback / deliveries
  delete from public.advice_feedback where user_id = p_user;
  delete from private.advice_recipient_state where user_id = p_user;
  delete from private.advice_deliveries where owner_id = p_user or target_id = p_user;

  -- Cancel in-progress negotiations (keep already AGREED shared records), invalidate proposals, revoke briefs
  update public.negotiations
  set status = 'CANCELLED', current_version = current_version + 1, generation_id = null
  where status <> 'AGREED'
    and id in (select negotiation_id from public.negotiation_contributions where user_id = p_user);
  update public.proposals
  set status = 'invalidated'
  where negotiation_id in (select negotiation_id from public.negotiation_contributions where user_id = p_user)
    and negotiation_id in (select id from public.negotiations where status = 'CANCELLED');
  update public.negotiation_contributions
  set approved_brief = null, approved_at = null, revoked_at = now()
  where user_id = p_user and revoked_at is null;

  -- Personal business data
  delete from public.negotiation_contributions where user_id = p_user;
  delete from public.private_notes where owner_id = p_user;
  delete from public.agent_messages where owner_id = p_user;
  delete from public.agent_threads where owner_id = p_user;
  delete from public.personal_items where owner_id = p_user;
  delete from public.review_jobs where owner_id = p_user;
  delete from public.personal_reviews where owner_id = p_user;
  delete from public.ai_permissions where owner_id = p_user;
  delete from public.relationship_advice_settings where owner_id = p_user;
  delete from public.relationship_advice where source_user_id = p_user or target_user_id = p_user;
  delete from public.wish_card_replies where author_id = p_user;

  -- Leave all spaces; delete empty spaces with no remaining members; anonymize profile
  delete from public.relationship_members where user_id = p_user;
  delete from public.relationships r
  where not exists (select 1 from public.relationship_members m where m.relationship_id = r.id);
  update public.profiles set display_name = '已注销用户' where id = p_user;

  -- Contributions, advice jobs, memory ledger, profiles, snapshots, and charges
  delete from public.contribution_versions where user_id = p_user;
  delete from private.advice_jobs where owner_id = p_user or target_id = p_user;
  delete from private.advice_source_events where owner_id = p_user;

  delete from private.memory_units
  where owner_id = p_user or authorization_snapshot->'processing_epochs' ? p_user::text;
  delete from private.memory_consents where owner_id = p_user;
  delete from private.memory_suppressions where owner_id = p_user;
  delete from private.context_artifacts where owner_id = p_user;
  update private.memory_outbox
  set status = 'cancelled', lease_token = null, lease_until = null
  where authorization_snapshot->'processing_epochs' ? p_user::text
    and status in ('pending', 'running');

  delete from private.profile_entries where owner_id = p_user;
  delete from private.preference_state where owner_id = p_user;
  delete from private.memory_suppressions where owner_id = p_user;

  delete from private.chat_requests where owner_id = p_user;
  delete from private.memory_context_snapshots where owner_id = p_user;

  delete from private.negotiation_memory_snapshots
  where owner_id = p_user or processing_epochs ? p_user::text;
  delete from private.negotiation_charges where owner_id = p_user;
end;
$$;

revoke all on function public.execute_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;

-- ============================================================================
-- 2. private.memory_source_authorization (flattened from 6 layers)
-- ============================================================================
create or replace function private.memory_source_authorization(p_table text, p_source uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  s private.source_revisions;
  c private.memory_consents;
  parties uuid[];
  uid uuid;
  required_purpose text;
  scope text;
  refs jsonb := '[]';
  epochs jsonb := '{}';
  me bigint := 0;
  parent jsonb := '{}';
  grant_version bigint;
  res jsonb;
begin
  if p_table = 'agent_messages' then
    return private.chat_source_authorization(p_source);
  end if;

  if p_table = 'profile_entries' then
    select * into s
    from private.source_revisions
    where source_table = p_table and source_id = p_source and not deleted;
    if not found
      or not exists (select 1 from private.profile_entries where id = p_source and owner_id = s.owner_id)
      or exists (select 1 from public.deletion_requests where user_id = s.owner_id)
      or exists (select 1 from private.memory_suppressions where owner_id = s.owner_id and source_table = p_table and source_id = p_source)
    then
      return null;
    end if;
    select * into c
    from private.memory_consents
    where owner_id = s.owner_id and purpose = 'profile_memory' and relationship_id is null;
    if not found or not c.enabled or not ('profile_entries' = any(c.source_tables)) then
      return null;
    end if;
    return jsonb_build_object(
      'scope_type', 'personal',
      'owner_id', s.owner_id,
      'relationship_id', null,
      'membership_epoch', 0,
      'processing_epochs', jsonb_build_object(
        s.owner_id::text,
        coalesce((select epoch from private.processing_epochs where user_id = s.owner_id), 0)
      ),
      'consents', jsonb_build_array(jsonb_build_object('id', c.id, 'version', c.version)),
      'forget_epoch', s.forget_epoch
    );
  end if;

  if p_table in ('personal_items', 'private_notes') then
    select coalesce((mc.source_versions->>p_table)::bigint, mc.version)
    into grant_version
    from private.source_revisions sr
    join private.memory_consents mc
      on mc.owner_id = sr.owner_id and mc.relationship_id is null and mc.purpose = 'source_memory'
    where sr.source_table = p_table
      and sr.source_id = p_source
      and mc.enabled
      and p_table = any(mc.source_tables)
      and sr.origin_at >= coalesce((mc.source_since->>p_table)::timestamptz, mc.since_at);
    if not found then
      return null;
    end if;
  end if;

  if p_table = 'proposals'
    and exists (select 1 from private.context_artifacts where artifact_kind = 'proposal' and artifact_id = p_source)
    and (private.context_artifact_valid('proposal', p_source) is not true
         or private.proposal_snapshot_valid(p_source) is not true)
  then
    return null;
  end if;

  select * into s
  from private.source_revisions
  where source_table = p_table and source_id = p_source and not deleted;
  if not found then
    return null;
  end if;

  if s.relationship_id is not null then
    if not exists (select 1 from public.relationships where id = s.relationship_id and status = 'active') then
      return null;
    end if;
    select epoch into me from private.membership_epochs where relationship_id = s.relationship_id;
  end if;

  if p_table in ('relationship_wish_cards', 'lightweight_agreements', 'proposals') then
    scope := 'shared';
    required_purpose := 'space_memory';
    if (select count(*) from public.relationship_members where relationship_id = s.relationship_id) <> 2 then
      return null;
    end if;
    select array_agg(user_id order by user_id) into parties
    from public.relationship_members
    where relationship_id = s.relationship_id;

    if p_table = 'relationship_wish_cards' then
      if not exists (
        select 1 from public.relationship_wish_cards
        where id = p_source and status in ('sent', 'accepted', 'revise')
          and sender_id = any(parties) and recipient_id = any(parties)
      ) then
        return null;
      end if;
      if exists (
        select 1 from private.memory_suppressions x
        join public.lightweight_agreements ag on ag.id = x.source_id
        where x.source_table = 'lightweight_agreements'
          and ag.card_id = p_source
          and x.owner_id = any(parties)
      ) then
        return null;
      end if;
      parent := parent || jsonb_build_object(
        'alias_epoch',
        coalesce((
          select sum(v.forget_epoch)
          from private.source_revisions v
          join public.lightweight_agreements ag on ag.id = v.source_id
          where v.source_table = 'lightweight_agreements' and ag.card_id = p_source
        ), 0)
      );
    elsif p_table = 'lightweight_agreements' then
      select jsonb_build_object('parent_id', card.id, 'parent_revision', card.revision, 'parent_forget_epoch', v.forget_epoch)
      into parent
      from public.lightweight_agreements a
      join public.relationship_wish_cards card on card.id = a.card_id
      join private.source_revisions v on v.source_table = 'relationship_wish_cards' and v.source_id = card.id
      where a.id = p_source and card.status = 'accepted'
        and card.sender_id = any(parties) and card.recipient_id = any(parties);
      if parent is null then
        return null;
      end if;
      if exists (
        select 1 from private.memory_suppressions
        where source_table = 'relationship_wish_cards'
          and source_id = (parent->>'parent_id')::uuid
          and owner_id = any(parties)
      ) then
        return null;
      end if;
    elsif p_table = 'proposals' then
      select jsonb_build_object('parent_id', n.id, 'parent_version', n.current_version)
      into parent
      from public.proposals p
      join public.negotiations n on n.id = p.negotiation_id
      where p.id = p_source and p.status = 'agreed'
        and n.status = 'AGREED' and p.version = n.current_version;
      if parent is null then
        return null;
      end if;
    end if;
  else
    scope := 'personal';
    required_purpose := 'source_memory';
    parties := array[s.owner_id];
    if s.relationship_id is not null
      and not exists (select 1 from public.relationship_members where relationship_id = s.relationship_id and user_id = s.owner_id)
    then
      return null;
    end if;
  end if;

  foreach uid in array parties loop
    if exists (select 1 from public.deletion_requests where user_id = uid)
      or exists (select 1 from private.memory_suppressions where owner_id = uid and source_table = p_table and source_id = p_source)
    then
      return null;
    end if;
    select * into c
    from private.memory_consents
    where id = (
      select private.effective_memory_consent(
        uid,
        required_purpose,
        case when required_purpose = 'source_memory' then null else s.relationship_id end
      )
    );
    if not found or not c.enabled or not p_table = any(c.source_tables)
      or s.origin_at < c.since_at
      or (required_purpose = 'space_memory' and c.membership_epoch is distinct from me)
    then
      return null;
    end if;
    refs := refs || jsonb_build_array(jsonb_build_object('id', c.id, 'version', c.version));
    epochs := epochs || jsonb_build_object(
      uid::text,
      coalesce((select epoch from private.processing_epochs where user_id = uid), 0)
    );
  end loop;

  res := jsonb_build_object(
    'scope_type', scope,
    'owner_id', case when scope = 'personal' then s.owner_id end,
    'relationship_id', s.relationship_id,
    'membership_epoch', me,
    'processing_epochs', epochs,
    'consents', refs,
    'forget_epoch', s.forget_epoch
  ) || parent;

  if p_table in ('personal_items', 'private_notes') then
    return jsonb_set(res, '{consents,0,version}', to_jsonb(grant_version));
  end if;
  return res;
end;
$$;

revoke all on function private.memory_source_authorization(text, uuid) from public, anon, authenticated, service_role;

-- ============================================================================
-- 3. private.erase_private_data (flattened from 4 layers)
-- ============================================================================
create or replace function private.erase_private_data()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  n public.negotiations;
begin
  perform private.lock_ai_state();
  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;

  -- Erasing personal data deletes every thread owned by this caller;
  -- retain request tombstones and advance the processing epoch fence.
  update private.chat_requests
  set result_thread = null, result_user = null, result_assistant = null
  where owner_id = uid and result_thread is not null;

  update private.chat_memory_settings
  set enabled = false, enabled_at = null, version = version + 1
  where owner_id = uid;

  perform private.clear_chat_memories(uid);

  insert into private.processing_epochs(user_id, epoch)
  values (uid, 1)
  on conflict(user_id) do update set epoch = private.processing_epochs.epoch + 1;

  update public.ai_permissions
  set enabled = false, version = version + 1, updated_at = now()
  where owner_id = uid;

  for n in
    select * from public.negotiations
    where id in (select negotiation_id from public.negotiation_contributions where user_id = uid)
    order by id
    for update
  loop
    if n.status <> 'AGREED' then
      update public.negotiations
      set status = 'CANCELLED', current_version = current_version + 1, generation_id = null
      where id = n.id;
      update public.proposals set status = 'invalidated' where negotiation_id = n.id;
      update public.negotiation_contributions
      set approved_brief = null, approved_at = null, revoked_at = now()
      where negotiation_id = n.id;
    end if;
  end loop;

  delete from public.negotiation_contributions where user_id = uid;
  delete from public.private_notes where owner_id = uid;
  delete from public.agent_threads where owner_id = uid;
  delete from public.personal_items where owner_id = uid;
  delete from public.review_jobs where owner_id = uid;

  delete from public.contribution_versions where user_id = uid;
  delete from private.advice_jobs where owner_id = uid or target_id = uid;
  delete from private.advice_source_events where owner_id = uid;

  update private.memory_consents set enabled = false where owner_id = uid;
  delete from private.memory_units where owner_id = uid;
  delete from private.context_artifacts where owner_id = uid;
  delete from public.relationship_advice where source_user_id = uid or target_user_id = uid;

  delete from private.profile_entries where owner_id = uid;
  update private.preference_state
  set onboarding_status = 'skipped', version = version + 1
  where owner_id = uid;
end;
$$;

revoke all on function private.erase_private_data() from public, anon, service_role;
grant execute on function private.erase_private_data() to authenticated;

-- ============================================================================
-- 4. private.negotiation_action (flattened from 4 layers)
-- ============================================================================
create or replace function private.negotiation_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  n public.negotiations;
  p public.proposals;
  rid uuid;
  nid uuid;
  v integer;
  decision text;
  revision uuid;
  original text;
  sharing boolean;
  use_original boolean;
  result jsonb;
begin
  perform private.lock_ai_state();

  if action in ('create', 'start') and exists (
    select from public.relationships
    where id = (payload->>'relationshipId')::uuid and is_companion
  ) then
    raise exception 'FORBIDDEN';
  end if;

  if action in ('draft', 'approve') then
    nid := (payload->>'negotiationId')::uuid;
    select * into n from public.negotiations where id = nid for update;
    if uid is null or not found or not private.is_member(n.relationship_id) then
      raise exception 'FORBIDDEN';
    end if;
    if n.expires_at <= clock_timestamp() then
      raise exception 'CONFLICT';
    end if;
    select brief_revision into revision
    from public.negotiation_contributions
    where negotiation_id = nid and user_id = uid;
    if revision is distinct from (payload->>'briefRevision')::uuid then
      raise exception 'CONFLICT';
    end if;
    if action = 'approve' then
      original := payload->>'originalBrief';
      if (original is not null and (jsonb_typeof(payload->'originalBrief') <> 'string'
          or length(original) > 2000 or original !~ '[^[:space:]]'))
        or jsonb_typeof(payload->'shareOriginal') not in ('boolean', 'null')
        or jsonb_typeof(payload->'shareWithPeer') not in ('boolean', 'null')
      then
        raise exception 'INVALID_INPUT';
      end if;
      sharing := coalesce(payload->'shareWithPeer' = 'true'::jsonb, false);
      use_original := sharing and coalesce(payload->'shareOriginal' = 'true'::jsonb, false);
      if use_original and original is null then
        raise exception 'INVALID_INPUT';
      end if;
    end if;
  end if;

  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;

  if action = 'start' then
    rid := (payload->>'relationshipId')::uuid;
    if not private.is_member(rid)
      or (select count(*) from public.relationship_members where relationship_id = rid) <> 2
    then
      raise exception 'FORBIDDEN';
    end if;
    nid := (payload->>'requestId')::uuid;
    insert into public.negotiations(id, relationship_id, created_by, topic)
    values (nid, rid, uid, btrim(payload->>'topic'))
    on conflict(id) do nothing;
    if not exists (select 1 from public.negotiations where id = nid and created_by = uid and relationship_id = rid) then
      raise exception 'CONFLICT';
    end if;
    return jsonb_build_object('id', nid);
  end if;

  if action not in ('join', 'draft', 'approve', 'revoke', 'cancel', 'vote') then
    raise exception 'INVALID_ACTION';
  end if;

  nid := (payload->>'negotiationId')::uuid;
  select * into n from public.negotiations where id = nid for update;
  if not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  if n.expires_at <= now() or n.status in ('CANCELLED', 'DECLINED', 'EXPIRED') then
    raise exception 'CONFLICT';
  end if;

  v := (payload->>'version')::integer;
  if v is null or v <> n.current_version then
    raise exception 'CONFLICT';
  end if;

  if action = 'join' then
    if uid = n.created_by or n.status not in ('INVITED', 'COLLECTING') then
      raise exception 'CONFLICT';
    end if;
    update public.negotiations set status = 'COLLECTING' where id = nid;
    result := jsonb_build_object('id', nid);

  elsif action in ('draft', 'approve') then
    if n.status not in ('COLLECTING', 'READY') then
      raise exception 'CONFLICT';
    end if;
    if length(btrim(payload->>'brief')) not between 1 and 2000 then
      raise exception 'INVALID_INPUT';
    end if;
    if action = 'approve' and (payload->>'consent')::boolean is distinct from true then
      raise exception 'FORBIDDEN';
    end if;
    insert into public.negotiation_contributions(
      negotiation_id, user_id, private_draft, approved_brief, consent_version, approved_at, revoked_at
    )
    values (
      nid, uid, payload->>'brief',
      case when action = 'approve' then payload->>'brief' end,
      v,
      case when action = 'approve' then now() end,
      null
    )
    on conflict(negotiation_id, user_id) do update
      set private_draft = excluded.private_draft,
          approved_brief = excluded.approved_brief,
          consent_version = excluded.consent_version,
          approved_at = excluded.approved_at,
          revoked_at = null;
    update public.negotiations
    set status = case
      when (
        select count(*)
        from public.negotiation_contributions c
        join public.relationship_members m
          on m.user_id = c.user_id and m.relationship_id = n.relationship_id
        where c.negotiation_id = nid
          and c.approved_at is not null
          and c.revoked_at is null
          and c.consent_version = v
      ) = 2 then 'READY'
      else 'COLLECTING'
    end
    where id = nid;
    result := jsonb_build_object('id', nid);

  elsif action in ('revoke', 'cancel') then
    if n.status = 'AGREED' then
      raise exception 'CONFLICT';
    end if;
    update public.negotiation_contributions
    set approved_brief = null, approved_at = null, revoked_at = now()
    where negotiation_id = nid;
    update public.proposals set status = 'invalidated' where negotiation_id = nid;
    delete from public.proposal_votes
    where proposal_id in (select id from public.proposals where negotiation_id = nid);
    update public.negotiations
    set current_version = current_version + 1,
        status = case when action = 'cancel' then 'CANCELLED' else 'COLLECTING' end,
        generation_id = null
    where id = nid;
    result := jsonb_build_object('id', nid);

  elsif action = 'vote' then
    select * into p
    from public.proposals
    where id = (payload->>'proposalId')::uuid and negotiation_id = nid and version = v;
    if not found then
      raise exception 'CONFLICT';
    end if;
    decision := payload->>'decision';
    if n.status = 'AGREED' and decision = 'accept'
      and exists (
        select 1 from public.proposal_votes
        where proposal_id = p.id and user_id = uid and proposal_votes.decision = 'accept'
      )
    then
      return jsonb_build_object('id', nid);
    end if;
    if n.status <> 'PROPOSAL_PENDING' or p.status <> 'pending' then
      raise exception 'CONFLICT';
    end if;
    insert into public.proposal_votes(proposal_id, user_id, decision)
    values (p.id, uid, decision)
    on conflict(proposal_id, user_id) do update
      set decision = excluded.decision, voted_at = now();
    if decision in ('reject', 'revise') then
      update public.proposals set status = 'invalidated' where negotiation_id = nid;
      if decision = 'revise' then
        -- Reset only the initiator; carry over the peer's approved brief to the next version.
        update public.negotiation_contributions
        set approved_brief = null, approved_at = null, revoked_at = now()
        where negotiation_id = nid and user_id = uid;
        update public.negotiation_contributions
        set consent_version = n.current_version + 1, revoked_at = null
        where negotiation_id = nid and user_id <> uid and approved_at is not null;
      else
        update public.negotiation_contributions
        set approved_brief = null, approved_at = null, revoked_at = now()
        where negotiation_id = nid;
      end if;
      update public.negotiations
      set status = case when decision = 'reject' then 'DECLINED' else 'COLLECTING' end,
          current_version = current_version + 1,
          generation_id = null
      where id = nid;
    elsif (
      select count(*)
      from public.proposal_votes pv
      join public.relationship_members m
        on m.user_id = pv.user_id and m.relationship_id = n.relationship_id
      where pv.proposal_id = p.id and pv.decision = 'accept'
    ) = 2 then
      update public.negotiations set status = 'AGREED' where id = nid;
      update public.proposals set status = 'agreed' where id = p.id;
    end if;
    result := jsonb_build_object('id', nid);
  end if;

  if action = 'approve' then
    if original is not null then
      update public.contribution_versions
      set original_brief = original
      where negotiation_id = nid and user_id = uid and version = n.current_version
        and brief = payload->>'brief';
      if not found then
        raise exception 'CONFLICT';
      end if;
    end if;

    update public.negotiation_contributions
    set share_with_peer = sharing, share_original = use_original
    where negotiation_id = nid and user_id = uid and consent_version = n.current_version
      and approved_at is not null and revoked_at is null and approved_brief = payload->>'brief'
      and (share_with_peer, share_original) is distinct from (sharing, use_original);

    if payload->'referenceOriginal' = 'true'::jsonb then
      update public.contribution_versions h
      set reference_original = true
      where h.negotiation_id = nid and h.user_id = uid
        and h.version = v and h.brief = payload->>'brief'
        and h.original_brief = payload->>'originalBrief'
        and payload->'consent' = 'true'::jsonb;
      if not found then
        raise exception 'CONFLICT';
      end if;
    end if;

    update public.contribution_versions h
    set reference_context =
      coalesce(payload->'referenceContext' = 'true'::jsonb, true)
      and concat_ws(' ', h.original_brief, h.brief) !~ '(别|不要|不许|不想|不用|无需|禁止)(再|去|给我)?(用|看|查|翻|参考|结合|读取).{0,12}(画像|记忆|记录|近况|偏好|备忘|随记|情绪|历史)'
    where h.negotiation_id = nid and h.user_id = uid
      and h.version = v and h.brief = payload->>'brief';

  elsif action = 'vote' and decision = 'revise' then
    -- Copy peer's retained submission edition & flags into version + 1.
    insert into public.contribution_versions(negotiation_id, user_id, version, brief, original_brief)
    select c.negotiation_id, c.user_id, c.consent_version, c.approved_brief, h.original_brief
    from public.negotiation_contributions c
    left join public.contribution_versions h
      on h.negotiation_id = c.negotiation_id
     and h.user_id = c.user_id
     and h.version = c.consent_version - 1
     and h.brief = c.approved_brief
    where c.negotiation_id = nid and c.user_id <> uid
      and c.consent_version = v + 1
      and c.approved_at is not null and c.revoked_at is null and c.approved_brief is not null;

    update public.contribution_versions h
    set reference_original = true
    from public.contribution_versions prev
    where h.negotiation_id = nid and h.user_id <> uid
      and h.version = v + 1
      and prev.negotiation_id = h.negotiation_id and prev.user_id = h.user_id
      and prev.version = h.version - 1 and prev.brief = h.brief
      and prev.original_brief = h.original_brief and prev.reference_original;

    update public.contribution_versions h
    set reference_context = false
    from public.contribution_versions prev
    where h.negotiation_id = nid and h.user_id <> uid
      and h.version = v + 1
      and prev.negotiation_id = h.negotiation_id and prev.user_id = h.user_id
      and prev.version = h.version - 1 and prev.brief = h.brief
      and not prev.reference_context;
  end if;

  return result;
end;
$$;

revoke all on function private.negotiation_action(text, jsonb) from public, anon, service_role;
grant execute on function private.negotiation_action(text, jsonb) to authenticated;

-- ============================================================================
-- 5. private.relationship_action (flattened from 4 layers)
-- ============================================================================
create or replace function private.relationship_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  req uuid;
  fingerprint bytea;
  prior private.space_create_requests;
  rid uuid;
  inv public.relationship_invites;
  res jsonb;
  v_token_hash text;
  v_short_code text;
  remaining_members integer;
begin
  if action = 'create' and payload->>'requestId' is not null then
    if uid is null or exists (select from public.deletion_requests where user_id = uid) then
      raise exception 'FORBIDDEN';
    end if;
    req := (payload->>'requestId')::uuid;
    fingerprint := sha256(convert_to(jsonb_build_array(btrim(payload->>'name'), payload->>'type')::text, 'UTF8'));
    perform pg_advisory_xact_lock(hashtextextended('space-create:' || uid::text || ':' || req::text, 0));
    select * into prior from private.space_create_requests where owner_id = uid and request_id = req;
    if found then
      if prior.input_hash <> fingerprint then
        raise exception 'REQUEST_MISMATCH';
      end if;
      if prior.relationship_id is null or not private.is_member(prior.relationship_id) then
        raise exception 'FORBIDDEN';
      end if;
      return jsonb_build_object('id', prior.relationship_id);
    end if;
  end if;

  if action in ('invite', 'leave') then
    rid := (payload->>'relationshipId')::uuid;
    if rid is not null and exists (
      select 1 from public.relationships where id = rid and is_companion = true
    ) then
      raise exception 'FORBIDDEN';
    end if;
  end if;

  perform private.lock_ai_state();
  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;

  if action = 'create' then
    insert into public.relationships(name, type, created_by)
    values (btrim(payload->>'name'), payload->>'type', uid)
    returning id into rid;
    insert into public.relationship_members values (rid, uid, now());
    res := jsonb_build_object('id', rid);

    if req is not null then
      insert into private.space_create_requests(owner_id, request_id, input_hash, relationship_id)
      values (uid, req, fingerprint, rid);
      delete from private.space_create_requests
      where owner_id = uid and relationship_id is null and created_at < now() - interval '7 days';
    end if;
    return res;

  elsif action = 'accept' then
    v_token_hash := nullif(btrim(coalesce(payload->>'tokenHash', '')), '');
    v_short_code := private.normalize_invite_short_code(payload->>'shortCode');

    if v_token_hash is not null then
      select * into inv from public.relationship_invites where token_hash = v_token_hash;
    elsif v_short_code is not null then
      select * into inv from public.relationship_invites where short_code = v_short_code order by created_at desc limit 1;
    else
      raise exception 'INVITE_INVALID';
    end if;

    if not found then
      raise exception 'INVITE_INVALID';
    end if;

    perform 1 from public.relationships where id = inv.relationship_id and status = 'active' for update;
    if not found then
      raise exception 'SPACE_CLOSED';
    end if;

    select * into inv from public.relationship_invites where id = inv.id for update;
    if inv.used_at is not null or inv.revoked_at is not null or inv.expires_at <= now() then
      raise exception 'INVITE_EXPIRED_OR_USED';
    end if;
    if exists (
      select 1 from public.relationship_members
      where relationship_id = inv.relationship_id and user_id = uid
    ) then
      raise exception 'ALREADY_MEMBER';
    end if;

    insert into public.relationship_members values (inv.relationship_id, uid, now());
    update public.relationship_invites set used_at = now() where id = inv.id;
    return jsonb_build_object('id', inv.relationship_id);
  end if;

  rid := (payload->>'relationshipId')::uuid;
  perform 1 from public.relationships where id = rid and status = 'active' for update;
  if not found or not private.is_member(rid) then
    raise exception 'FORBIDDEN';
  end if;

  if action = 'invite' then
    if (select count(*) from public.relationship_members where relationship_id = rid) >= 2 then
      raise exception 'SPACE_FULL';
    end if;
    update public.relationship_invites
    set revoked_at = now()
    where relationship_id = rid and used_at is null and revoked_at is null;

    v_short_code := private.generate_invite_short_code();
    insert into public.relationship_invites(relationship_id, token_hash, short_code, created_by, expires_at)
    values (rid, payload->>'tokenHash', v_short_code, uid, now() + interval '24 hours')
    returning jsonb_build_object('expiresAt', expires_at, 'shortCode', short_code) into res;
    return res;

  elsif action = 'revoke-invite' then
    update public.relationship_invites
    set revoked_at = now()
    where relationship_id = rid and used_at is null;
    return '{}'::jsonb;

  elsif action = 'leave' then
    update public.relationships set status = 'closed' where id = rid;
    update public.relationship_invites set revoked_at = now() where relationship_id = rid;
    update public.negotiations set status = 'CANCELLED', generation_id = null
    where relationship_id = rid and status <> 'AGREED';
    update public.negotiation_contributions set revoked_at = now(), approved_brief = null
    where negotiation_id in (select id from public.negotiations where relationship_id = rid);
    delete from public.private_notes where relationship_id = rid and owner_id = uid;
    delete from public.agent_threads where relationship_id = rid and owner_id = uid;
    delete from public.relationship_members where relationship_id = rid and user_id = uid;

    -- Immediately purge shared pgvector embeddings, ACE playbooks, and space advice state.
    if to_regclass('private.openjiuwen_memory_vectors') is not null then
      execute 'delete from private.openjiuwen_memory_vectors where scope_id = $1'
        using 'shared:' || rid::text;
    end if;

    delete from private.ace_advice_playbooks where relationship_id = rid;
    delete from public.relationship_advice where relationship_id = rid;
    delete from public.relationship_advice_settings where relationship_id = rid;
    delete from private.advice_jobs where relationship_id = rid;
    delete from private.advice_source_events where relationship_id = rid;

    -- Delete empty ghost space if zero members remain.
    select count(*) into remaining_members
    from public.relationship_members
    where relationship_id = rid;

    if remaining_members = 0 then
      delete from public.agent_messages
      where thread_id in (select id from public.agent_threads where relationship_id = rid);
      delete from public.agent_threads where relationship_id = rid;
      delete from public.private_notes where relationship_id = rid;
      delete from public.wish_card_replies
      where card_id in (select id from public.relationship_wish_cards where relationship_id = rid);
      delete from public.relationship_wish_cards where relationship_id = rid;
      delete from public.negotiations where relationship_id = rid;
      delete from public.relationship_invites where relationship_id = rid;
      delete from private.memory_units where relationship_id = rid;
      delete from private.source_revisions where relationship_id = rid;
      delete from private.advice_source_events where relationship_id = rid;
      delete from public.relationships where id = rid;
    end if;

    return '{}'::jsonb;
  end if;

  raise exception 'INVALID_ACTION';
end;
$$;

revoke all on function private.relationship_action(text, jsonb) from public, anon, service_role;
grant execute on function private.relationship_action(text, jsonb) to authenticated;

-- ============================================================================
-- 6. private.wish_card_action (flattened from 3 layers)
-- ============================================================================
create or replace function private.wish_card_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  rid uuid;
  peer uuid;
  cid uuid;
  c public.relationship_wish_cards;
  aid uuid;
  decision text;
  card_kind text;
  card_mood text;
  res jsonb;
  is_comp boolean := false;
  mango uuid := private.mango_companion_id();
  handled boolean := false;
begin
  perform private.lock_ai_state();

  if action in ('reply', 'repropose', 'withdraw', 'respond') then
    select * into c from public.relationship_wish_cards where id = (payload->>'cardId')::uuid;
    if found and c.kind = 'invitation' then
      if uid is null or not private.is_member(c.relationship_id)
        or (action = 'reply' and c.recipient_id <> uid)
        or (action in ('withdraw', 'repropose') and c.sender_id <> uid)
      then
        raise exception 'FORBIDDEN';
      end if;
      if not exists (
          select from public.relationships r
          where r.id = c.relationship_id and r.status = 'active' and not r.pairing_locked
        )
        or (
          select count(*) from public.relationship_members m
          where m.relationship_id = c.relationship_id and m.user_id in (c.recipient_id, c.sender_id)
        ) <> 2
      then
        raise exception 'FORBIDDEN';
      end if;
      if action = 'reply' and c.status = 'revise' and payload->>'decision' = 'revise'
        and nullif(btrim(payload->>'note'), '') is distinct from (
          select r.content from public.wish_card_replies r
          where r.card_id = c.id and r.author_id = c.recipient_id
            and r.adjustment_round = c.adjustment_round and r.created_at = c.updated_at
          order by r.id limit 1
        )
      then
        raise exception 'CONFLICT';
      end if;
      if (payload->>'expectedRevision')::bigint is distinct from c.revision then
        if (payload->>'expectedRevision')::bigint = c.revision - 1 and (
          (action = 'reply' and c.status in ('accepted', 'declined', 'revise') and payload->>'decision' = c.status)
          or (action = 'withdraw' and c.status = 'withdrawn')
        ) then
          return jsonb_build_object('id', c.id);
        end if;
        raise exception 'CONFLICT';
      end if;
    end if;
  end if;

  if action in ('withdraw', 'delete') then
    if uid is null then raise exception 'UNAUTHENTICATED'; end if;
    cid := (payload->>'cardId')::uuid;
    if cid is null then raise exception 'INVALID_INPUT'; end if;
    select relationship_id into rid from public.relationship_wish_cards where id = cid;
    if not found then
      return jsonb_build_object('id', cid);
    end if;
    perform 1 from public.relationships where id = rid and status = 'active' for update;
    if not found or not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;
    select * into c from public.relationship_wish_cards where id = cid for update;
    if not found or c.sender_id <> uid then raise exception 'FORBIDDEN'; end if;
    if c.kind = 'message' then
      if action = 'delete' and c.status <> 'withdrawn' then raise exception 'CONFLICT'; end if;
      if c.status not in ('sent', 'withdrawn') then raise exception 'CONFLICT'; end if;
      delete from public.relationship_wish_cards where id = cid;
      res := jsonb_build_object('id', cid);
      handled := true;
    elsif action = 'delete' then
      raise exception 'FORBIDDEN';
    end if;
  end if;

  if not handled then
    if uid is null then raise exception 'UNAUTHENTICATED'; end if;
    if action = 'send' then
      rid := (payload->>'relationshipId')::uuid;
      cid := (payload->>'requestId')::uuid;
      if (payload->>'confirm')::boolean is distinct from true then raise exception 'FORBIDDEN'; end if;
      card_kind := coalesce(payload->>'kind', 'invitation');
      if card_kind not in ('invitation', 'message') then raise exception 'INVALID_INPUT'; end if;
      card_mood := nullif(btrim(coalesce(payload->>'mood', '')), '');
      if card_mood is not null and card_mood not in ('平静', '肯定', '期待', '想念') then
        raise exception 'INVALID_INPUT';
      end if;
    else
      cid := (payload->>'cardId')::uuid;
      select relationship_id into rid from public.relationship_wish_cards where id = cid;
    end if;

    perform 1 from public.relationships where id = rid and status = 'active' for update;
    if not found or not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;

    if action = 'send' then
      select * into c from public.relationship_wish_cards where id = cid;
      if found then
        if c.sender_id <> uid or c.relationship_id <> rid
           or c.public_content <> btrim(payload->>'content')
           or c.mood is distinct from card_mood
        then
          raise exception 'CONFLICT';
        end if;
        res := jsonb_build_object('id', c.id);
      else
        select user_id into peer from public.relationship_members where relationship_id = rid and user_id <> uid;
        if peer is null then raise exception 'PEER_REQUIRED'; end if;
        perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 918));
        if (select count(*) from public.relationship_wish_cards where sender_id = uid and created_at > now() - interval '24 hours') >= 20 then
          raise exception 'RATE_LIMITED';
        end if;
        insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content, kind, mood)
        values (cid, rid, uid, peer, btrim(payload->>'content'), card_kind, card_mood);
        res := jsonb_build_object('id', cid);
      end if;
    else
      select * into c from public.relationship_wish_cards where id = cid for update;
      if action = 'reply' then
        if c.kind = 'message' or uid <> c.recipient_id then raise exception 'FORBIDDEN'; end if;
        decision := payload->>'decision';
        if decision not in ('accepted', 'revise', 'declined') or decision is null then raise exception 'INVALID_INPUT'; end if;
        if c.status = decision then
          res := jsonb_build_object('id', cid);
        else
          if c.status <> 'sent' then raise exception 'CONFLICT'; end if;
          update public.relationship_wish_cards set status = decision, updated_at = now() where id = cid;
          if decision = 'accepted' then
            insert into public.lightweight_agreements(card_id, relationship_id, title)
            values (cid, rid, c.public_content)
            on conflict(card_id) do nothing
            returning id into aid;
          end if;
          if decision = 'revise' and length(btrim(coalesce(payload->>'note', ''))) > 0 then
            insert into public.wish_card_replies(card_id, author_id, content)
            values (cid, uid, btrim(payload->>'note'));
          end if;
          res := jsonb_build_object('id', cid, 'agreementId', aid);
        end if;
      elsif action = 'respond' then
        if uid not in (c.sender_id, c.recipient_id) then raise exception 'FORBIDDEN'; end if;
        if length(btrim(payload->>'content')) not between 1 and 600 then raise exception 'INVALID_INPUT'; end if;
        if c.kind = 'message' and c.status = 'withdrawn' then raise exception 'CONFLICT'; end if;
        if c.kind = 'invitation' and c.status not in ('sent', 'revise') then raise exception 'CONFLICT'; end if;
        perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 918));
        if (select count(*) from public.wish_card_replies where author_id = uid and created_at > now() - interval '24 hours') >= 50 then
          raise exception 'RATE_LIMITED';
        end if;
        insert into public.wish_card_replies(card_id, author_id, content)
        values (cid, uid, btrim(payload->>'content'));
        res := jsonb_build_object('id', cid, 'agreementId', aid);
      elsif action = 'repropose' then
        if c.kind <> 'invitation' or uid <> c.sender_id then raise exception 'FORBIDDEN'; end if;
        if c.status <> 'revise' then raise exception 'CONFLICT'; end if;
        if length(btrim(payload->>'content')) not between 1 and 600 then raise exception 'INVALID_INPUT'; end if;
        update public.relationship_wish_cards
        set public_content = btrim(payload->>'content'), status = 'sent', updated_at = now()
        where id = cid;
        res := jsonb_build_object('id', cid, 'agreementId', aid);
      elsif action = 'withdraw' then
        if uid <> c.sender_id then raise exception 'FORBIDDEN'; end if;
        if c.status = 'withdrawn' then
          res := jsonb_build_object('id', cid);
        else
          if c.status <> 'sent' then raise exception 'CONFLICT'; end if;
          update public.relationship_wish_cards set status = 'withdrawn', updated_at = now() where id = cid;
          res := jsonb_build_object('id', cid, 'agreementId', aid);
        end if;
      elsif action = 'complete' then
        if c.kind = 'message' then raise exception 'FORBIDDEN'; end if;
        if c.status <> 'accepted' or uid not in (c.sender_id, c.recipient_id) then raise exception 'FORBIDDEN'; end if;
        if jsonb_typeof(payload->'done') <> 'boolean' or payload->'done' is null then raise exception 'INVALID_INPUT'; end if;
        update public.lightweight_agreements
        set sender_done = case when uid = c.sender_id then (payload->>'done')::boolean else sender_done end,
            recipient_done = case when uid = c.recipient_id then (payload->>'done')::boolean else recipient_done end
        where card_id = cid;
        res := jsonb_build_object('id', cid, 'agreementId', aid);
      else
        raise exception 'INVALID_ACTION';
      end if;
    end if;
  end if;

  cid := coalesce((res->>'id')::uuid, (payload->>'cardId')::uuid);
  if cid is null then
    return res;
  end if;

  select * into c from public.relationship_wish_cards where id = cid;
  if not found then
    return res;
  end if;

  select r.is_companion into is_comp from public.relationships r where r.id = c.relationship_id;
  if coalesce(is_comp, false) is not true then
    return res;
  end if;

  -- Companion space Mango hooks
  if action = 'send' and c.recipient_id = mango then
    if c.kind = 'message' then
      if not exists (select 1 from public.wish_card_replies where card_id = cid) then
        insert into public.wish_card_replies(card_id, author_id, content)
        values (cid, mango, private.mango_warm_reply(c.public_content));
      end if;
    elsif c.kind = 'invitation' and c.status = 'sent' then
      update public.relationship_wish_cards set status = 'accepted', updated_at = now() where id = cid;
      insert into public.lightweight_agreements(card_id, relationship_id, title, sender_done, recipient_done)
      values (cid, c.relationship_id, c.public_content, false, true)
      on conflict(card_id) do update set recipient_done = true
      returning id into aid;
      res := res || jsonb_build_object('agreementId', aid, 'autoAccepted', true);
    end if;
  elsif action = 'reply' and c.sender_id = mango and (payload->>'decision') = 'accepted' then
    update public.lightweight_agreements set sender_done = true where card_id = cid;
  end if;

  return res;
end;
$$;

revoke all on function private.wish_card_action(text, jsonb) from public, anon, service_role;
grant execute on function private.wish_card_action(text, jsonb) to authenticated;

-- ============================================================================
-- 7. private.generation_action (flattened from 3 layers)
-- ============================================================================
create or replace function private.generation_action(
  action text,
  actor uuid,
  nid uuid,
  version integer,
  request_id uuid,
  result jsonb default null::jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  use_context boolean;
  n public.negotiations;
  s private.negotiation_memory_snapshots;
  data jsonb;
  u uuid;
  m record;
  pair record;
  idx integer;
  signal text;
  signals jsonb;
  briefs jsonb := '[]';
  refs jsonb := '[]';
  epochs jsonb := '{}';
  brief_refs jsonb := '[]';
  shared jsonb := '[]';
  pid uuid;
  x jsonb;
begin
  perform private.lock_ai_state();

  if action = 'finish' and exists (
    select from private.negotiation_memory_snapshots snap
      cross join lateral jsonb_array_elements(snap.briefs) ref
    where snap.request_id = $5 and snap.owner_id = $2 and snap.negotiation_id = $3 and snap.version = $4
      and ref ? 'original_hash'
      and not exists (
        select from public.contribution_versions h
        where h.negotiation_id = $3
          and h.user_id = (ref->>'user_id')::uuid
          and h.version = $4
          and h.reference_original
          and encode(sha256(convert_to(h.brief, 'UTF8')), 'hex') = ref->>'hash'
          and encode(sha256(convert_to(h.original_brief, 'UTF8')), 'hex') = ref->>'original_hash'
      )
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  select * into n from public.negotiations where id = nid for update;
  if not found
    or not exists (select 1 from public.relationship_members where relationship_id = n.relationship_id and user_id = actor)
    or exists (
      select 1 from public.relationship_members r
      join public.deletion_requests d on d.user_id = r.user_id
      where r.relationship_id = n.relationship_id
    )
  then
    raise exception 'FORBIDDEN';
  end if;

  select * into s from private.negotiation_memory_snapshots where negotiation_memory_snapshots.request_id = $5;
  if found and (s.owner_id <> actor or s.negotiation_id <> nid or s.version <> version) then
    raise exception 'CONFLICT';
  end if;

  if action = 'claim' and found and n.status = 'GENERATING' and n.generation_id = request_id
    and s.owner_id = actor and s.negotiation_id = nid and s.version = version
    and s.expires_at > clock_timestamp()
  then
    return jsonb_build_object('existing', true);
  end if;

  if action = 'finish' then
    if n.current_version <> version or n.status <> 'GENERATING' or n.generation_id <> request_id then
      raise exception 'CONFLICT';
    end if;
    if s.request_id is null or s.negotiation_id <> nid or s.owner_id <> actor or s.version <> version
      or s.expires_at <= clock_timestamp()
      or s.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id = n.relationship_id)
      or exists (
        select 1 from jsonb_each_text(s.processing_epochs) p
        where p.value::bigint <> coalesce((select epoch from private.processing_epochs where user_id = p.key::uuid), 0)
      )
      or exists (
        select 1 from jsonb_array_elements(s.briefs) b
        where not exists (
          select 1 from public.negotiation_contributions c
          where c.negotiation_id = nid and c.user_id = (b->>'user_id')::uuid
            and c.consent_version = version and c.approved_at is not null and c.revoked_at is null
            and encode(sha256(convert_to(c.approved_brief, 'UTF8')), 'hex') = b->>'hash'
        )
      )
      or exists (
        select 1 from jsonb_array_elements(s.memories) r
        where not exists (
          select 1 from private.memory_units mem
          where id = (r->>'id')::uuid and mem.version = (r->>'version')::bigint
            and confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        )
      )
    then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  -- Core negotiation state transition (formerly generation_action_p2)
  if not exists (
    select 1 from public.relationship_members rm
    join public.relationships r on r.id = rm.relationship_id
    where rm.relationship_id = n.relationship_id and rm.user_id = actor and r.status = 'active'
  ) then
    raise exception 'FORBIDDEN';
  end if;
  if n.expires_at <= now() or n.current_version <> version then
    raise exception 'CONFLICT';
  end if;

  if action = 'claim' then
    if n.status = 'PROPOSAL_PENDING' then
      return jsonb_build_object('existing', true);
    end if;
    if n.status = 'GENERATING' and n.generation_started_at < now() - interval '2 minutes' then
      update public.negotiations set status = 'READY', generation_id = null where id = nid;
      n.status := 'READY';
    end if;
    if n.status <> 'READY' then
      raise exception 'CONFLICT';
    end if;
  elsif action in ('finish', 'fail') then
    if n.status <> 'GENERATING' or n.generation_id <> request_id then
      raise exception 'CONFLICT';
    end if;
  else
    raise exception 'INVALID_ACTION';
  end if;

  if (select count(*) from public.relationship_members where relationship_id = n.relationship_id) <> 2 then
    raise exception 'FORBIDDEN';
  end if;
  if (
    select count(*) from public.negotiation_contributions c
    join public.relationship_members rm
      on rm.user_id = c.user_id and rm.relationship_id = n.relationship_id
    where c.negotiation_id = nid and c.approved_at is not null and c.revoked_at is null
      and c.consent_version = version and c.approved_brief is not null
  ) <> 2 then
    raise exception 'FORBIDDEN';
  end if;

  if action = 'fail' then
    update public.negotiations set status = 'READY', generation_id = null where id = nid;
    return '{}'::jsonb;
  end if;

  if action = 'claim' then
    update public.negotiations
    set status = 'GENERATING', generation_id = request_id, generation_started_at = now()
    where id = nid;

    use_context := coalesce(result->'reference_context' = 'true'::jsonb, true) and not exists (
      select from public.contribution_versions h
      join public.negotiation_contributions c using (negotiation_id, user_id)
      where h.negotiation_id = $3 and h.version = $4 and c.consent_version = $4
        and c.approved_at is not null and c.revoked_at is null
        and h.brief = c.approved_brief and not h.reference_context
    );

    for u in select user_id from public.relationship_members where relationship_id = n.relationship_id order by user_id loop
      signals := '[]';
      if use_context and exists (
        select 1 from private.memory_consents
        where owner_id = u and relationship_id is null and purpose = 'profile_memory'
          and enabled and 'profile_entries' = any(source_tables)
      ) then
        for m in
          select mem.id, mem.version, e.field, e.value
          from private.memory_units mem
          join private.memory_sources src on src.memory_id = mem.id and src.source_table = 'profile_entries'
          join private.profile_entries e on e.id = src.source_id
          where mem.owner_id = u and e.owner_id = u
            and mem.confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        loop
          signal := private.communication_signal(m.field, m.value);
          if signal is not null then
            signals := signals || jsonb_build_array(signal);
            refs := refs || jsonb_build_array(jsonb_build_object('id', m.id, 'version', m.version));
          end if;
        end loop;
      end if;

      select
        briefs || jsonb_build_array(
          jsonb_build_object('approved_brief', approved_brief)
          || case when use_context then '{}'::jsonb else jsonb_build_object('reference_context', false) end
          || case when jsonb_array_length(signals) > 0 then jsonb_build_object('communication_signals', signals) else '{}'::jsonb end
        ),
        brief_refs || jsonb_build_array(
          jsonb_build_object('user_id', u, 'hash', encode(sha256(convert_to(approved_brief, 'UTF8')), 'hex'))
        )
      into briefs, brief_refs
      from public.negotiation_contributions
      where negotiation_id = nid and user_id = u and consent_version = version
        and approved_at is not null and revoked_at is null;

      epochs := epochs || jsonb_build_object(
        u::text,
        coalesce((select epoch from private.processing_epochs where user_id = u), 0)
      );
    end loop;

    if use_context and (
      select count(*) from private.memory_consents c
      join private.membership_epochs e on e.relationship_id = c.relationship_id
      where c.relationship_id = n.relationship_id and purpose = 'space_memory'
        and enabled and c.membership_epoch = e.epoch
    ) = 2 then
      for m in
        select mem.id, mem.version, private.shared_memory_text(mem.id) content
        from private.memory_units mem
        where mem.scope_type = 'shared' and mem.relationship_id = n.relationship_id
          and mem.confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        order by mem.updated_at desc, mem.id limit 3
      loop
        shared := shared || jsonb_build_array(jsonb_build_object('content', m.content));
        refs := refs || jsonb_build_array(jsonb_build_object('id', m.id, 'version', m.version));
      end loop;
    end if;

    data := jsonb_build_object('briefs', briefs, 'shared_facts', shared);

    -- Attach private original_briefs opted into mediator context and record hashes.
    for pair in
      select r.pos, h.original_brief, h.brief
      from jsonb_array_elements(brief_refs) with ordinality r(item, pos)
      join public.contribution_versions h
        on h.user_id = (r.item->>'user_id')::uuid
       and h.negotiation_id = $3 and h.version = $4
       and h.reference_original and h.original_brief is not null
       and encode(sha256(convert_to(h.brief, 'UTF8')), 'hex') = r.item->>'hash'
    loop
      idx := pair.pos - 1;
      if data->'briefs'->idx->>'approved_brief' is distinct from pair.brief then
        raise exception 'STALE_CONTEXT';
      end if;
      data := jsonb_set(data, array['briefs', idx::text, 'original_brief'], to_jsonb(pair.original_brief));
      brief_refs := jsonb_set(
        brief_refs,
        array[idx::text, 'original_hash'],
        to_jsonb(encode(sha256(convert_to(pair.original_brief, 'UTF8')), 'hex'))
      );
    end loop;

    insert into private.negotiation_memory_snapshots(
      request_id, negotiation_id, owner_id, version, membership_epoch,
      processing_epochs, briefs, memories, expires_at, created_at
    )
    values (
      request_id, nid, actor, version,
      (select epoch from private.membership_epochs where relationship_id = n.relationship_id),
      epochs, brief_refs, refs, clock_timestamp() + interval '2 minutes', clock_timestamp()
    )
    on conflict on constraint negotiation_memory_snapshots_pkey do update
      set negotiation_id = excluded.negotiation_id,
          owner_id = excluded.owner_id,
          version = excluded.version,
          membership_epoch = excluded.membership_epoch,
          processing_epochs = excluded.processing_epochs,
          briefs = excluded.briefs,
          memories = excluded.memories,
          expires_at = excluded.expires_at;

    return data;
  end if;

  -- action = 'finish'
  if result is null
    or (result->'tasks' is not null and (jsonb_typeof(result->'tasks') <> 'array' or jsonb_array_length(result->'tasks') > 5))
    or (result->>'privacy_risk_flag')::boolean is distinct from false
  then
    raise exception 'INVALID_INPUT';
  end if;

  insert into public.proposals(
    negotiation_id, relationship_id, version, title, description, rationale_public, tasks_json
  )
  values (
    nid, n.relationship_id, version,
    result->>'title', result->>'description', result->>'rationale_public',
    coalesce(result->'tasks', '[]'::jsonb)
  )
  returning id into pid;

  update public.negotiations
  set status = 'PROPOSAL_PENDING', generation_id = null
  where id = nid;

  update private.negotiation_memory_snapshots
  set result_id = pid
  where negotiation_memory_snapshots.request_id = $5;

  perform private.record_context('proposal', pid, actor, n.relationship_id, '[]');
  for x in select * from jsonb_array_elements(s.memories) loop
    insert into private.context_dependencies(
      artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
    )
    values ('proposal', pid, 'memory', 'memory_units', (x->>'id')::uuid, (x->>'version')::bigint);
  end loop;

  return jsonb_build_object('proposalId', pid);
end;
$$;

revoke all on function private.generation_action(text, uuid, uuid, integer, uuid, jsonb) from public, anon, authenticated;
grant execute on function private.generation_action(text, uuid, uuid, integer, uuid, jsonb) to service_role;

-- ============================================================================
-- 8. public.claim_review_job (flattened from 3 layers)
-- ============================================================================
create or replace function public.claim_review_job()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  p public.ai_permissions;
  j public.review_jobs;
  cutoff timestamptz;
  next_at timestamptz;
  previous_end timestamptz;
  since_at timestamptz;
begin
  perform private.lock_ai_state();
  if not exists (select 1 from public.review_runtime where ready) then
    return null;
  end if;

  for p in
    select *
    from public.ai_permissions
    where enabled
      and auto_enabled
      and next_run_at <= now()
      and not exists (select 1 from public.deletion_requests d where d.user_id = ai_permissions.owner_id)
    order by next_run_at
    for update skip locked
    limit 20
  loop
    cutoff := ((p.next_run_at at time zone 'Asia/Shanghai')::date + time '08:00') at time zone 'Asia/Shanghai';
    if cutoff > p.next_run_at then
      cutoff := cutoff - interval '1 day';
    end if;
    select greatest(
      coalesce(max(jobs.period_end), p.processing_since, cutoff - make_interval(days => p.cadence_days)),
      p.processing_since
    ) into previous_end
    from public.review_jobs jobs
    where jobs.owner_id = p.owner_id and jobs.scope = p.scope
      and jobs.permission_version = p.version and jobs.status <> 'cancelled';

    if previous_end < cutoff then
      insert into public.review_jobs(owner_id, scope, permission_version, period_start, period_end)
      values (p.owner_id, p.scope, p.version, previous_end, cutoff)
      on conflict (owner_id, scope, period_end) do nothing;
    end if;

    if extract(isodow from (cutoff at time zone 'Asia/Shanghai'))::int =
       (case when p.scope = 'memo' then 6 else 7 end)
    then
      next_at := cutoff + make_interval(days => p.cadence_days);
    else
      next_at := private.next_biweekly_review_at(p.scope, cutoff);
    end if;

    update public.ai_permissions
    set next_run_at = next_at
    where owner_id = p.owner_id and scope = p.scope;
  end loop;

  update public.review_jobs
  set status = case when attempts >= 3 then 'failed' else 'pending' end,
      retry_at = now(),
      lease_token = null,
      error_code = 'WORKER_TIMEOUT'
  where status = 'running' and lease_until < now();

  for i in 1..20 loop
    select * into j
    from public.review_jobs
    where status = 'pending'
      and retry_at <= now()
      and not exists (select 1 from public.deletion_requests d where d.user_id = review_jobs.owner_id)
    order by created_at, period_end, id
    for update skip locked
    limit 1;

    if not found then
      return null;
    end if;

    update public.review_jobs
    set status = 'running',
        attempts = attempts + 1,
        lease_token = gen_random_uuid(),
        lease_until = now() + interval '5 minutes'
    where id = j.id
    returning * into j;

    select processing_since into since_at
    from public.ai_permissions
    where owner_id = j.owner_id and scope = j.scope;

    if since_at >= j.period_end then
      update public.review_jobs
      set status = 'skipped', lease_token = null, lease_until = null
      where id = j.id;
      continue;
    end if;

    if since_at > j.period_start then
      update public.review_jobs set period_start = since_at where id = j.id;
    end if;

    return jsonb_build_object('id', j.id, 'token', j.lease_token);
  end loop;

  return null;
end;
$$;

revoke all on function public.claim_review_job() from public, anon, authenticated;
grant execute on function public.claim_review_job() to service_role;

-- ============================================================================
-- 9. public.finish_review_job (flattened from 2 layers)
-- ============================================================================
create or replace function public.finish_review_job(
  jid uuid,
  token uuid,
  result jsonb,
  item_count integer,
  rids uuid[]
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  j public.review_jobs;
  p public.ai_permissions;
  s private.review_input_snapshots;
  mid uuid;
  spaces uuid[];
  rid uuid;
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id = jid;
  if j.id is null or (private.review_grants(j.owner_id)->j.scope->>'version')::int is distinct from j.permission_version then
    raise exception 'FORBIDDEN';
  end if;
  if j.status <> 'running' or j.lease_token is distinct from token then
    raise exception 'CONFLICT';
  end if;

  select * into s from private.review_input_snapshots where job_id = jid and review_input_snapshots.token = $2;
  if not found or private.review_snapshot_valid(j, s) is not true then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Use the captured relationship set, never a caller-supplied subset.
  spaces := array(select jsonb_object_keys(s.memberships)::uuid);

  select * into p from public.ai_permissions where owner_id = j.owner_id and scope = j.scope for update;
  if not found or not p.enabled or not p.auto_enabled or p.version <> j.permission_version then
    raise exception 'FORBIDDEN';
  end if;

  select * into j
  from public.review_jobs
  where id = jid and lease_token = token and status = 'running' and lease_until > now()
  for update;
  if not found then
    raise exception 'CONFLICT';
  end if;

  if result is null then
    update public.review_jobs set status = 'skipped', lease_token = null, lease_until = null where id = jid;
    return;
  end if;

  foreach rid in array coalesce(spaces, '{}') loop
    perform 1
    from public.relationships r
    join public.relationship_members m on m.relationship_id = r.id
    where r.id = rid and r.status = 'active' and m.user_id = j.owner_id
    for update of r;
    if not found then
      raise exception 'FORBIDDEN';
    end if;
  end loop;

  if j.scope = 'emotion' and cardinality(coalesce(spaces, '{}')) = 0 then
    raise exception 'FORBIDDEN';
  end if;

  insert into public.personal_reviews(
    job_id, owner_id, scope, title, summary, advice, source_count, relationship_ids, period_start, period_end
  )
  values (
    j.id, j.owner_id, j.scope, result->>'title', result->>'summary', result->>'advice',
    item_count, coalesce(spaces, '{}'), j.period_start, j.period_end
  )
  returning id into mid;

  update public.review_jobs
  set status = 'done', lease_token = null, lease_until = null, error_code = null
  where id = jid;

  if mid is not null then
    perform private.record_context('personal_review', mid, j.owner_id, null, s.sources, s.previous_ids);
    perform private.attach_memory_context('personal_review', mid, s.memory_snapshot);
  end if;
end;
$$;

revoke all on function public.finish_review_job(uuid, uuid, jsonb, integer, uuid[]) from public, anon, authenticated;
grant execute on function public.finish_review_job(uuid, uuid, jsonb, integer, uuid[]) to service_role;

-- ============================================================================
-- 10. public.configure_review (flattened from 2 layers)
-- ============================================================================
create or replace function public.configure_review(target_scope text, allow_processing boolean)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  p public.ai_permissions;
  previously_on boolean;
begin
  perform private.lock_ai_state();
  if allow_processing and not exists (select 1 from public.review_runtime where ready) then
    raise exception 'SCHEDULER_UNAVAILABLE';
  end if;

  if uid is null or target_scope is null or target_scope not in ('memo', 'emotion') or allow_processing is null then
    raise exception 'FORBIDDEN';
  end if;

  select auto_enabled into previously_on
  from public.ai_permissions
  where owner_id = uid and scope = target_scope;

  insert into public.ai_permissions(owner_id, scope)
  values (uid, target_scope)
  on conflict do nothing;

  select * into p
  from public.ai_permissions
  where owner_id = uid and scope = target_scope
  for update;

  if p.enabled = allow_processing and p.auto_enabled = allow_processing then
    return;
  end if;

  update public.ai_permissions
  set enabled = allow_processing,
      auto_enabled = allow_processing,
      cadence_days = 14,
      version = version + 1,
      updated_at = now(),
      next_run_at = case
        when allow_processing then private.next_biweekly_review_at(target_scope, now())
        else null
      end,
      processing_since = case
        when allow_processing and coalesce(previously_on, false) is false then clock_timestamp()
        else processing_since
      end
  where owner_id = uid and scope = target_scope;
end;
$$;

revoke all on function public.configure_review(text, boolean) from public, anon, service_role;
grant execute on function public.configure_review(text, boolean) to authenticated;

-- ============================================================================
-- 11. private.capture_personal_memory (flattened from 2 layers)
-- ============================================================================
create or replace function private.capture_personal_memory(
  p_owner uuid,
  p_relationship uuid,
  p_scene text,
  p_expires timestamptz
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  profile_items jsonb := '[]';
  items jsonb := '[]';
  refs jsonb;
  sid uuid;
begin
  if p_scene = 'personal_chat' and p_relationship is not null then
    if not exists (
      select from private.memory_consents c
      where c.owner_id = p_owner and c.enabled
        and ((c.relationship_id is null and c.purpose in ('source_memory', 'profile_memory'))
             or (c.relationship_id = p_relationship and c.purpose = 'space_memory'))
    ) then
      return jsonb_build_object('snapshot_id', null, 'memories', '[]'::jsonb);
    end if;
    items := public.chat_recall_ledger(p_owner, p_relationship);
  else
    if p_scene not in ('personal_chat', 'memo_review', 'emotion_review') then
      raise exception 'FORBIDDEN';
    end if;
    if exists (select 1 from public.deletion_requests where user_id = p_owner) then
      raise exception 'FORBIDDEN';
    end if;

    if exists (
      select 1 from private.memory_consents
      where owner_id = p_owner and relationship_id is null
        and purpose = 'profile_memory' and enabled
        and 'profile_entries' = any(source_tables)
    ) then
      select coalesce(
        jsonb_agg(jsonb_build_object('id', q.id, 'version', q.version, 'field', q.field, 'content', q.content) order by q.field),
        '[]'
      ) into profile_items
      from (
        select distinct m.id, m.version, m.content, e.field
        from private.memory_units m
        join private.memory_sources s on s.memory_id = m.id and s.source_table = 'profile_entries'
        join private.profile_entries e on e.id = s.source_id and e.owner_id = p_owner
        where m.owner_id = p_owner and m.relationship_id is null and m.scope_type = 'personal'
          and m.confirmation_state = 'confirmed' and private.memory_unit_valid(m.id)
          and not exists (select 1 from private.memory_sources other where other.memory_id = m.id and other.source_table <> 'profile_entries')
          and (p_scene = 'personal_chat'
               or (p_scene = 'memo_review' and e.field in ('focus', 'tone', 'avoid'))
               or (p_scene = 'emotion_review' and e.field in ('care', 'tone', 'avoid')))
        order by e.field, m.id limit 5
      ) q;
    end if;

    if p_scene = 'personal_chat' then
      items := profile_items;
    else
      select profile_items || coalesce(
        jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version, 'field', 'inferred', 'content', m.content)),
        '[]'
      ) into items
      from (
        select m.id, m.version, m.content
        from private.memory_units m
        cross join lateral (
          select 1
          where private.memory_unit_valid(m.id)
            and private.portrait_in_scope(m.id, p_owner, null, p_scene)
          offset 0
        ) authorized
        where m.owner_id = p_owner and m.scope_type = 'personal'
          and m.content is not null and m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active'
          and not exists (select from private.memory_sources where memory_id = m.id and source_table = 'profile_entries')
          and exists (select from private.memory_consents where owner_id = p_owner and purpose = 'source_memory' and enabled)
        order by m.updated_at desc, m.id limit 3
      ) m;
    end if;
  end if;

  if jsonb_array_length(items) > 0 then
    select jsonb_agg(jsonb_build_object('id', x->>'id', 'version', x->'version'))
    into refs
    from jsonb_array_elements(items) x;
    insert into private.memory_context_snapshots(owner_id, relationship_id, scene, items, expires_at)
    values (p_owner, p_relationship, p_scene, refs, p_expires)
    returning id into sid;
  end if;

  return jsonb_build_object('snapshot_id', sid, 'memories', items);
end;
$$;

revoke all on function private.capture_personal_memory(uuid, uuid, text, timestamptz) from public, anon, authenticated, service_role;

-- ============================================================================
-- 12. private.enqueue_memory_source (flattened from 2 layers)
-- ============================================================================
create or replace function private.enqueue_memory_source(p_table text, p_source uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  a jsonb;
  rev bigint;
begin
  if p_table = 'profile_entries' then
    perform private.sync_preference(p_source);
    return;
  end if;

  a := private.memory_source_authorization(p_table, p_source);
  if a is null or coalesce(a->>'scope_type', '') <> 'shared' then
    return;
  end if;

  select revision into rev
  from private.source_revisions
  where source_table = p_table and source_id = p_source;

  if exists (
    select 1 from private.memory_units m
    join private.memory_sources ms on ms.memory_id = m.id
    where m.lifecycle_state = 'active' and m.content is not null and m.authorization_snapshot = a
      and ms.source_table = p_table and ms.source_id = p_source and ms.source_version = rev
  ) then
    return;
  end if;

  insert into private.memory_outbox(
    event_type, source_table, source_id, source_version, generation_key, authorization_snapshot
  )
  values (
    'upsert', p_table, p_source, rev,
    p_table || ':' || p_source || ':' || rev || ':' || md5(a::text),
    a
  )
  on conflict do nothing;
end;
$$;

revoke all on function private.enqueue_memory_source(text, uuid) from public, anon, authenticated, service_role;

-- ============================================================================
-- 13. public.manage_memory (flattened from 2 layers)
-- ============================================================================
create or replace function public.manage_memory(p_id uuid, p_action text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  m private.memory_units;
  previous private.memory_units;
  s record;
  uid uuid := auth.uid();
  effective_action text;
begin
  perform private.lock_ai_state();
  select * into m from private.memory_units where id = p_id for update;
  if uid is null or not found or m.owner_id is distinct from uid or m.scope_type <> 'personal' then
    raise exception 'FORBIDDEN';
  end if;

  if p_action = 'restore' then
    if exists (select 1 from public.deletion_requests where user_id = uid) then
      raise exception 'FORBIDDEN';
    end if;
    if m.lifecycle_state <> 'archived'
      or m.content is null
      or exists (select 1 from private.memory_sources where memory_id = p_id and source_table = 'profile_entries')
    then
      raise exception 'STALE_CONTEXT';
    end if;

    update private.memory_units
    set lifecycle_state = 'active',
        version = version + 1,
        updated_at = clock_timestamp(),
        valid_until = case when valid_until is not null and valid_until <= now() then null else valid_until end
    where id = p_id;

    if private.memory_unit_valid(p_id) is not true then
      raise exception 'STALE_CONTEXT';
    end if;

    perform private.invalidate_context('memory', 'memory_units', p_id);
    insert into private.memory_audit(actor_id, operation, memory_id, status)
    values (uid, 'restore', p_id, 'done');
    return;
  end if;

  if p_action = 'replace' then
    if private.memory_unit_valid(p_id) is not true
      or m.related_memory is null
      or m.related_memory_version is null
      or exists (select 1 from private.memory_sources where memory_id = p_id and source_table = 'profile_entries')
    then
      raise exception 'STALE_CONTEXT';
    end if;
    select * into previous from private.memory_units where id = m.related_memory for update;
    if not found or previous.id = m.id or previous.owner_id is distinct from uid
      or previous.scope_type <> m.scope_type
      or previous.relationship_id is distinct from m.relationship_id
      or previous.memory_type <> m.memory_type
      or previous.context_tag is distinct from m.context_tag
      or previous.version <> m.related_memory_version
      or private.memory_unit_valid(previous.id) is not true
      or exists (select 1 from private.memory_sources where memory_id = previous.id and source_table = 'profile_entries')
    then
      raise exception 'STALE_CONTEXT';
    end if;
    perform private.materialize_memory_inputs(p_id);
  end if;

  effective_action := case when p_action = 'replace' then 'confirm' else p_action end;

  if effective_action = 'confirm' then
    if private.memory_unit_valid(p_id) is not true then
      raise exception 'FORBIDDEN';
    end if;
    update private.memory_units
    set confirmation_state = 'confirmed',
        version = version + 1,
        updated_at = clock_timestamp(),
        valid_until = case when memory_type = 'preference' then null else valid_until end
    where id = p_id;
  elsif effective_action = 'archive' then
    update private.memory_units
    set lifecycle_state = 'archived',
        version = version + 1
    where id = p_id;
    perform private.invalidate_context('memory', 'memory_units', p_id);
  elsif effective_action = 'forget' then
    for s in select * from private.memory_sources where memory_id = p_id loop
      insert into private.memory_suppressions(owner_id, source_table, source_id)
      values (uid, s.source_table, s.source_id)
      on conflict do nothing;
      update private.source_revisions
      set forget_epoch = forget_epoch + 1
      where source_table = s.source_table and source_id = s.source_id;
    end loop;
    perform private.invalidate_memory(p_id);
  else
    raise exception 'INVALID_ACTION';
  end if;

  insert into private.memory_audit(actor_id, operation, memory_id, status)
  values (uid, effective_action, p_id, 'done');

  if p_action = 'replace' then
    update private.memory_units
    set lifecycle_state = 'archived',
        version = version + 1,
        operation = 'SUPERSEDE',
        updated_at = clock_timestamp()
    where id = previous.id;
    perform private.invalidate_context('memory', 'memory_units', previous.id);
  end if;
end;
$$;

revoke all on function public.manage_memory(uuid, text) from public, anon, service_role;
grant execute on function public.manage_memory(uuid, text) to authenticated;

-- ============================================================================
-- 14. private.memory_unit_valid (flattened from 2 layers)
-- ============================================================================
create or replace function private.memory_unit_valid(p_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from private.memory_units m
    where m.id = p_id
      and m.lifecycle_state = 'active'
      and m.content is not null
      and (m.valid_until is null or m.valid_until > clock_timestamp())
      and exists (select 1 from private.memory_sources s0 where s0.memory_id = m.id)
      and not exists (
        select 1
        from private.memory_sources s
        where s.memory_id = m.id
          and (
            not exists (
              select 1 from private.source_revisions v
              where v.source_table = s.source_table
                and v.source_id = s.source_id
                and v.revision = s.source_version
                and not v.deleted
            )
            or private.memory_source_authorization(s.source_table, s.source_id)
                 is distinct from coalesce(s.source_authorization, m.authorization_snapshot)
          )
      )
  )
  and (
    not exists (
      select 1 from private.memory_comparison_dependencies d0 where d0.memory_id = p_id
    )
    or not exists (
      with recursive inputs(id, version) as (
        select input_memory_id, input_version
        from private.memory_comparison_dependencies
        where memory_id = p_id
        union
        select e.input_memory_id, e.input_version
        from private.memory_comparison_dependencies e
        join inputs i on e.memory_id = i.id
      )
      select 1
      from inputs i
      where i.id = p_id
        or not exists (
          select 1
          from private.memory_units m
          where m.id = i.id
            and m.version = i.version
            and m.lifecycle_state = 'active'
            and m.content is not null
            and (m.valid_until is null or m.valid_until > clock_timestamp())
            and exists (select 1 from private.memory_sources s0 where s0.memory_id = m.id)
            and not exists (
              select 1
              from private.memory_sources s
              where s.memory_id = m.id
                and (
                  not exists (
                    select 1 from private.source_revisions v
                    where v.source_table = s.source_table
                      and v.source_id = s.source_id
                      and v.revision = s.source_version
                      and not v.deleted
                  )
                  or private.memory_source_authorization(s.source_table, s.source_id)
                       is distinct from coalesce(s.source_authorization, m.authorization_snapshot)
                )
            )
        )
    )
  );
$$;

revoke all on function private.memory_unit_valid(uuid) from public, anon, authenticated, service_role;

-- ============================================================================
-- 15. public.get_negotiation_detail (flattened from 2 layers)
-- ============================================================================
create or replace function public.get_negotiation_detail(p_negotiation_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  n public.negotiations;
  c_row jsonb;
  revision uuid;
  attempts int;
  shareable boolean;
  peer_brief jsonb;
begin
  select * into n from public.negotiations where id = p_negotiation_id;
  if uid is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;

  if (n.expires_at <= clock_timestamp() and n.status in ('INVITED', 'COLLECTING', 'READY', 'GENERATING', 'PROPOSAL_PENDING'))
    or (n.status = 'GENERATING' and (n.generation_started_at is null or n.generation_started_at <= now() - interval '2 minutes'))
  then
    perform private.reconcile_negotiation(n.id);
    select * into n from public.negotiations where id = p_negotiation_id;
    if not found then
      raise exception 'FORBIDDEN';
    end if;
  end if;

  select count(*) into attempts
  from private.negotiation_charges q
  where q.negotiation_id = n.id and q.version = n.current_version;

  shareable := n.expires_at > clock_timestamp()
    and n.status in ('COLLECTING', 'READY', 'GENERATING', 'PROPOSAL_PENDING', 'AGREED');

  select
    jsonb_build_object(
      'private_draft', c.private_draft,
      'approved_at', c.approved_at,
      'revoked_at', c.revoked_at,
      'consent_version', c.consent_version,
      'share_with_peer', case when shareable then c.share_with_peer else false end,
      'share_original', c.share_with_peer and c.share_original and shareable,
      'brief_revision', c.brief_revision
    ),
    c.brief_revision
  into c_row, revision
  from public.negotiation_contributions c
  where c.negotiation_id = n.id and c.user_id = uid;

  peer_brief := public.get_peer_shared_brief(n.id);
  if not shareable then
    peer_brief := peer_brief || jsonb_build_object('hasSubmitted', false, 'shared', false, 'brief', null);
  end if;

  return jsonb_build_object(
    'n', jsonb_build_object(
      'id', n.id,
      'relationship_id', n.relationship_id,
      'created_by', n.created_by,
      'topic', n.topic,
      'status', n.status,
      'current_version', n.current_version,
      'created_at', n.created_at,
      'expires_at', n.expires_at,
      'shareable', shareable,
      'retry_required', attempts > 0,
      'attempt_count', attempts
    ),
    'c', c_row,
    'contributionVersions', coalesce((
      select jsonb_agg(
        jsonb_build_object('version', h.version, 'brief', h.brief, 'original_brief', h.original_brief, 'created_at', h.created_at)
        order by h.version
      )
      from public.contribution_versions h
      where h.negotiation_id = n.id and h.user_id = uid
    ), '[]'::jsonb),
    'proposals', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'id', p.id, 'version', p.version, 'title', p.title,
          'description', p.description, 'rationale_public', p.rationale_public,
          'tasks_json', p.tasks_json, 'status', p.status
        )
        order by p.version
      )
      from public.proposals p
      where p.negotiation_id = n.id
    ), '[]'::jsonb),
    'votes', coalesce((
      select jsonb_agg(jsonb_build_object('proposal_id', v.proposal_id, 'user_id', v.user_id, 'decision', v.decision))
      from public.proposal_votes v
      join public.proposals p on p.id = v.proposal_id
      where p.negotiation_id = n.id
    ), '[]'::jsonb),
    'peerBrief', peer_brief
  );
end;
$$;

revoke all on function public.get_negotiation_detail(uuid) from public, anon, service_role;
grant execute on function public.get_negotiation_detail(uuid) to authenticated;

-- ============================================================================
-- 16. public.purge_memory_batch & public.prune_retention_backlog (flattened)
-- ============================================================================
create or replace function public.purge_memory_batch(p_limit integer default 100)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  e record;
  n integer := 0;
begin
  perform private.lock_ai_state();
  for e in
    select * from private.memory_outbox
    where event_type = 'purge' and status = 'pending'
    order by created_at, id
    for update skip locked
    limit least(greatest(p_limit, 0), 500)
  loop
    delete from private.memory_units where id = e.memory_id;
    update private.memory_outbox set status = 'done' where id = e.id;
    n := n + 1;
  end loop;
  perform private.prune_history_page();
  perform private.prune_deleted_chat_context(p_limit);
  perform private.prune_skipped_review_inputs(p_limit);
  return n;
end;
$$;

revoke all on function public.purge_memory_batch(integer) from public, anon, authenticated;
grant execute on function public.purge_memory_batch(integer) to service_role;

create or replace function public.prune_retention_backlog()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  archived integer;
  cleared integer;
  purged integer := 0;
  e record;
begin
  perform private.lock_ai_state();
  select archived_count, cleared_count into archived, cleared from private.maintain_retention_page();
  for e in
    select * from private.memory_outbox
    where event_type = 'purge' and status = 'pending'
    order by created_at, id
    for update skip locked
    limit 100
  loop
    delete from private.memory_units where id = e.memory_id;
    update private.memory_outbox set status = 'done' where id = e.id;
    purged := purged + 1;
  end loop;
  return archived + cleared + purged + private.prune_history_page();
end;
$$;

revoke all on function public.prune_retention_backlog() from public, anon, authenticated;
grant execute on function public.prune_retention_backlog() to service_role;

-- ============================================================================
-- 17. public.apply_memory_consents & public.set_memory_consent (flattened)
-- ============================================================================
create or replace function public.apply_memory_consents(p_owner uuid, p_changes jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  item jsonb;
  rel uuid;
  scope text;
  c private.memory_consents;
  sources text[];
  changes jsonb;
  enabled_now boolean;
  t timestamptz;
  starts jsonb;
  cutoff timestamptz;
begin
  perform private.check_settings_batch(p_owner, p_changes);
  perform private.lock_ai_state();

  for item in select value from jsonb_array_elements(p_changes) loop
    rel := (item->>'relationship_id')::uuid;
    scope := item->>'scope';
    select * into c
    from private.memory_consents
    where owner_id = p_owner and purpose = scope and relationship_id is not distinct from rel
    for update;

    if coalesce(c.version, 0) <> (item->>'expected_version')::bigint then
      raise exception 'SETTINGS_CONFLICT';
    end if;

    if scope = 'source_memory' and rel is null then
      changes := item->'sources';
      if jsonb_typeof(changes) is distinct from 'object' or changes = '{}'
        or exists (
          select from jsonb_each(changes)
          where key not in ('private_notes', 'personal_items') or jsonb_typeof(value) <> 'boolean'
        )
      then
        raise exception 'INVALID_SETTINGS';
      end if;
      sources := array(
        select s from unnest(array['personal_items', 'private_notes']) s
        where coalesce((changes->>s)::boolean, c.enabled and s = any(c.source_tables), false)
      );
      enabled_now := cardinality(sources) > 0;
    elsif scope = 'space_memory' and rel is not null and jsonb_typeof(item->'enabled') = 'boolean' then
      enabled_now := (item->>'enabled')::boolean;
      sources := array['relationship_wish_cards', 'lightweight_agreements', 'proposals'];
    else
      raise exception 'INVALID_SETTINGS';
    end if;

    if uid is null or enabled_now is null
      or (rel is not null and not private.is_member(rel))
      or (enabled_now and exists (select 1 from public.deletion_requests where user_id = uid))
    then
      raise exception 'FORBIDDEN';
    end if;

    t := clock_timestamp();
    if enabled_now and cardinality(sources) = 0 then
      raise exception 'INVALID_CONSENT_RANGE';
    end if;

    starts := '{}'::jsonb;
    if enabled_now and scope = 'source_memory' then
      select coalesce(
        jsonb_object_agg(
          s,
          coalesce(
            case when c.enabled and s = any(c.source_tables) then coalesce((c.source_since->>s)::timestamptz, c.since_at) end,
            t
          )
        ),
        '{}'
      ) into starts
      from unnest(sources) s;
      select min(value::timestamptz) into cutoff from jsonb_each_text(starts);
    else
      cutoff := t;
    end if;

    if c.id is not null then
      update private.memory_consents
      set enabled = enabled_now,
          source_tables = sources,
          is_default = false,
          source_since = case when scope = 'source_memory' and enabled_now then starts else source_since end,
          since_at = case when enabled_now then cutoff else since_at end
      where id = c.id
      returning * into c;
    else
      insert into private.memory_consents(owner_id, relationship_id, purpose, enabled, source_tables, since_at, source_since)
      values (uid, rel, scope, enabled_now, sources, cutoff, starts)
      returning * into c;
    end if;

    if enabled_now and scope = 'space_memory' then
      perform private.enqueue_memory_source(v.source_table, v.source_id)
      from private.source_revisions v
      where relationship_id = rel
        and source_table in ('lightweight_agreements', 'proposals')
        and not deleted;
    end if;

    insert into private.memory_audit(actor_id, operation, purpose, status)
    values (uid, 'consent', scope, 'updated');
  end loop;
end;
$$;

revoke all on function public.apply_memory_consents(uuid, jsonb) from public, anon, service_role;
grant execute on function public.apply_memory_consents(uuid, jsonb) to authenticated;

create or replace function public.set_memory_consent(
  p_purpose text,
  p_enabled boolean,
  p_relationship uuid default null::uuid,
  p_sources text[] default '{}'::text[],
  p_since timestamptz default null::timestamptz
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  c private.memory_consents;
  t timestamptz := clock_timestamp();
  starts jsonb := '{}';
  cutoff timestamptz;
begin
  if p_enabled is null then
    raise exception 'FORBIDDEN';
  end if;
  if p_purpose = 'cross_user_advice' then
    if not private.is_member(p_relationship) then
      raise exception 'FORBIDDEN';
    end if;
    perform public.set_advice_setting(p_relationship, p_enabled);
    return jsonb_build_object('enabled', p_enabled);
  end if;

  perform private.lock_ai_state();
  if uid is null or p_purpose is null
    or p_purpose not in ('profile_memory', 'source_memory', 'space_memory', 'cross_user_advice', 'negotiation_profile')
    or p_sources is null
    or not p_sources <@ array['private_notes', 'personal_items', 'relationship_wish_cards', 'profile_entries', 'lightweight_agreements', 'proposals']::text[]
    or (p_purpose not in ('profile_memory', 'source_memory') and p_relationship is null)
    or (p_purpose = 'source_memory' and (p_relationship is not null or not p_sources <@ array['personal_items', 'private_notes']::text[]))
    or (p_purpose = 'space_memory' and not p_sources <@ array['relationship_wish_cards', 'lightweight_agreements', 'proposals']::text[])
  then
    raise exception 'FORBIDDEN';
  end if;
  if p_relationship is not null and not private.is_member(p_relationship) then
    raise exception 'FORBIDDEN';
  end if;
  if p_enabled and exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  if p_enabled and (cardinality(p_sources) = 0 or p_since > t) then
    raise exception 'INVALID_CONSENT_RANGE';
  end if;

  select * into c
  from private.memory_consents
  where owner_id = uid and purpose = p_purpose and relationship_id is not distinct from p_relationship;

  if p_enabled and p_purpose = 'source_memory' then
    select coalesce(
      jsonb_object_agg(
        s,
        coalesce(
          p_since,
          case when c.enabled and s = any(c.source_tables) then coalesce((c.source_since->>s)::timestamptz, c.since_at) end,
          t
        )
      ),
      '{}'
    ) into starts
    from unnest(p_sources) s;
    select min(value::timestamptz) into cutoff from jsonb_each_text(starts);
  else
    cutoff := coalesce(p_since, t);
  end if;

  if c.id is not null then
    update private.memory_consents
    set enabled = p_enabled,
        source_tables = p_sources,
        is_default = false,
        source_since = case when p_purpose = 'source_memory' and p_enabled then starts else source_since end,
        since_at = case when p_enabled then cutoff else since_at end
    where id = c.id
    returning * into c;
  else
    insert into private.memory_consents(owner_id, relationship_id, purpose, enabled, source_tables, since_at, source_since)
    values (uid, p_relationship, p_purpose, p_enabled, p_sources, cutoff, starts)
    returning * into c;
  end if;

  if p_enabled and p_purpose = 'space_memory' then
    perform private.enqueue_memory_source(v.source_table, v.source_id)
    from private.source_revisions v
    where relationship_id = p_relationship
      and source_table in ('lightweight_agreements', 'proposals')
      and not deleted;
  end if;

  insert into private.memory_audit(actor_id, operation, purpose, status)
  values (uid, 'consent', p_purpose, 'updated');

  return jsonb_build_object('id', c.id, 'version', c.version, 'enabled', c.enabled);
end;
$$;

-- Keep legacy set_memory_consent revoked from all non-admin roles.
revoke all on function public.set_memory_consent(text, boolean, uuid, text[], timestamptz) from public, anon, authenticated, service_role;

-- ============================================================================
-- 18. Drop all 37 intermediate Matryoshka wrapper functions
-- ============================================================================
drop function if exists private.execute_account_deletion_086(uuid);
drop function if exists private.execute_account_deletion_before_solo(uuid);
drop function if exists private.execute_account_deletion_before_p4(uuid);
drop function if exists private.execute_account_deletion_p2(uuid);
drop function if exists private.execute_account_deletion_p1(uuid);
drop function if exists private.execute_account_deletion_p0b(uuid);
drop function if exists private.execute_account_deletion_p0a(uuid);
drop function if exists private.execute_account_deletion_pre_p0(uuid);

drop function if exists private.memory_source_authorization_before_chat(text, uuid);
drop function if exists private.memory_source_authorization_before_defaults(text, uuid);
drop function if exists private.memory_source_authorization_p3_sources(text, uuid);
drop function if exists private.memory_source_authorization_p2(text, uuid);
drop function if exists private.memory_source_authorization_p0(text, uuid);

drop function if exists private.erase_private_data_p0b();
drop function if exists private.erase_private_data_p0a();
drop function if exists private.erase_private_data_pre_p0();

drop function if exists private.negotiation_action_168(text, jsonb);
drop function if exists private.negotiation_action_before_companion(text, jsonb);
drop function if exists private.negotiation_action_pre_p3(text, jsonb);

drop function if exists private.relationship_action_171(text, jsonb);
drop function if exists private.relationship_action_before_companion(text, jsonb);
drop function if exists private.relationship_action_pre_p0(text, jsonb);

drop function if exists private.wish_card_action_before_companion(text, jsonb);
drop function if exists private.wish_card_action_pre_p0(text, jsonb);

drop function if exists private.generation_action_168(text, uuid, uuid, integer, uuid, jsonb);
drop function if exists private.generation_action_p2(text, uuid, uuid, integer, uuid, jsonb);

drop function if exists private.claim_review_job_before_defaults();
drop function if exists private.claim_review_job_pre_p0();
drop function if exists private.finish_review_job_pre_p0(uuid, uuid, jsonb, integer, uuid[]);
drop function if exists private.configure_review_before_defaults(text, boolean);

drop function if exists private.capture_personal_memory_p2(uuid, uuid, text, timestamptz);
drop function if exists private.enqueue_memory_source_p0(text, uuid);
drop function if exists private.manage_memory_p2(uuid, text);
drop function if exists private.memory_unit_valid_before_comparisons(uuid);
drop function if exists private.negotiation_detail_084(uuid);
drop function if exists private.purge_memory_batch_pre_retention(integer);
drop function if exists private.set_memory_consent_before_p4(text, boolean, uuid, text[], timestamptz);

commit;
