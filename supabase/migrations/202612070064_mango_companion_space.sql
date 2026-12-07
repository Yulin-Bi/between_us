-- Built-in "Mango 猫狗" companion space for every user (default 2 members: user + Mango).
-- Retires unused standalone solo-chat tables/RPCs from 202612060063, adds is_companion flag,
-- curated warm auto-replies for wish cards, single-check agreement completion, and blocks
-- two-party formal negotiations / leave / invite on companion spaces.
begin;

-- 1. Retire unused standalone solo-chat tables and RPCs (replaced by Mango companion space).
drop trigger if exists cancel_processing_solo_chats on private.processing_epochs;
drop function if exists public.solo_chat_threads_overview();
drop function if exists public.delete_solo_chat_thread(uuid);
drop function if exists public.delete_all_solo_chat_threads();
drop function if exists public.solo_chat_request_status(uuid);
drop function if exists public.begin_solo_chat_request(uuid, uuid, text);
drop function if exists public.cancel_solo_chat_request(uuid);
drop function if exists public.solo_chat_request_context(uuid, uuid, uuid);
drop function if exists public.finish_solo_chat_request(uuid, uuid, uuid, text, text);
drop function if exists public.fail_solo_chat_request(uuid, uuid, uuid, text);
drop function if exists private.solo_chat_input_hash(uuid, text);
drop function if exists private.solo_chat_request_result(uuid, uuid);
drop function if exists private.cancel_processing_solo_chats();
drop table if exists private.solo_chat_requests;
drop table if exists public.personal_chat_messages;
drop table if exists public.personal_chat_threads;

create or replace function public.execute_account_deletion(p_user uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.lock_ai_state();
  delete from public.relationships where created_by = p_user and is_companion = true;
  perform private.execute_account_deletion_before_solo(p_user);
end;
$$;
revoke all on function public.execute_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;

-- 2. System companion account for Mango 猫狗 (non-login system UUID).
create function private.mango_companion_id()
returns uuid
language sql
immutable
set search_path = ''
as $$
  select '00000000-0000-4000-8000-0000000000a1'::uuid;
$$;

insert into auth.users (id)
values (private.mango_companion_id())
on conflict (id) do nothing;

insert into public.profiles (id, display_name, avatar)
values (private.mango_companion_id(), 'Mango 猫狗', 0)
on conflict (id) do update
  set display_name = excluded.display_name,
      avatar = coalesce(public.profiles.avatar, 0);

-- 3. Mark companion spaces on public.relationships (max one per user).
alter table public.relationships
  add column if not exists is_companion boolean not null default false;

create unique index if not exists relationships_one_companion_per_user
  on public.relationships (created_by)
  where is_companion;

-- 4. Idempotent RPC to ensure the current user's built-in "Mango 猫狗" space exists.
create function public.ensure_companion_space()
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  rid uuid;
  mango uuid := private.mango_companion_id();
begin
  if uid is null or uid = mango then
    return null;
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    return null;
  end if;

  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(uid::text, 9721));

  select r.id into rid
  from public.relationships r
  join public.relationship_members rm
    on rm.relationship_id = r.id and rm.user_id = uid
  where r.is_companion = true
    and r.status = 'active'
  order by r.created_at asc
  limit 1;

  if rid is not null then
    -- Ensure Mango is always present as the 2nd member (check before insert to respect member_cap trigger).
    if not exists (
      select 1 from public.relationship_members
      where relationship_id = rid and user_id = mango
    ) then
      insert into public.relationship_members (relationship_id, user_id)
      values (rid, mango);
    end if;
    return rid;
  end if;

  insert into public.relationships (name, type, created_by, status, is_companion)
  values ('Mango 猫狗', 'custom', uid, 'active', true)
  returning id into rid;

  insert into public.relationship_members (relationship_id, user_id)
  values (rid, uid), (rid, mango)
  on conflict do nothing;

  return rid;
end;
$$;

-- 5. Curated warm default replies when user sends a heart message to Mango.
create function private.mango_warm_reply(p_content text)
returns text
language plpgsql
immutable
set search_path = ''
as $$
declare
  txt text := coalesce(p_content, '');
  h integer := abs(pg_catalog.hashtext(txt));
  tired_pool text[] := array[
    '辛苦啦，先给自己松一口气吧。今天已经做得很好了，剩下的事不用一口气扛完，我一直都在。',
    '听起来这阵子挺耗神的，先别急着赶路，喝口温水、放空一会儿也没关系。'
  ];
  down_pool text[] := array[
    '心里不好受的时候不用硬撑着，把这些话倒出来就已经轻松一点了。我认真听着呢，慢慢来。',
    '抱抱你，情绪起起伏伏很正常。想多聊聊的话，随时来「和 Mango 聊聊」找我。'
  ];
  happy_pool text[] := array[
    '替你开心！这份轻盈的好心情值得好好记住，今天也给自己一个小奖励吧。',
    '听起来真是很不错的一天，好心情要慢慢享受呀。'
  ];
  thanks_pool text[] := array[
    '谢谢你愿意跟我说这些。不管晴天还是阴天，这里一直都给你留着位置。',
    '收到啦，能一直陪着你梳理日常，我也很开心。'
  ];
  general_pool text[] := array[
    '收到你的心里话啦。不管大事小事，能被好好说出来、被认真听见，本身就很珍贵。',
    '嗯，我认真收下了。什么时候想继续往下聊，随时来「和 Mango 聊聊」找我。',
    '谢谢你把这一刻分享给我。不用急着找答案，按自己的节奏慢慢走就好。',
    '我听到啦，先稳稳接住你今天的这份感受。今天也要记得照顾好自己。'
  ];
begin
  if txt ~ '(累|加班|压力|困|熬夜|透支|疲惫|忙)' then
    return tired_pool[(h % array_length(tired_pool, 1)) + 1];
  elsif txt ~ '(难过|委屈|焦虑|烦|哭|闷|低落|孤单|害怕|迷茫)' then
    return down_pool[(h % array_length(down_pool, 1)) + 1];
  elsif txt ~ '(开心|高兴|顺利|好消息|棒|喜欢|太好了|爽|幸福)' then
    return happy_pool[(h % array_length(happy_pool, 1)) + 1];
  elsif txt ~ '(谢谢|感谢|陪伴|想你|有你|爱你)' then
    return thanks_pool[(h % array_length(thanks_pool, 1)) + 1];
  else
    return general_pool[(h % array_length(general_pool, 1)) + 1];
  end if;
end;
$$;

-- 6. Wrap wish_card_action so sending a card to Mango gets an instant warm reply / agreement,
--    and accepting a proactive invitation from Mango marks Mango's side done automatically.
alter function private.wish_card_action(text, jsonb)
  rename to wish_card_action_before_companion;

create function private.wish_card_action(action text, payload jsonb)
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

-- 7. Block formal two-party negotiations inside companion spaces.
alter function private.negotiation_action(text, jsonb)
  rename to negotiation_action_before_companion;

create function private.negotiation_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  rid uuid;
begin
  if action in ('create', 'start') then
    rid := (payload->>'relationshipId')::uuid;
    if rid is not null and exists (
      select 1 from public.relationships where id = rid and is_companion = true
    ) then
      raise exception 'FORBIDDEN';
    end if;
  end if;
  return private.negotiation_action_before_companion(action, payload);
end;
$$;

-- 8. Block inviting a 3rd person or leaving the built-in companion space.
alter function private.relationship_action(text, jsonb)
  rename to relationship_action_before_companion;

create function private.relationship_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  rid uuid;
begin
  if action in ('invite', 'leave') then
    rid := (payload->>'relationshipId')::uuid;
    if rid is not null and exists (
      select 1 from public.relationships where id = rid and is_companion = true
    ) then
      raise exception 'FORBIDDEN';
    end if;
  end if;
  return private.relationship_action_before_companion(action, payload);
end;
$$;

-- 9. Future-ready background RPC: lets service_role send a single-sided proactive care card/invitation from Mango.
create function public.send_mango_care_card(
  p_user uuid,
  p_kind text,
  p_content text
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  mango uuid := private.mango_companion_id();
  rid uuid;
  cid uuid := gen_random_uuid();
begin
  if p_user is null or p_kind not in ('message', 'invitation')
     or length(btrim(coalesce(p_content, ''))) not between 1 and 600 then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_user) then
    raise exception 'FORBIDDEN';
  end if;

  select r.id into rid
  from public.relationships r
  join public.relationship_members rm on rm.relationship_id = r.id and rm.user_id = p_user
  where r.is_companion = true and r.status = 'active'
  order by r.created_at asc
  limit 1;

  if rid is null then
    raise exception 'NOT_FOUND';
  end if;

  insert into public.relationship_wish_cards (id, relationship_id, sender_id, recipient_id, public_content, kind)
  values (cid, rid, mango, p_user, btrim(p_content), p_kind);

  return cid;
end;
$$;

revoke all on function
  private.mango_companion_id(),
  private.mango_warm_reply(text),
  private.wish_card_action_before_companion(text, jsonb),
  private.negotiation_action_before_companion(text, jsonb),
  private.relationship_action_before_companion(text, jsonb)
from public, anon, authenticated, service_role;

revoke all on function private.wish_card_action(text, jsonb) from public, anon, service_role;
grant execute on function private.wish_card_action(text, jsonb) to authenticated;

revoke all on function private.negotiation_action(text, jsonb) from public, anon, service_role;
grant execute on function private.negotiation_action(text, jsonb) to authenticated;

revoke all on function private.relationship_action(text, jsonb) from public, anon, service_role;
grant execute on function private.relationship_action(text, jsonb) to authenticated;

revoke all on function public.ensure_companion_space() from public, anon, service_role;
grant execute on function public.ensure_companion_space() to authenticated;

revoke all on function public.send_mango_care_card(uuid, text, text) from public, anon, authenticated;
grant execute on function public.send_mango_care_card(uuid, text, text) to service_role;

commit;
