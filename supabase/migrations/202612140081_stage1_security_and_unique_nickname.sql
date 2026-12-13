-- 081 (Stage 1): P0 security lockdown, Realtime cleanup, and 9-char unique nicknames.

-- 1. Seal OpenJiuwen SDK internal tables accidentally created in `public` without RLS.
--    `agent-server` connects as `postgres` (table owner), so revoking `anon`/`authenticated`
--    and enabling RLS with no public policies blocks PostgREST exposure with zero impact on AI.
do $$
declare
  tbl text;
begin
  foreach tbl in array array['kv_store', 'memory_meta', 'scope_user_mapping', 'user_message'] loop
    if to_regclass('public.' || tbl) is not null then
      execute format('revoke all on table public.%I from public, anon, authenticated', tbl);
      execute format('alter table public.%I enable row level security', tbl);
    end if;
  end loop;
end;
$$;

-- 2. Remove retired `public.shared_tasks` from `supabase_realtime` publication when present.
do $$
begin
  if exists (
    select 1
      from pg_publication_tables
     where pubname = 'supabase_realtime'
       and schemaname = 'public'
       and tablename = 'shared_tasks'
  ) then
    execute 'alter publication supabase_realtime drop table public.shared_tasks';
  end if;
end;
$$;

-- 3. Enforce max 9 characters + global case-insensitive uniqueness on `public.profiles.display_name`.
--    NOT VALID preserves any pre-existing legacy >9-char row while strictly enforcing <=9 on
--    all new rows and every future profile update.
alter table public.profiles
  drop constraint if exists profiles_display_name_check;

alter table public.profiles
  add constraint profiles_display_name_check
  check (char_length(btrim(display_name)) <= 9) not valid;

create unique index if not exists profiles_display_name_unique_idx
  on public.profiles (lower(btrim(display_name)))
  where btrim(display_name) <> ''
    and btrim(display_name) <> '已注销用户'
    and btrim(display_name) <> '知间朋友';

-- 4. Keep auth -> profiles sync trigger aligned with 1..9 char rule and clear conflict error.
create or replace function private.sync_auth_profile()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  raw_nick text;
  nickname text;
  avatar int;
begin
  if tg_op = 'UPDATE' then
    if (new.raw_user_meta_data -> 'zhijian_profile') is not distinct from
       (old.raw_user_meta_data -> 'zhijian_profile') then
      return new;
    end if;
  end if;

  if jsonb_typeof(new.raw_user_meta_data -> 'zhijian_profile' -> 'nickname') = 'string' then
    raw_nick := btrim(new.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname');
    if char_length(raw_nick) > 9 then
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
    avatar := (new.raw_user_meta_data -> 'zhijian_profile' ->> 'avatar')::int;
  end if;

  if nickname is not null then
    begin
      insert into public.profiles(id, display_name, avatar)
      values (new.id, nickname, avatar)
      on conflict (id) do update
        set display_name = excluded.display_name,
            avatar = coalesce(excluded.avatar, profiles.avatar);
    exception
      when unique_violation then
        raise exception 'NICKNAME_TAKEN' using errcode = '23505';
    end;
  elsif avatar is not null then
    insert into public.profiles(id, display_name, avatar)
    values (new.id, '', avatar)
    on conflict (id) do update set avatar = excluded.avatar;
  end if;

  return new;
end;
$$;

-- 5. Pre-flight nickname availability RPC for friendly UX before calling GoTrue updateUser.
create or replace function public.check_nickname_available(p_nickname text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_nick text := btrim(coalesce(p_nickname, ''));
  v_len integer := char_length(v_nick);
  v_taken boolean := false;
begin
  if v_uid is null then
    raise exception 'FORBIDDEN';
  end if;

  if v_len = 0 then
    return jsonb_build_object('available', false, 'reason', 'EMPTY');
  end if;

  if v_len > 9 then
    return jsonb_build_object('available', false, 'reason', 'TOO_LONG');
  end if;

  if v_nick in ('已注销用户', '知间朋友') then
    return jsonb_build_object('available', false, 'reason', 'RESERVED');
  end if;

  select exists (
    select 1
      from public.profiles p
     where p.id <> v_uid
       and lower(btrim(p.display_name)) = lower(v_nick)
  ) into v_taken;

  if v_taken then
    return jsonb_build_object('available', false, 'reason', 'TAKEN');
  end if;

  return jsonb_build_object('available', true, 'reason', null);
end;
$$;

revoke all on function public.check_nickname_available(text) from public, anon;
grant execute on function public.check_nickname_available(text) to authenticated;
