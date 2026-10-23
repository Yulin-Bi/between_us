-- Additive v2.1: explicitly shared text, never derived from private records.
create table public.relationship_wish_cards (
 id uuid primary key,
 relationship_id uuid not null references public.relationships on delete cascade,
 sender_id uuid not null references auth.users,
 recipient_id uuid not null references auth.users,
 public_content text not null check(length(btrim(public_content)) between 1 and 600),
 status text not null default 'sent' check(status in ('sent','accepted','revise','declined','withdrawn')),
 created_at timestamptz not null default now(),updated_at timestamptz not null default now(),
 check(sender_id<>recipient_id),unique(id,relationship_id)
);
create index on public.relationship_wish_cards(relationship_id,created_at desc);
create index on public.relationship_wish_cards(sender_id,created_at desc);
create table public.lightweight_agreements (
 id uuid primary key default gen_random_uuid(),
 card_id uuid not null unique,
 relationship_id uuid not null,
 title text not null check(length(title) between 1 and 600),
 sender_done boolean not null default false,recipient_done boolean not null default false,
 created_at timestamptz not null default now(),
 foreign key(card_id,relationship_id) references public.relationship_wish_cards(id,relationship_id) on delete cascade
);
create index on public.lightweight_agreements(relationship_id,created_at desc);
alter table public.relationship_wish_cards enable row level security;
alter table public.lightweight_agreements enable row level security;
revoke all on public.relationship_wish_cards,public.lightweight_agreements from anon,authenticated;
grant select on public.relationship_wish_cards,public.lightweight_agreements to authenticated;
create policy wish_read on public.relationship_wish_cards for select to authenticated using(private.is_member(relationship_id) and auth.uid() in (sender_id,recipient_id));
create policy agreement_read on public.lightweight_agreements for select to authenticated using(private.is_member(relationship_id));

create function private.wish_card_action(action text,payload jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();rid uuid;peer uuid;cid uuid;c public.relationship_wish_cards;aid uuid;decision text;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 if action='send' then
  rid:=(payload->>'relationshipId')::uuid;cid:=(payload->>'requestId')::uuid;
  if (payload->>'confirm')::boolean is distinct from true then raise exception 'FORBIDDEN'; end if;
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
  insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content) values(cid,rid,uid,peer,btrim(payload->>'content'));
  return jsonb_build_object('id',cid);
 end if;
 select * into c from public.relationship_wish_cards where id=cid for update;
 if action='reply' then
  if uid<>c.recipient_id then raise exception 'FORBIDDEN'; end if;
  decision:=payload->>'decision';
  if decision not in ('accepted','revise','declined') or decision is null then raise exception 'INVALID_INPUT'; end if;
  if c.status=decision then return jsonb_build_object('id',cid); end if;
  if c.status<>'sent' then raise exception 'CONFLICT'; end if;
  update public.relationship_wish_cards set status=decision,updated_at=now() where id=cid;
  if decision='accepted' then
   insert into public.lightweight_agreements(card_id,relationship_id,title) values(cid,rid,c.public_content) on conflict(card_id) do nothing returning id into aid;
  end if;
 elsif action='withdraw' then
  if uid<>c.sender_id then raise exception 'FORBIDDEN'; end if;
  if c.status='withdrawn' then return jsonb_build_object('id',cid); end if;
  if c.status<>'sent' then raise exception 'CONFLICT'; end if;
  update public.relationship_wish_cards set status='withdrawn',updated_at=now() where id=cid;
 elsif action='complete' then
  if c.status<>'accepted' or uid not in(c.sender_id,c.recipient_id) then raise exception 'FORBIDDEN'; end if;
  if jsonb_typeof(payload->'done')<>'boolean' or payload->'done' is null then raise exception 'INVALID_INPUT'; end if;
  update public.lightweight_agreements set sender_done=case when uid=c.sender_id then (payload->>'done')::boolean else sender_done end,recipient_done=case when uid=c.recipient_id then (payload->>'done')::boolean else recipient_done end where card_id=cid;
 else raise exception 'INVALID_ACTION';
 end if;
 return jsonb_build_object('id',cid,'agreementId',aid);
end $$;
revoke all on function private.wish_card_action(text,jsonb) from public,anon;
grant execute on function private.wish_card_action(text,jsonb) to authenticated;
create function public.wish_card_action(action text,payload jsonb) returns jsonb language sql security invoker set search_path='' as $$select private.wish_card_action(action,payload);$$;
revoke all on function public.wish_card_action(text,jsonb) from public,anon;
grant execute on function public.wish_card_action(text,jsonb) to authenticated;
do $$begin
 if exists(select 1 from pg_publication where pubname='supabase_realtime') then
  alter publication supabase_realtime add table public.relationship_wish_cards,public.lightweight_agreements;
 end if;
end$$;
