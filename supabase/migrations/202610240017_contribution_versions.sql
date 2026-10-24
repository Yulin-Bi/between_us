-- 协商回看：保存每个版本的想法历史。
-- negotiation_contributions 是 upsert（覆盖式），历史版本的想法会丢失；
-- 此迁移通过触发器自动把每次 draft/approve 的内容按版本号存档。
begin;

create table public.contribution_versions (
  id uuid primary key default gen_random_uuid(),
  negotiation_id uuid not null references public.negotiations on delete cascade,
  user_id uuid not null references auth.users on delete cascade,
  version integer not null,
  brief text not null,
  created_at timestamptz not null default now(),
  unique(negotiation_id, user_id, version)
);

alter table public.contribution_versions enable row level security;
grant select on public.contribution_versions to authenticated;

create policy contribution_versions_read on public.contribution_versions
  for select to authenticated
  using(user_id = auth.uid());

-- 每次想法被保存/提交时，自动按当前版本号存档。
create function private.record_contribution_version() returns trigger
language plpgsql security definer set search_path='' as $$
declare v integer;
begin
  select current_version into v from public.negotiations where id = new.negotiation_id;
  insert into public.contribution_versions(negotiation_id, user_id, version, brief)
  values(new.negotiation_id, new.user_id, v, new.private_draft)
  on conflict (negotiation_id, user_id, version) do update
    set brief = excluded.brief, created_at = excluded.created_at;
  return new;
end $$;

revoke all on function private.record_contribution_version() from public, anon, authenticated;

create trigger contribution_version_tracker
  after insert or update of private_draft on public.negotiation_contributions
  for each row execute function private.record_contribution_version();

-- 存量数据回填：把当前贡献表的内容按当前版本号存入历史表。
insert into public.contribution_versions(negotiation_id, user_id, version, brief)
select c.negotiation_id, c.user_id, n.current_version, c.private_draft
from public.negotiation_contributions c
join public.negotiations n on n.id = c.negotiation_id
on conflict do nothing;

commit;
