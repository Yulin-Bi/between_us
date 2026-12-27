-- Preserve historical agreements. An invitation to a former member cannot
-- turn into a new two-person agreement once the pair is locked.
begin;
set local lock_timeout='5s';
select private.lock_ai_state();

create function private.close_former_invitations() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  update public.relationship_wish_cards set status='withdrawn', updated_at=now()
    where relationship_id=new.id and kind='invitation' and status in ('sent','revise');
  return null;
end $$;
revoke all on function private.close_former_invitations() from public,anon,authenticated,service_role;
create trigger close_former_invitations after update of pairing_locked on public.relationships
  for each row when (new.pairing_locked and not old.pairing_locked)
  execute function private.close_former_invitations();
update public.relationship_wish_cards c set status='withdrawn', updated_at=now()
  from public.relationships r where r.id=c.relationship_id and r.pairing_locked
    and c.kind='invitation' and c.status in ('sent','revise');

create or replace function private.wish_card_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  res jsonb;
  cid uuid;
  c public.relationship_wish_cards;
  is_comp boolean := false;
  mango uuid := private.mango_companion_id();
  aid uuid;
begin
  if action in ('reply','repropose','withdraw','respond') then
    perform private.lock_ai_state();
    select * into c from public.relationship_wish_cards where id=(payload->>'cardId')::uuid;
    if found and c.kind='invitation' then
      if auth.uid() is null or not private.is_member(c.relationship_id)
        or (action='reply' and c.recipient_id<>auth.uid())
        or (action in ('withdraw','repropose') and c.sender_id<>auth.uid())
      then raise exception 'FORBIDDEN'; end if;
      if not exists(select from public.relationships r where r.id=c.relationship_id
           and r.status='active' and not r.pairing_locked)
        or (select count(*) from public.relationship_members m where m.relationship_id=c.relationship_id
             and m.user_id in (c.recipient_id,c.sender_id))<>2
      then raise exception 'FORBIDDEN'; end if;
      -- Two devices may have requested different adjustments to the same
      -- invitation. Only an identical note is a replay of this decision.
      if action='reply' and c.status='revise' and payload->>'decision'='revise'
         and nullif(btrim(payload->>'note'),'') is distinct from (
           select r.content from public.wish_card_replies r
           where r.card_id=c.id and r.author_id=c.recipient_id
             and r.adjustment_round=c.adjustment_round and r.created_at=c.updated_at
           order by r.id limit 1
         ) then raise exception 'CONFLICT'; end if;
      -- The one-step repeat of a decision is a successful read-only replay.
      if (payload->>'expectedRevision')::bigint is distinct from c.revision then
        if (payload->>'expectedRevision')::bigint=c.revision-1 and (
          (action='reply' and c.status in ('accepted','declined','revise') and payload->>'decision'=c.status)
          or (action='withdraw' and c.status='withdrawn'))
        then return jsonb_build_object('id',c.id); end if;
        raise exception 'CONFLICT';
      end if;
    end if;
  end if;
  res := private.wish_card_action_before_companion(action, payload);
  cid := coalesce((res->>'id')::uuid, (payload->>'cardId')::uuid);
  if cid is null then
    return res;
  end if;

  select * into c from public.relationship_wish_cards where id = cid;
  if not found then
    return res;
  end if;

  select r.is_companion into is_comp
  from public.relationships r
  where r.id = c.relationship_id;

  if coalesce(is_comp, false) is not true then
    return res;
  end if;

  -- User sent a card to Mango: instant curated warm reply (message) or auto-accept into agreements (invitation).
  if action = 'send' and c.recipient_id = mango then
    if c.kind = 'message' then
      if not exists (select 1 from public.wish_card_replies where card_id = cid) then
        insert into public.wish_card_replies (card_id, author_id, content)
        values (cid, mango, private.mango_warm_reply(c.public_content));
      end if;
    elsif c.kind = 'invitation' and c.status = 'sent' then
      update public.relationship_wish_cards
      set status = 'accepted', updated_at = now()
      where id = cid;
      insert into public.lightweight_agreements (card_id, relationship_id, title, sender_done, recipient_done)
      values (cid, c.relationship_id, c.public_content, false, true)
      on conflict (card_id) do update set recipient_done = true
      returning id into aid;
      res := res || jsonb_build_object('agreementId', aid, 'autoAccepted', true);
    end if;
  elsif action = 'reply' and c.sender_id = mango and (payload->>'decision') = 'accepted' then
    -- User accepted Mango's proactive invitation: Mango's side is pre-marked done so user's single check finishes it.
    update public.lightweight_agreements
    set sender_done = true
    where card_id = cid;
  end if;

  return res;
end;
$$;

-- Preserve replay of a claimant's exact request ID. A different request must
-- acknowledge the number of attempts it saw. Auto-start always supplies zero.
drop function public.start_negotiation_generation(uuid,uuid,int,uuid);
create or replace function public.start_negotiation_generation(
  actor uuid, nid uuid, version int, request_id uuid, expected_attempts int default 0
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  n public.negotiations;
  data jsonb;
  usage private.ai_usage;
  charge private.negotiation_charges;
  is_recovery boolean;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id = nid;
  if actor is null or request_id is null or not found
    or not exists (select from public.relationship_members where relationship_id=n.relationship_id and user_id=actor)
    or exists (select from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id
               where r.relationship_id=n.relationship_id) then raise exception 'FORBIDDEN'; end if;
  select * into charge from private.negotiation_charges q where q.owner_id=actor and q.request_id=$4;
  if found then
    if charge.negotiation_id<>nid or charge.version<>version then raise exception 'CONFLICT'; end if;
    return jsonb_build_object('existing',true);
  end if;
  if n.current_version is distinct from version or n.expires_at <= clock_timestamp() then raise exception 'CONFLICT'; end if;
  if expected_attempts is distinct from (select count(*)::int from private.negotiation_charges q
      where q.negotiation_id=nid and q.version=$3) then raise exception 'CONFLICT'; end if;
  perform private.reconcile_negotiation(nid);
  -- Rebuild all consent and memory snapshots under a fresh fencing token.
  data := private.generation_action('claim',actor,nid,version,request_id);
  if coalesce((data->>'existing')::boolean,false) then return data; end if;
  update private.negotiation_charges q set recoverable=false
    where q.negotiation_id=nid and q.version=$3 and q.recoverable;
  is_recovery := found;
  if not is_recovery then
    insert into private.ai_usage(user_id,calls,last_call) values(actor,0,now()-interval '1 minute') on conflict do nothing;
    select * into usage from private.ai_usage u where u.user_id=actor and u.day=current_date for update;
    if usage.calls>=30 or usage.last_call>now()-interval '5 seconds' then raise exception 'RATE_LIMITED'; end if;
    update private.ai_usage u set calls=u.calls+1,last_call=now() where u.user_id=actor and u.day=current_date;
  end if;
  insert into private.negotiation_charges(owner_id,request_id,negotiation_id,version,recovery)
    values(actor,request_id,nid,version,is_recovery);
  return data;
end $$;
revoke all on function public.start_negotiation_generation(uuid,uuid,int,uuid,int) from public,anon,authenticated;
grant execute on function public.start_negotiation_generation(uuid,uuid,int,uuid,int) to service_role;

-- Keep the published notification scoped to the negotiation. A vote need
-- not change its status (first acceptance). Never publish private drafts.
create function private.signal_proposal_vote() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  update public.negotiations n set activity_revision=n.activity_revision+1
  from public.proposals p where p.id=new.proposal_id and p.negotiation_id=n.id;
  return null;
end $$;
revoke all on function private.signal_proposal_vote() from public,anon,authenticated,service_role;
create trigger signal_proposal_vote after insert or update of decision on public.proposal_votes
  for each row execute function private.signal_proposal_vote();

-- One small clock per space. A second page never needs all prior pages
-- reloaded merely because a polling tick or network transition occurred.
alter table public.relationships add column agenda_revision bigint not null default 0;
create function private.touch_agenda() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  update public.relationships set agenda_revision=agenda_revision+1
    where id=case when tg_op='DELETE' then old.relationship_id else new.relationship_id end;
  return null;
end $$;
revoke all on function private.touch_agenda() from public,anon,authenticated,service_role;
create trigger touch_agenda after insert or update or delete on public.negotiations
  for each row execute function private.touch_agenda();
create trigger touch_agenda after insert or update of sender_done,recipient_done or delete on public.lightweight_agreements
  for each row execute function private.touch_agenda();
create trigger touch_agenda after insert or update or delete on public.shared_tasks
  for each row execute function private.touch_agenda();

create index negotiation_open_window on public.negotiations(relationship_id,expires_at)
  where status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING');
create function public.agenda_clock(p_relationship uuid) returns text
language sql stable security invoker set search_path='' as $$
  select concat_ws('/',r.agenda_revision,
    (select min(t.expires_at) from public.negotiations t where t.relationship_id=r.id
      and t.status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING') and t.expires_at>now()),
    (select min(t.generation_started_at) from public.negotiations t where t.relationship_id=r.id
      and t.status='GENERATING' and t.generation_started_at>now()-interval '2 minutes'))
  from public.relationships r where r.id=p_relationship and r.status='active';
$$;
revoke all on function public.agenda_clock(uuid) from public,anon,service_role;
grant execute on function public.agenda_clock(uuid) to authenticated;

-- The badge and pending filter use the very same scope, version and votes.
create view public.negotiation_attention with (security_invoker=true) as
select t.* from public.negotiation_topics t where t.expires_at>now() and (
  (t.status='INVITED' and t.created_by<>(select auth.uid()))
  or (t.status='COLLECTING' and not exists(
    select from public.negotiation_contributions c where c.negotiation_id=t.id
    and c.user_id=(select auth.uid()) and c.consent_version=t.current_version
    and c.approved_at is not null and c.revoked_at is null))
  or t.status='READY'
  or (t.status='PROPOSAL_PENDING' and exists(
    select from public.proposals p where p.negotiation_id=t.id and p.version=t.current_version
      and p.status='pending' and not exists(select from public.proposal_votes v where v.proposal_id=p.id and v.user_id=(select auth.uid()))))
);
revoke all on public.negotiation_attention from public,anon,authenticated,service_role;
grant select on public.negotiation_attention to authenticated;

create or replace function public.space_cards(p_ids uuid[]) returns jsonb
language sql stable security invoker set search_path='' as $$
 select coalesce(jsonb_object_agg(r.id,public.get_space_summary(r.id) || jsonb_build_object(
   'peerAvatar',(select coalesce(p.avatar,0) from public.relationship_members rm
      left join public.profiles p on p.id=rm.user_id where rm.relationship_id=r.id
      and rm.user_id<>(select auth.uid()) limit 1),
   'alerts',(select count(*) from public.negotiation_attention t where t.relationship_id=r.id)
  )), '{}')
 from public.relationships r where r.id=any(p_ids) and r.status='active'
 and exists(select from public.relationship_members rm where rm.relationship_id=r.id and rm.user_id=(select auth.uid()));
$$;

create function public.list_negotiation_topics(p_relationship uuid, p_pending boolean default false,
  p_before_at timestamptz default null,p_before_id uuid default null, p_limit integer default 21)
returns jsonb language sql stable security invoker set search_path='' as $$
  with candidates as not materialized (
    select * from public.negotiation_topics where not p_pending and relationship_id=p_relationship
    union all
    select * from public.negotiation_attention where p_pending and relationship_id=p_relationship
  ), page as (
    select * from candidates
    where p_before_at is null or (created_at,id)<(p_before_at,p_before_id)
    order by created_at desc,id desc limit greatest(1,least(coalesce(p_limit,21),51))
  ), awaiting as materialized (
    select * from public.negotiation_attention where relationship_id=p_relationship and p_before_at is null
  )
  select jsonb_build_object(
    'items',coalesce((select jsonb_agg(page order by created_at desc,id desc) from page),'[]'),
    'attention',(select to_jsonb(t) from awaiting t order by
      case t.status when 'PROPOSAL_PENDING' then 1 when 'INVITED' then 2 else 3 end,
      t.created_at desc,t.id desc limit 1),
    'pendingCount',(select count(*) from awaiting),
    'clock',case when p_before_at is null then public.agenda_clock(p_relationship) end);
$$;
revoke all on function public.list_negotiation_topics(uuid,boolean,timestamptz,uuid,int) from public,anon,service_role;
grant execute on function public.list_negotiation_topics(uuid,boolean,timestamptz,uuid,int) to authenticated;

create or replace function public.list_relationship_agreements(
  p_relationship uuid, p_filter text default 'ongoing', p_before_at timestamptz default null,
  p_before_origin text default null, p_before_id uuid default null, p_limit integer default 31
) returns jsonb language sql stable security invoker set search_path='' as $$
  with agreements as not materialized (
    select t.id,t.title,'decision'::text as origin,t.created_at,t.status='done' as done,
      t.status='done' as mine,null::boolean as peer,null::uuid as card_id,null::uuid as negotiation_id
    from public.shared_tasks t where t.relationship_id=p_relationship
    union all
    select a.id,a.title,'card',a.created_at,a.sender_done and a.recipient_done,
      case when c.sender_id=auth.uid() then a.sender_done when c.recipient_id=auth.uid() then a.recipient_done end,
      case when c.sender_id=auth.uid() then a.recipient_done when c.recipient_id=auth.uid() then a.sender_done end,
      a.card_id,null::uuid
    from public.lightweight_agreements a join public.relationship_wish_cards c
      on c.id=a.card_id and c.relationship_id=a.relationship_id where a.relationship_id=p_relationship
    union all
    select n.id,'完成了关于「'||n.topic||'」的协商','negotiation',n.created_at,true,null::boolean,null::boolean,null::uuid,n.id
    from public.negotiations n where n.relationship_id=p_relationship and n.status='AGREED'
  ), page as (
    select * from agreements
    where (p_filter='all' or (p_filter='negotiation' and origin='negotiation')
      or (p_filter='done' and done and origin<>'negotiation') or (p_filter='ongoing' and not done))
      and (p_before_at is null or (created_at,origin,id)<(p_before_at,p_before_origin,p_before_id))
    order by created_at desc,origin desc,id desc
    limit greatest(1,least(coalesce(p_limit,31),101))
  )
  select jsonb_build_object(
    'clock',case when p_before_at is null then public.agenda_clock(p_relationship) end,
    'items',coalesce((select jsonb_agg(to_jsonb(page) order by created_at desc,origin desc,id desc) from page),'[]'::jsonb),
    'counts',case when p_before_at is null then (
      select jsonb_build_object('ongoing',count(*) filter(where not done),
        'done',count(*) filter(where done and origin<>'negotiation'),
        'negotiation',count(*) filter(where origin='negotiation')) from agreements
    ) end
  );
$$;
notify pgrst,'reload schema';
commit;
