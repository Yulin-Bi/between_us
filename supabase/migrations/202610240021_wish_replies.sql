-- A-02/A-03：卡片回复机制 + 邀请调整闭环。
-- wish_card_replies 支持心里话回复和邀请调整往来；
-- repropose 让发送方在对方提出调整后直接更新邀请内容重新发出。
begin;

create table public.wish_card_replies (
  id uuid primary key default gen_random_uuid(),
  card_id uuid not null references public.relationship_wish_cards on delete cascade,
  author_id uuid not null references auth.users,
  content text not null check(length(btrim(content)) between 1 and 600),
  created_at timestamptz not null default now()
);
create index on public.wish_card_replies(card_id,created_at);
alter table public.wish_card_replies enable row level security;
revoke all on public.wish_card_replies from anon,authenticated;
grant select on public.wish_card_replies to authenticated;
create policy wish_reply_read on public.wish_card_replies for select to authenticated
  using(exists(select 1 from public.relationship_wish_cards c where c.id=wish_card_replies.card_id and private.is_member(c.relationship_id)));

-- 重建 RPC：新增 respond / repropose。
create or replace function private.wish_card_action(action text,payload jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();rid uuid;peer uuid;cid uuid;c public.relationship_wish_cards;aid uuid;decision text;card_kind text;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 if action='send' then
  rid:=(payload->>'relationshipId')::uuid;cid:=(payload->>'requestId')::uuid;
  if (payload->>'confirm')::boolean is distinct from true then raise exception 'FORBIDDEN'; end if;
  card_kind:=coalesce(payload->>'kind','invitation');
  if card_kind not in ('invitation','message') then raise exception 'INVALID_INPUT'; end if;
 else
  cid:=(payload->>'cardId')::uuid;
  select relationship_id into rid from public.relationship_wish_cards where id=cid;
 end if;
 perform 1 from public.relationships where id=rid and status='active' for update;
 if not found or not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;
 if action='send' then
  select * into c from public.relationship_wish_cards where id=cid;
  if found then
   if c.sender_id<>uid or c.relationship_id<>rid or c.public_content<>btrim(payload->>'content') then raise exception 'CONFLICT'; end if;
   return jsonb_build_object('id',c.id);
  end if;
  select user_id into peer from public.relationship_members where relationship_id=rid and user_id<>uid;
  if peer is null then raise exception 'PEER_REQUIRED'; end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 918));
  if (select count(*) from public.relationship_wish_cards where sender_id=uid and created_at>now()-interval '24 hours')>=20 then raise exception 'RATE_LIMITED'; end if;
  insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,kind) values(cid,rid,uid,peer,btrim(payload->>'content'),card_kind);
  return jsonb_build_object('id',cid);
 end if;
 select * into c from public.relationship_wish_cards where id=cid for update;
 if action='reply' then
  if c.kind='message' then raise exception 'FORBIDDEN'; end if;
  if uid<>c.recipient_id then raise exception 'FORBIDDEN'; end if;
  decision:=payload->>'decision';
  if decision not in ('accepted','revise','declined') or decision is null then raise exception 'INVALID_INPUT'; end if;
  if c.status=decision then return jsonb_build_object('id',cid); end if;
  if c.status<>'sent' then raise exception 'CONFLICT'; end if;
  update public.relationship_wish_cards set status=decision,updated_at=now() where id=cid;
  if decision='accepted' then
   insert into public.lightweight_agreements(card_id,relationship_id,title) values(cid,rid,c.public_content) on conflict(card_id) do nothing returning id into aid;
  end if;
  -- 「换个时间」时可附带一句调整想法。
  if decision='revise' and length(btrim(coalesce(payload->>'note','')))>0 then
   insert into public.wish_card_replies(card_id,author_id,content) values(cid,uid,btrim(payload->>'note'));
  end if;
 elsif action='respond' then
  if uid not in(c.sender_id,c.recipient_id) then raise exception 'FORBIDDEN'; end if;
  if length(btrim(payload->>'content')) not between 1 and 600 then raise exception 'INVALID_INPUT'; end if;
  if c.kind='message' and c.status='withdrawn' then raise exception 'CONFLICT'; end if;
  if c.kind='invitation' and c.status not in('sent','revise') then raise exception 'CONFLICT'; end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 918));
  if (select count(*) from public.wish_card_replies where author_id=uid and created_at>now()-interval '24 hours')>=50 then raise exception 'RATE_LIMITED'; end if;
  insert into public.wish_card_replies(card_id,author_id,content) values(cid,uid,btrim(payload->>'content'));
 elsif action='repropose' then
  if c.kind<>'invitation' or uid<>c.sender_id then raise exception 'FORBIDDEN'; end if;
  if c.status<>'revise' then raise exception 'CONFLICT'; end if;
  if length(btrim(payload->>'content')) not between 1 and 600 then raise exception 'INVALID_INPUT'; end if;
  update public.relationship_wish_cards set public_content=btrim(payload->>'content'),status='sent',updated_at=now() where id=cid;
 elsif action='withdraw' then
  if uid<>c.sender_id then raise exception 'FORBIDDEN'; end if;
  if c.status='withdrawn' then return jsonb_build_object('id',cid); end if;
  if c.status<>'sent' then raise exception 'CONFLICT'; end if;
  update public.relationship_wish_cards set status='withdrawn',updated_at=now() where id=cid;
 elsif action='complete' then
  if c.kind='message' then raise exception 'FORBIDDEN'; end if;
  if c.status<>'accepted' or uid not in(c.sender_id,c.recipient_id) then raise exception 'FORBIDDEN'; end if;
  if jsonb_typeof(payload->'done')<>'boolean' or payload->'done' is null then raise exception 'INVALID_INPUT'; end if;
  update public.lightweight_agreements set sender_done=case when uid=c.sender_id then (payload->>'done')::boolean else sender_done end,recipient_done=case when uid=c.recipient_id then (payload->>'done')::boolean else recipient_done end where card_id=cid;
 else raise exception 'INVALID_ACTION';
 end if;
 return jsonb_build_object('id',cid,'agreementId',aid);
end $$;

revoke all on function private.wish_card_action(text,jsonb) from public,anon;
grant execute on function private.wish_card_action(text,jsonb) to authenticated;
create or replace function public.wish_card_action(action text,payload jsonb) returns jsonb language sql security invoker set search_path='' as $$select private.wish_card_action(action,payload);$$;
revoke all on function public.wish_card_action(text,jsonb) from public,anon;
grant execute on function public.wish_card_action(text,jsonb) to authenticated;

do $$begin
 if exists(select 1 from pg_publication where pubname='supabase_realtime') then
  alter publication supabase_realtime add table public.wish_card_replies;
 end if;
end$$;

commit;
