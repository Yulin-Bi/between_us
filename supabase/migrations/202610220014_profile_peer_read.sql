-- 展示层（卡片落款等）需要关系成员互读对方的显示名。
-- 现状：昵称只存在 auth 元数据里（本人可见），profiles 表从未被写入且只允许读自己的行。

-- 1) 一次性回填：把 auth 元数据里已保存的昵称同步进 profiles.display_name。
--    本地单测（PGlite）的 auth.users 没有 raw_user_meta_data 列，检查后自动跳过。
do $$
begin
  if exists (
    select 1 from information_schema.columns
    where table_schema = 'auth' and table_name = 'users'
      and column_name = 'raw_user_meta_data'
  ) then
    insert into public.profiles (id, display_name)
    select u.id,
           coalesce(nullif(btrim(u.raw_user_meta_data -> 'zhijian_profile' ->> 'nickname'), ''), '')
    from auth.users u
    on conflict (id) do update
      set display_name = excluded.display_name;
  end if;
end
$$;

-- 2) 放宽读取（仅 select）：共享至少一段有效关系的成员可互读 profiles。
--    其余隐私模型（私人笔记、贡献内容等）不受影响。
create policy profile_peer_read on public.profiles
  for select to authenticated
  using (
    exists (
      select 1
      from public.relationship_members me
      join public.relationship_members peer
        on peer.relationship_id = me.relationship_id
      join public.relationships r
        on r.id = me.relationship_id and r.status = 'active'
      where me.user_id = auth.uid()
        and peer.user_id = profiles.id
    )
  );
