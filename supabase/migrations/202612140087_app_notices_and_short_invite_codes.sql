-- =============================================================================
-- Migration 087: Server-Driven Dynamic App Notices + 8-Char Short Invite Codes
-- -----------------------------------------------------------------------------
-- 1. `public.app_notices`: server-driven official announcements & optional APK
--    update prompts (`min_app_version`, `download_url`), readable by clients
--    when active & within schedule, writable only by service_role / admins.
-- 2. `public.relationship_invites.short_code`: 8-char Crockford Base32 code
--    (`XXXX-XXXX`, 40 bits of entropy) alongside existing 64-hex token links,
--    so APK & WeChat users can join spaces effortlessly without deep-link drops.
-- =============================================================================

begin;

-- ---------------------------------------------------------------------------
-- 1) Server-driven dynamic notices
-- ---------------------------------------------------------------------------
create table if not exists public.app_notices (
  id text primary key check (char_length(id) between 2 and 80),
  tag text not null default '通知' check (char_length(tag) between 1 and 12),
  eyebrow text not null default '来自知间' check (char_length(eyebrow) between 1 and 40),
  banner_text text not null check (char_length(banner_text) between 1 and 120),
  title text not null check (char_length(title) between 1 and 80),
  notice_date text not null check (char_length(notice_date) between 4 and 20),
  paragraphs jsonb not null default '[]'::jsonb check (jsonb_typeof(paragraphs) = 'array'),
  email text,
  email_outro text,
  meta text not null default '知间官方公告 · 持续更新',
  signature text not null default '你的狗猫',
  mood text not null default '自豪',
  stamp_kind text not null default 'welcome' check (stamp_kind in ('welcome', 'life', 'emotion', 'invitation', 'note')),
  min_app_version text,
  download_url text,
  priority integer not null default 0,
  is_active boolean not null default true,
  starts_at timestamptz,
  ends_at timestamptz,
  created_at timestamptz not null default now()
);

create index if not exists idx_app_notices_active_priority
  on public.app_notices (is_active, priority desc, created_at desc);

alter table public.app_notices enable row level security;

drop policy if exists app_notices_read_active on public.app_notices;
create policy app_notices_read_active on public.app_notices
  for select
  to anon, authenticated
  using (
    is_active = true
    and (starts_at is null or starts_at <= now())
    and (ends_at is null or ends_at > now())
  );

revoke all on table public.app_notices from public, anon, authenticated;
grant select on table public.app_notices to anon, authenticated;

insert into public.app_notices (
  id, tag, eyebrow, banner_text, title, notice_date, paragraphs,
  email, email_outro, meta, signature, mood, stamp_kind, priority, is_active
) values
(
  'notice-dev-stage-2026-12',
  '通知',
  '来自知间',
  '知间开发阶段说明与反馈渠道',
  '谢谢你陪知间慢慢长大',
  '2026-12-13',
  '["知间目前还处于开发阶段，功能与体验都会不断完善和优化。","知间已部署在独立香港服务器（zhijianapp.online），你的私人记录与长期记忆均由你自主授权与管理，并支持随时导出或注销；若偶尔遇到维护或细节不够顺手，给你带来不便非常抱歉。"]'::jsonb,
  'biyulin@njust.edu.cn',
  '如果你有功能反馈或想法，欢迎写信给',
  '知间官方公告 · 持续更新',
  '你的狗猫',
  '自豪',
  'welcome',
  100,
  true
),
(
  'notice-plaza-launch-2026-12',
  '更新',
  '版本更新',
  '上线「广场与回声海」及全新蜡笔绘本视觉体验',
  '广场、回声海与更静谧的新界面上线啦',
  '2026-12-13',
  '["我们带来了全新的「广场」与「回声海」匿名漂流瓶，你可以随时分享日常小事，或每天捞起一只来自远方的匿名瓶子，在 24 小时内送出一句温暖回音。","同时我们也打磨了全新的回顾信纸、三类头像库、统一夜间柔和蓝夜主题以及个人与空间记忆的卡片交互，后续版本动态也会持续送到这里。"]'::jsonb,
  null,
  null,
  '版本动态 · 体验打磨',
  '你的狗猫',
  '自豪',
  'note',
  90,
  true
)
on conflict (id) do nothing;

-- ---------------------------------------------------------------------------
-- 2) 8-char Crockford Base32 short invite codes (`XXXX-XXXX`)
-- ---------------------------------------------------------------------------
alter table public.relationship_invites
  add column if not exists short_code text;

create unique index if not exists idx_relationship_invites_active_short_code
  on public.relationship_invites (short_code)
  where used_at is null and revoked_at is null and short_code is not null;

create or replace function private.normalize_invite_short_code(raw text)
returns text
language plpgsql
immutable
set search_path = ''
as $$
declare
  cleaned text;
begin
  cleaned := upper(regexp_replace(coalesce(raw, ''), '[^0-9A-Za-z]', '', 'g'));
  -- Map visually confusing characters if typed manually (O->0 not in alphabet, I/L->1 not in alphabet)
  if cleaned !~ '^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{8}$' then
    return null;
  end if;
  return substr(cleaned, 1, 4) || '-' || substr(cleaned, 5, 4);
end;
$$;

revoke all on function private.normalize_invite_short_code(text) from public, anon, authenticated;

create or replace function private.generate_invite_short_code()
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  alphabet constant text := '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';
  candidate text;
  raw_hex text;
  idx int;
  ch_pos int;
  attempt int := 0;
begin
  loop
    attempt := attempt + 1;
    raw_hex := md5(gen_random_uuid()::text || clock_timestamp()::text || attempt::text);
    candidate := '';
    for idx in 1..8 loop
      -- Take 2 hex chars (0..255) mod 32 -> 1..32 uniform over 32-char alphabet
      ch_pos := (get_byte(decode(substr(raw_hex, (idx - 1) * 2 + 1, 2), 'hex'), 0) % 32) + 1;
      candidate := candidate || substr(alphabet, ch_pos, 1);
      if idx = 4 then
        candidate := candidate || '-';
      end if;
    end loop;

    exit when not exists (
      select 1
      from public.relationship_invites
      where short_code = candidate
        and used_at is null
        and revoked_at is null
    );
    if attempt >= 16 then
      raise exception 'INVITE_CODE_GENERATION_FAILED';
    end if;
  end loop;
  return candidate;
end;
$$;

revoke all on function private.generate_invite_short_code() from public, anon, authenticated;

-- Upgrade core relationship_action_pre_p0 to emit & accept `shortCode` seamlessly
create or replace function private.relationship_action_pre_p0(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  rid uuid;
  inv public.relationship_invites;
  result jsonb;
  v_token_hash text;
  v_short_code text;
begin
  if uid is null then raise exception 'UNAUTHENTICATED'; end if;

  if action = 'create' then
    insert into public.relationships(name, type, created_by)
    values (btrim(payload->>'name'), payload->>'type', uid)
    returning id into rid;
    insert into public.relationship_members values (rid, uid, now());
    return jsonb_build_object('id', rid);

  elsif action = 'accept' then
    v_token_hash := nullif(btrim(coalesce(payload->>'tokenHash', '')), '');
    v_short_code := private.normalize_invite_short_code(payload->>'shortCode');

    if v_token_hash is not null then
      select * into inv
      from public.relationship_invites
      where token_hash = v_token_hash;
    elsif v_short_code is not null then
      select * into inv
      from public.relationship_invites
      where short_code = v_short_code
      order by created_at desc
      limit 1;
    else
      raise exception 'INVITE_INVALID';
    end if;

    if not found then raise exception 'INVITE_INVALID'; end if;

    perform 1 from public.relationships
    where id = inv.relationship_id and status = 'active'
    for update;
    if not found then raise exception 'SPACE_CLOSED'; end if;

    select * into inv
    from public.relationship_invites
    where id = inv.id
    for update;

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
  if not found or not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;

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
    returning jsonb_build_object('expiresAt', expires_at, 'shortCode', short_code) into result;
    return result;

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
    return '{}'::jsonb;
  end if;

  raise exception 'INVALID_ACTION';
end;
$$;

revoke all on function private.relationship_action_pre_p0(text, jsonb) from public, anon, authenticated;

-- Include `short_code` ONLY for active pending invites of spaces the caller belongs to
create or replace function public.list_relationship_invites(rid uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  if auth.uid() is null or rid is null or not private.is_member(rid) then
    raise exception 'FORBIDDEN';
  end if;
  return coalesce((
    select jsonb_agg(to_jsonb(i) order by i.created_at desc, i.id desc)
    from (
      select
        id,
        created_at,
        expires_at,
        used_at,
        revoked_at,
        case
          when used_at is null and revoked_at is null and expires_at > now() then short_code
          else null
        end as short_code,
        case
          when used_at is not null then 'accepted'
          when revoked_at is not null then 'revoked'
          when expires_at <= now() then 'expired'
          else 'pending'
        end as status
      from public.relationship_invites
      where relationship_id = rid
      order by created_at desc, id desc
      limit 10
    ) i
  ), '[]'::jsonb);
end;
$$;

revoke all on function public.list_relationship_invites(uuid) from public, anon;
grant execute on function public.list_relationship_invites(uuid) to authenticated;

commit;
