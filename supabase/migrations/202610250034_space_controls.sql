-- 空间级控制（用户需求：空间设置里可改名 + 该空间的关系建议小开关）。
-- rename_relationship：任意成员可修改空间名称（双方可见）；名称 btrim 后 1-40 字。
-- set_advice_setting：只更新单个 (空间, 本人) 的建议开关，不影响其他空间的设置，
--   也不重置 last_analyzed_at 每日水位；非成员不写入。
begin;

create or replace function public.rename_relationship(p_relationship uuid, p_name text) returns void
language plpgsql security definer set search_path='' as $$
begin
  if not private.is_member(p_relationship) then raise exception 'FORBIDDEN'; end if;
  if length(btrim(p_name)) not between 1 and 40 then raise exception 'INVALID_NAME'; end if;
  update public.relationships set name = btrim(p_name) where id = p_relationship;
end $$;
revoke all on function public.rename_relationship(uuid,text) from public,anon;
grant execute on function public.rename_relationship(uuid,text) to authenticated;

create or replace function private.set_advice_setting(p_owner uuid, p_relationship uuid, p_enabled boolean) returns void
language plpgsql security definer set search_path='' as $$
begin
  if auth.uid() is not null and auth.uid() <> p_owner then raise exception 'FORBIDDEN'; end if;
  insert into public.relationship_advice_settings(relationship_id, owner_id, enabled)
  select p_relationship, p_owner, p_enabled
  where exists(select 1 from public.relationship_members m
               where m.relationship_id = p_relationship and m.user_id = p_owner)
  on conflict (relationship_id, owner_id)
    do update set enabled = excluded.enabled, updated_at = now();
end $$;
revoke all on function private.set_advice_setting(uuid,uuid,boolean) from public,anon;
grant execute on function private.set_advice_setting(uuid,uuid,boolean) to authenticated, service_role;

create or replace function public.set_advice_setting(p_relationship uuid, p_enabled boolean) returns void
language sql security invoker set search_path='' as $$
  select private.set_advice_setting(auth.uid(), p_relationship, p_enabled);
$$;
revoke all on function public.set_advice_setting(uuid,boolean) from public,anon;
grant execute on function public.set_advice_setting(uuid,boolean) to authenticated;

commit;
