-- 148. Persist the chosen postcard mood stamp on relationship_wish_cards
-- and return it in wish_card_page so sent cards keep the sender's mood.
begin;
set local lock_timeout = '5s';

alter table public.relationship_wish_cards
  add column if not exists mood text
  check (mood in ('平静', '肯定', '期待', '想念'));

create or replace function private.wish_card_action_pre_p0(action text, payload jsonb)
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
begin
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
         or c.mood is distinct from card_mood then
        raise exception 'CONFLICT';
      end if;
      return jsonb_build_object('id', c.id);
    end if;
    select user_id into peer from public.relationship_members where relationship_id = rid and user_id <> uid;
    if peer is null then raise exception 'PEER_REQUIRED'; end if;
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 918));
    if (select count(*) from public.relationship_wish_cards where sender_id = uid and created_at > now() - interval '24 hours') >= 20 then
      raise exception 'RATE_LIMITED';
    end if;
    insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content, kind, mood)
    values (cid, rid, uid, peer, btrim(payload->>'content'), card_kind, card_mood);
    return jsonb_build_object('id', cid);
  end if;
  select * into c from public.relationship_wish_cards where id = cid for update;
  if action = 'reply' then
    if c.kind = 'message' then raise exception 'FORBIDDEN'; end if;
    if uid <> c.recipient_id then raise exception 'FORBIDDEN'; end if;
    decision := payload->>'decision';
    if decision not in ('accepted', 'revise', 'declined') or decision is null then raise exception 'INVALID_INPUT'; end if;
    if c.status = decision then return jsonb_build_object('id', cid); end if;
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
  elsif action = 'repropose' then
    if c.kind <> 'invitation' or uid <> c.sender_id then raise exception 'FORBIDDEN'; end if;
    if c.status <> 'revise' then raise exception 'CONFLICT'; end if;
    if length(btrim(payload->>'content')) not between 1 and 600 then raise exception 'INVALID_INPUT'; end if;
    update public.relationship_wish_cards set public_content = btrim(payload->>'content'), status = 'sent', updated_at = now() where id = cid;
  elsif action = 'withdraw' then
    if uid <> c.sender_id then raise exception 'FORBIDDEN'; end if;
    if c.status = 'withdrawn' then return jsonb_build_object('id', cid); end if;
    if c.status <> 'sent' then raise exception 'CONFLICT'; end if;
    update public.relationship_wish_cards set status = 'withdrawn', updated_at = now() where id = cid;
  elsif action = 'complete' then
    if c.kind = 'message' then raise exception 'FORBIDDEN'; end if;
    if c.status <> 'accepted' or uid not in (c.sender_id, c.recipient_id) then raise exception 'FORBIDDEN'; end if;
    if jsonb_typeof(payload->'done') <> 'boolean' or payload->'done' is null then raise exception 'INVALID_INPUT'; end if;
    update public.lightweight_agreements
    set sender_done = case when uid = c.sender_id then (payload->>'done')::boolean else sender_done end,
        recipient_done = case when uid = c.recipient_id then (payload->>'done')::boolean else recipient_done end
    where card_id = cid;
  else
    raise exception 'INVALID_ACTION';
  end if;
  return jsonb_build_object('id', cid, 'agreementId', aid);
end $$;

revoke all on function private.wish_card_action_pre_p0(text, jsonb) from public, anon, authenticated, service_role;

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
        c.status,c.kind,c.mood,c.created_at,c.updated_at,c.adjustment_round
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

revoke all on function public.wish_card_page(uuid,text,timestamptz,timestamptz,timestamptz,uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.wish_card_page(uuid,text,timestamptz,timestamptz,timestamptz,uuid)
  to authenticated;

notify pgrst, 'reload schema';
commit;
