-- A-04：关系建议。
-- 关系建议设置：以空间为粒度，开启后 AI 可分析自己的情绪并向对方推送建议。
-- 建议内容：写给接收方的简短关怀提示。
begin;

-- 每个 (空间, 用户) 一行：用户是否允许 AI 分析自己在该空间的情绪并给对方推建议。
create table public.relationship_advice_settings (
  id uuid primary key default gen_random_uuid(),
  relationship_id uuid not null references public.relationships on delete cascade,
  owner_id uuid not null references auth.users on delete cascade,
  enabled boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(relationship_id, owner_id)
);
create index on public.relationship_advice_settings(owner_id);
alter table public.relationship_advice_settings enable row level security;
revoke all on public.relationship_advice_settings from anon, authenticated;
grant select on public.relationship_advice_settings to authenticated;
create policy advice_settings_read on public.relationship_advice_settings
  for select to authenticated
  using(owner_id = auth.uid());

-- RPC：批量保存设置（service_role 或本人）。
create or replace function private.set_advice_settings(p_owner uuid, items jsonb) returns void
language plpgsql security definer set search_path='' as $$
begin
  if auth.uid() is not null and auth.uid() <> p_owner then raise exception 'FORBIDDEN'; end if;
  delete from public.relationship_advice_settings where owner_id = p_owner;
  insert into public.relationship_advice_settings(relationship_id, owner_id, enabled)
  select (item->>'relationshipId')::uuid, p_owner, (item->>'enabled')::boolean
  from jsonb_array_elements(items) as item
  where (item->>'enabled')::boolean is true
    and exists(select 1 from public.relationship_members m
               where m.relationship_id = (item->>'relationshipId')::uuid
                 and m.user_id = p_owner);
end $$;
revoke all on function private.set_advice_settings(uuid,jsonb) from public,anon;
grant execute on function private.set_advice_settings(uuid,jsonb) to authenticated, service_role;

-- 建议内容：AI 分析 source 的情绪后写给 target 的关怀提示。
create table public.relationship_advice (
  id uuid primary key default gen_random_uuid(),
  relationship_id uuid not null references public.relationships on delete cascade,
  source_user_id uuid not null references auth.users on delete cascade,
  target_user_id uuid not null references auth.users on delete cascade,
  advice text not null check(length(btrim(advice)) between 1 and 500),
  is_read boolean not null default false,
  created_at timestamptz not null default now()
);
create index on public.relationship_advice(target_user_id, created_at desc);
alter table public.relationship_advice enable row level security;
revoke all on public.relationship_advice from anon, authenticated;
grant select on public.relationship_advice to authenticated;
-- 仅接收方可读
create policy advice_read on public.relationship_advice
  for select to authenticated
  using(target_user_id = auth.uid());
-- 接收方可标记已读（触发器更新 is_read）
create or replace function public.mark_advice_read(advice_id uuid) returns void
language sql security invoker set search_path='' as $$
  update public.relationship_advice set is_read = true
  where id = advice_id and target_user_id = auth.uid();
$$;
revoke all on function public.mark_advice_read(uuid) from public,anon;
grant execute on function public.mark_advice_read(uuid) to authenticated;

do $$begin
  if exists(select 1 from pg_publication where pubname='supabase_realtime') then
    alter publication supabase_realtime add table public.relationship_advice;
  end if;
end$$;

commit;
