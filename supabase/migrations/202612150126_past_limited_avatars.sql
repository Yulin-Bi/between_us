-- Past-limited exclusive avatars (indices 17 & 18):
-- 1) Add non-client-writable public.profiles.unlocked_avatars array column.
-- 2) Allow unchanged pre-existing legacy nicknames (> 9 chars) when only avatar
--    or unlocked_avatars changes, while still rejecting any new/edited > 9-char name.
-- 3) Enforce in private.sync_auth_profile() that only users who own an archived
--    past-limited avatar (17 or 18) in public.profiles.unlocked_avatars can set it.
-- 4) Grant & equip avatar 17 (小国王) to the founding 136* account and avatar 18
--    (秋日柠檬) to the founding @qq.com account on existing live deployments.
begin;
set local lock_timeout = '5s';

alter table public.profiles
  add column if not exists unlocked_avatars integer[] not null default '{}';

-- Keep the table-level check at the 24-char legacy ceiling so existing pre-limit
-- nicknames (>9 chars) can update avatar / unlocked_avatars without being blocked,
-- while private.validate_profile_identity() & private.sync_auth_profile() strictly
-- enforce the <= 9-char rule on every newly created or modified nickname.
alter table public.profiles
  drop constraint if exists profiles_display_name_check;
alter table public.profiles
  add constraint profiles_display_name_check
  check (char_length(btrim(display_name)) <= 24);

create or replace function private.validate_profile_identity() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  new.display_name := btrim(new.display_name);
  if new.display_name = '已注销用户'
     and current_setting('role', true) is distinct from 'authenticated'
     and exists(select from public.deletion_requests where user_id = new.id and status = 'executing')
  then
    new.avatar := null;
    return new;
  end if;
  perform private.assert_account_writable(new.id);
  if new.display_name in ('已注销用户','知间朋友') then raise exception 'NICKNAME_RESERVED'; end if;
  if new.display_name = '' and current_setting('role', true) = 'authenticated' then
    raise exception 'NICKNAME_EMPTY';
  end if;
  if char_length(new.display_name) > 9
     and (tg_op = 'INSERT' or new.display_name is distinct from btrim(old.display_name)) then
    raise exception 'NICKNAME_TOO_LONG';
  end if;
  return new;
end $$;
revoke all on function private.validate_profile_identity() from public,anon,authenticated,service_role;

create or replace function private.sync_auth_profile()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  raw_nick text;
  old_nick text;
  nickname text;
  v_avatar int;
  is_unlocked boolean := false;
begin
  if tg_op = 'UPDATE' then
    if (new.raw_user_meta_data -> 'zhijian_profile') is not distinct from
       (old.raw_user_meta_data -> 'zhijian_profile') then
      return new;
    end if;
    if jsonb_typeof(old.raw_user_meta_data -> 'zhijian_profile' -> 'nickname') = 'string' then
      old_nick := btrim(old.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname');
    end if;
  end if;

  if jsonb_typeof(new.raw_user_meta_data -> 'zhijian_profile' -> 'nickname') = 'string' then
    raw_nick := btrim(new.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname');
    if char_length(raw_nick) > 9
       and (tg_op = 'INSERT' or raw_nick is distinct from old_nick) then
      raise exception 'NICKNAME_TOO_LONG' using errcode = '22001';
    end if;
    if char_length(raw_nick) >= 1 then
      if raw_nick = '已注销用户' then
        raise exception 'NICKNAME_RESERVED' using errcode = '22023';
      end if;
      nickname := raw_nick;
    end if;
  end if;

  if jsonb_typeof(new.raw_user_meta_data -> 'zhijian_profile' -> 'avatar') = 'number' then
    v_avatar := (new.raw_user_meta_data -> 'zhijian_profile' ->> 'avatar')::int;
    if v_avatar in (17, 18) then
      select exists (
        select 1
        from public.profiles p
        where p.id = new.id
          and v_avatar = any(p.unlocked_avatars)
      ) into is_unlocked;
      if not is_unlocked then
        raise exception 'AVATAR_LOCKED' using errcode = '42501';
      end if;
    end if;
  end if;

  if nickname is not null then
    begin
      update public.profiles
         set display_name = nickname,
             avatar = coalesce(v_avatar, public.profiles.avatar)
       where id = new.id;
      if not found then
        insert into public.profiles(id, display_name, avatar)
        values (new.id, nickname, v_avatar);
      end if;
    exception
      when unique_violation then
        raise exception 'NICKNAME_TAKEN' using errcode = '23505';
    end;
  elsif v_avatar is not null then
    update public.profiles set avatar = v_avatar where id = new.id;
    if not found then
      insert into public.profiles(id, display_name, avatar)
      values (new.id, '', v_avatar);
    end if;
  end if;

  return new;
end;
$$;

-- One-time grant & equip for the two founding live accounts (skipped cleanly in
-- minimal PGlite test schemas without auth.users.email / raw_app_meta_data).
do $migration$
declare
  u136 uuid;
  uqq uuid;
begin
  if exists (
    select 1 from information_schema.columns
    where table_schema = 'auth' and table_name = 'users' and column_name = 'email'
  ) and exists (
    select 1 from information_schema.columns
    where table_schema = 'auth' and table_name = 'users' and column_name = 'raw_app_meta_data'
  ) then
    select id into u136
    from auth.users
    where lower(coalesce(email, '')) like '136%'
      and created_at < timestamptz '2026-12-15 00:00:00+08'
    order by created_at asc
    limit 1;

    if u136 is not null then
      update public.profiles
         set unlocked_avatars = (
           select array_agg(distinct v order by v)
           from unnest(coalesce(public.profiles.unlocked_avatars, '{}') || array[17]) as v
         )
       where id = u136;
      if not found then
        insert into public.profiles(id, display_name, avatar, unlocked_avatars)
        values (u136, '', 17, array[17]);
      end if;

      update auth.users
      set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb)
            || jsonb_build_object('unlocked_avatars', jsonb_build_array(17)),
          raw_user_meta_data = jsonb_set(
            coalesce(raw_user_meta_data, '{}'::jsonb),
            '{zhijian_profile}',
            coalesce(raw_user_meta_data -> 'zhijian_profile', '{}'::jsonb)
              || jsonb_build_object('avatar', 17),
            true
          )
      where id = u136;
    end if;

    select id into uqq
    from auth.users
    where lower(coalesce(email, '')) like '%@qq.com'
      and created_at < timestamptz '2026-12-15 00:00:00+08'
    order by created_at asc
    limit 1;

    if uqq is not null then
      update public.profiles
         set unlocked_avatars = (
           select array_agg(distinct v order by v)
           from unnest(coalesce(public.profiles.unlocked_avatars, '{}') || array[18]) as v
         )
       where id = uqq;
      if not found then
        insert into public.profiles(id, display_name, avatar, unlocked_avatars)
        values (uqq, '', 18, array[18]);
      end if;

      update auth.users
      set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb)
            || jsonb_build_object('unlocked_avatars', jsonb_build_array(18)),
          raw_user_meta_data = jsonb_set(
            coalesce(raw_user_meta_data, '{}'::jsonb),
            '{zhijian_profile}',
            coalesce(raw_user_meta_data -> 'zhijian_profile', '{}'::jsonb)
              || jsonb_build_object('avatar', 18),
            true
          )
      where id = uqq;
    end if;
  end if;
end $migration$;

commit;
