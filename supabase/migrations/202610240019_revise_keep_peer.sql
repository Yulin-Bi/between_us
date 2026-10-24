-- 协商调整：只重置调整发起方的贡献，非发起方自动保留到新版本。
-- 效果：发起方重新提交后，双方立即就绪，自动进入生成。
begin;

create or replace function private.negotiation_action(action text,payload jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations; p public.proposals; rid uuid; nid uuid; v integer; decision text;
begin
  if uid is null then raise exception 'UNAUTHENTICATED'; end if;
  if action='start' then
    rid:=(payload->>'relationshipId')::uuid;
    if not private.is_member(rid) or (select count(*) from public.relationship_members where relationship_id=rid)<>2 then raise exception 'FORBIDDEN'; end if;
    nid:=(payload->>'requestId')::uuid;
    insert into public.negotiations(id,relationship_id,created_by,topic) values(nid,rid,uid,btrim(payload->>'topic')) on conflict(id) do nothing;
    if not exists(select 1 from public.negotiations where id=nid and created_by=uid and relationship_id=rid) then raise exception 'CONFLICT'; end if;
    return jsonb_build_object('id',nid);
  end if;
  if action='task' then
    select relationship_id into rid from public.shared_tasks where id=(payload->>'taskId')::uuid;
    if not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;
    update public.shared_tasks set status=payload->>'status' where id=(payload->>'taskId')::uuid;
    return '{}'::jsonb;
  end if;
  nid:=(payload->>'negotiationId')::uuid;
  select * into n from public.negotiations where id=nid for update;
  if not found or not private.is_member(n.relationship_id) then raise exception 'FORBIDDEN'; end if;
  if n.expires_at<=now() or n.status in ('CANCELLED','DECLINED','EXPIRED') then raise exception 'CONFLICT'; end if;
  v:=(payload->>'version')::integer;
  if v is null or v<>n.current_version then raise exception 'CONFLICT'; end if;
  if action='join' then
    if uid=n.created_by or n.status not in ('INVITED','COLLECTING') then raise exception 'CONFLICT'; end if;
    update public.negotiations set status='COLLECTING' where id=nid;
  elsif action in ('draft','approve') then
    if n.status not in ('COLLECTING','READY') then raise exception 'CONFLICT'; end if;
    if length(btrim(payload->>'brief')) not between 1 and 2000 then raise exception 'INVALID_INPUT'; end if;
    if action='approve' and (payload->>'consent')::boolean is distinct from true then raise exception 'FORBIDDEN'; end if;
    insert into public.negotiation_contributions(negotiation_id,user_id,private_draft,approved_brief,consent_version,approved_at,revoked_at)
    values(nid,uid,payload->>'brief',case when action='approve' then payload->>'brief' end,v,case when action='approve' then now() end,null)
    on conflict(negotiation_id,user_id) do update set private_draft=excluded.private_draft,approved_brief=excluded.approved_brief,consent_version=excluded.consent_version,approved_at=excluded.approved_at,revoked_at=null;
    update public.negotiations set status=case when (select count(*) from public.negotiation_contributions c join public.relationship_members m on m.user_id=c.user_id and m.relationship_id=n.relationship_id where c.negotiation_id=nid and c.approved_at is not null and c.revoked_at is null and c.consent_version=v)=2 then 'READY' else 'COLLECTING' end where id=nid;
  elsif action in ('revoke','cancel') then
    if n.status='AGREED' then raise exception 'CONFLICT'; end if;
    update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now() where negotiation_id=nid;
    update public.proposals set status='invalidated' where negotiation_id=nid;
    delete from public.proposal_votes where proposal_id in(select id from public.proposals where negotiation_id=nid);
    update public.negotiations set current_version=current_version+1,status=case when action='cancel' then 'CANCELLED' else 'COLLECTING' end,generation_id=null where id=nid;
  elsif action='vote' then
    select * into p from public.proposals where id=(payload->>'proposalId')::uuid and negotiation_id=nid and version=v;
    if not found then raise exception 'CONFLICT'; end if;
    decision:=payload->>'decision';
    if n.status='AGREED' and decision='accept' and exists(select 1 from public.proposal_votes where proposal_id=p.id and user_id=uid and proposal_votes.decision='accept') then return jsonb_build_object('id',nid); end if;
    if n.status<>'PROPOSAL_PENDING' or p.status<>'pending' then raise exception 'CONFLICT'; end if;
    insert into public.proposal_votes(proposal_id,user_id,decision) values(p.id,uid,decision) on conflict(proposal_id,user_id) do update set decision=excluded.decision,voted_at=now();
    if decision in ('reject','revise') then
      update public.proposals set status='invalidated' where negotiation_id=nid;
      if decision='revise' then
        -- 只重置调整发起方；非发起方的想法和授权自动延续到新版本。
        update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now()
          where negotiation_id=nid and user_id=uid;
        update public.negotiation_contributions set consent_version=n.current_version+1,revoked_at=null
          where negotiation_id=nid and user_id<>uid and approved_at is not null;
      else
        update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now() where negotiation_id=nid;
      end if;
      update public.negotiations set status=case when decision='reject' then 'DECLINED' else 'COLLECTING' end,current_version=current_version+1,generation_id=null where id=nid;
    elsif (select count(*) from public.proposal_votes pv join public.relationship_members m on m.user_id=pv.user_id and m.relationship_id=n.relationship_id where pv.proposal_id=p.id and pv.decision='accept')=2 then
      update public.negotiations set status='AGREED' where id=nid;
      update public.proposals set status='agreed' where id=p.id;
    end if;
  else raise exception 'INVALID_ACTION'; end if;
  return jsonb_build_object('id',nid);
end $$;

revoke all on function private.negotiation_action(text,jsonb) from public,anon;
grant execute on function private.negotiation_action(text,jsonb) to authenticated;
create or replace function public.negotiation_action(action text,payload jsonb) returns jsonb language sql security invoker set search_path='' as $$select private.negotiation_action(action,payload);$$;
revoke all on function public.negotiation_action(text,jsonb) from public,anon;
grant execute on function public.negotiation_action(text,jsonb) to authenticated;

commit;
