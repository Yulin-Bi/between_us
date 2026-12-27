begin;

-- Auth metadata and the peer-visible nickname commit in one transaction.
-- No broader client UPDATE grants (particularly on profiles.id) are needed.
create function private.sync_auth_profile() returns trigger
language plpgsql security definer set search_path='' as $$
declare nickname text;
begin
  if tg_op = 'UPDATE' then
    if (new.raw_user_meta_data -> 'zhijian_profile') is not distinct from
       (old.raw_user_meta_data -> 'zhijian_profile') then return new; end if;
  end if;
  if jsonb_typeof(new.raw_user_meta_data -> 'zhijian_profile' -> 'nickname') is distinct from 'string' then return new; end if;
  nickname := btrim(new.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname');
  if length(nickname) < 1 or length(nickname) > 24 then return new; end if;
  insert into public.profiles(id,display_name) values(new.id,nickname)
  on conflict(id) do update set display_name=excluded.display_name;
  return new;
end $$;
revoke all on function private.sync_auth_profile() from public,anon,authenticated,service_role;
create trigger sync_auth_profile after insert or update of raw_user_meta_data on auth.users
for each row execute function private.sync_auth_profile();

-- Repair display names left behind by earlier partial client saves.
insert into public.profiles(id,display_name)
select id,btrim(raw_user_meta_data -> 'zhijian_profile' ->> 'nickname') from auth.users
where jsonb_typeof(raw_user_meta_data -> 'zhijian_profile' -> 'nickname')='string'
and length(btrim(raw_user_meta_data -> 'zhijian_profile' ->> 'nickname')) between 1 and 24
on conflict(id) do update set display_name=excluded.display_name;
commit;
