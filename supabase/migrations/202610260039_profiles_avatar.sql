-- 空间设置的成员展示：同伴可见头像。
-- profiles 此前只有 display_name；头像索引存于本人 auth 元数据，同伴不可读。
-- 1) 增加 profiles.avatar（avatarCatalog 索引，NULL = 未设置）；
-- 2) 一次性回填（本地 PGlite 的 auth.users 无元数据列时自动跳过）；
-- 3) private.sync_auth_profile 触发器扩展为昵称/头像都同步（昵称规则不变）。
-- 读取授权：core 已有表级 grant select on profiles 给 authenticated，新列自动可读；
-- 行级可见性仍由 profile_peer_read 策略限制（仅共享活跃关系的成员）。
begin;

alter table public.profiles add column if not exists avatar integer;

do $$
begin
  if exists (
    select 1 from information_schema.columns
    where table_schema = 'auth' and table_name = 'users'
      and column_name = 'raw_user_meta_data'
  ) then
    update public.profiles p
       set avatar = (u.raw_user_meta_data -> 'zhijian_profile' ->> 'avatar')::int
      from auth.users u
     where u.id = p.id
       and jsonb_typeof(u.raw_user_meta_data -> 'zhijian_profile' -> 'avatar') = 'number';
  end if;
end
$$;

create or replace function private.sync_auth_profile() returns trigger
language plpgsql security definer set search_path='' as $$
declare nickname text; avatar int;
begin
  if tg_op = 'UPDATE' then
    if (new.raw_user_meta_data -> 'zhijian_profile') is not distinct from
       (old.raw_user_meta_data -> 'zhijian_profile') then return new; end if;
  end if;
  if jsonb_typeof(new.raw_user_meta_data -> 'zhijian_profile' -> 'nickname') = 'string'
     and length(btrim(new.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname')) between 1 and 24 then
    nickname := btrim(new.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname');
  end if;
  if jsonb_typeof(new.raw_user_meta_data -> 'zhijian_profile' -> 'avatar') = 'number' then
    avatar := (new.raw_user_meta_data -> 'zhijian_profile' ->> 'avatar')::int;
  end if;
  if nickname is not null then
    insert into public.profiles(id, display_name, avatar)
    values(new.id, nickname, avatar)
    on conflict(id) do update
      set display_name = excluded.display_name,
          avatar = coalesce(excluded.avatar, profiles.avatar);
  elsif avatar is not null then
    insert into public.profiles(id, display_name, avatar)
    values(new.id, '', avatar)
    on conflict(id) do update set avatar = excluded.avatar;
  end if;
  return new;
end $$;

commit;
