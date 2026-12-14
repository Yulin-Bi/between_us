-- Negotiation lifecycle, independent agreement tabs and per-round invitation notes.
begin;
set local lock_timeout = '3s';

-- One replacement claim per abandoned version can reuse the original debit.
-- An explicit provider failure is still a paid attempt (050). Replaying any
-- request ID never calls the provider again, including after lease recovery.
alter table private.negotiation_charges
  add column recoverable boolean not null default false,
  add column recovery boolean not null default false;
create index negotiation_charge_version
  on private.negotiation_charges(negotiation_id, version);
create unique index negotiation_recovery_once
  on private.negotiation_charges(negotiation_id, version) where recovery;

create function private.reconcile_negotiation(p_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare n public.negotiations;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id = p_id for update;
  if not found or n.status not in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING') then
    return;
  end if;
  if n.expires_at <= now() then
    update public.negotiations set status = 'EXPIRED', generation_id = null, generation_started_at = null
      where id = p_id;
    update public.negotiation_contributions
      set revoked_at = now(), approved_at = null, approved_brief = null, share_with_peer = false
      where negotiation_id = p_id;
    update public.proposals set status = 'invalidated'
      where negotiation_id = p_id and status = 'pending';
  elsif n.status = 'GENERATING' and
        (n.generation_started_at is null or n.generation_started_at <= now() - interval '2 minutes') then
    update private.negotiation_charges q set recoverable = true
      where q.request_id = n.generation_id and q.negotiation_id = p_id and q.version = n.current_version
        and not exists (select 1 from private.negotiation_charges c
          where c.negotiation_id = p_id and c.version = n.current_version and c.recovery);
    update public.negotiations set status = 'READY', generation_id = null, generation_started_at = null
      where id = p_id;
  end if;
end $$;
revoke all on function private.reconcile_negotiation(uuid) from public, anon, authenticated, service_role;

create or replace function public.start_negotiation_generation(
  actor uuid, nid uuid, version int, request_id uuid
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
  if n.current_version is distinct from version or n.expires_at <= now() then raise exception 'CONFLICT'; end if;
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
revoke all on function public.start_negotiation_generation(uuid,uuid,int,uuid) from public,anon,authenticated;
grant execute on function public.start_negotiation_generation(uuid,uuid,int,uuid) to service_role;

-- Preserve the exact member-only projection and original-text controls of 084.
alter function public.get_negotiation_detail(uuid) rename to negotiation_detail_084;
alter function public.negotiation_detail_084(uuid) set schema private;
revoke all on function private.negotiation_detail_084(uuid) from public,anon,authenticated,service_role;
create function public.get_negotiation_detail(p_negotiation_id uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare n public.negotiations; detail jsonb;
begin
  select * into n from public.negotiations where id = p_negotiation_id;
  if auth.uid() is null or not found or not private.is_member(n.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;
  -- Current, healthy negotiations are read without taking the global write gate.
  if (n.expires_at <= now() and n.status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING'))
     or (n.status='GENERATING' and (n.generation_started_at is null or n.generation_started_at <= now() - interval '2 minutes')) then
    perform private.reconcile_negotiation(n.id);
  end if;
  detail := private.negotiation_detail_084(n.id);
  return jsonb_set(detail,'{n}',(detail->'n') || jsonb_build_object(
    'created_at',n.created_at, 'expires_at',n.expires_at,
    'retry_required',exists(select from private.negotiation_charges c where c.negotiation_id=n.id
      and c.version=(detail#>>'{n,current_version}')::int)
  ));
end $$;
revoke all on function public.get_negotiation_detail(uuid) from public, anon, service_role;
grant execute on function public.get_negotiation_detail(uuid) to authenticated;

-- List and badge reads never need a write lock or a client clock. Opening a
-- stale detail persists the transition and fences any late worker response.
create view public.negotiation_topics with (security_invoker=true) as
select id,relationship_id,created_by,topic,current_version,created_at,expires_at,
  case when expires_at<=now() and status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING')
         then 'EXPIRED'
       when status='GENERATING' and (generation_started_at is null or generation_started_at<=now()-interval '2 minutes')
         then 'READY'
       else status end as status
from public.negotiations;
revoke all on public.negotiation_topics from public,anon,authenticated;
grant select on public.negotiation_topics to authenticated;

create or replace function public.space_cards(p_ids uuid[]) returns jsonb
language sql stable security invoker set search_path='' as $$
 select coalesce(jsonb_object_agg(r.id,public.get_space_summary(r.id) || jsonb_build_object(
   'peerAvatar',(select coalesce(p.avatar,0) from public.relationship_members rm
      left join public.profiles p on p.id=rm.user_id where rm.relationship_id=r.id
      and rm.user_id<>(select auth.uid()) limit 1),
   'alerts',(select count(*) from public.negotiation_topics t
     where t.relationship_id=r.id and t.expires_at>now() and (
       (t.status='INVITED' and t.created_by<>(select auth.uid()))
       or (t.status='COLLECTING' and not exists(
         select from public.negotiation_contributions c where c.negotiation_id=t.id
         and c.user_id=(select auth.uid()) and c.consent_version=t.current_version
         and c.approved_at is not null and c.revoked_at is null))
       or t.status='READY'
       or (t.status='PROPOSAL_PENDING' and exists(
         select from public.proposals p where p.negotiation_id=t.id and p.version=t.current_version
           and not exists(select from public.proposal_votes v where v.proposal_id=p.id and v.user_id=(select auth.uid()))))
     ))
  )), '{}')
 from public.relationships r where r.id=any(p_ids) and r.status='active'
 and exists(select from public.relationship_members rm where rm.relationship_id=r.id and rm.user_id=(select auth.uid()));
$$;

-- One counter per filter, with negotiated outcomes independent of actionable rows.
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
    'items',coalesce((select jsonb_agg(to_jsonb(page) order by created_at desc,origin desc,id desc) from page),'[]'::jsonb),
    'counts',case when p_before_at is null then (
      select jsonb_build_object('ongoing',count(*) filter(where not done),
        'done',count(*) filter(where done and origin<>'negotiation'),
        'negotiation',count(*) filter(where origin='negotiation')) from agreements
    ) end
  );
$$;

-- Every adjustment starts its own round, including when the recipient sends
-- no note. Existing rows retain a NULL round and use 021's transaction timestamp.
alter table public.relationship_wish_cards add column adjustment_round uuid;
alter table public.wish_card_replies add column adjustment_round uuid;
create function private.invitation_round() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  if tg_table_name='relationship_wish_cards' then
    if new.kind='invitation' and new.status='revise' and old.status='sent' then
      new.adjustment_round := gen_random_uuid();
    end if;
  else
    select c.adjustment_round into new.adjustment_round
      from public.relationship_wish_cards c
      where c.id=new.card_id and c.kind='invitation' and c.status='revise' and c.recipient_id=new.author_id;
  end if;
  return new;
end $$;
revoke all on function private.invitation_round() from public,anon,authenticated,service_role;
create trigger invitation_round before update of status on public.relationship_wish_cards
  for each row execute function private.invitation_round();
create trigger invitation_reply_round before insert on public.wish_card_replies
  for each row execute function private.invitation_round();
notify pgrst, 'reload schema';
commit;
