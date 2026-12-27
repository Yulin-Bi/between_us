-- Fail closed until an operator explicitly installs the scheduled dispatcher.
create table public.review_runtime (
  id boolean primary key default true check(id),
  ready boolean not null default false
);
insert into public.review_runtime(id,ready) values(true,false);
alter table public.review_runtime enable row level security;
grant select on public.review_runtime to authenticated;
create policy review_runtime_read on public.review_runtime for select to authenticated using(true);
create function private.ensure_review_runtime() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  if new.auto_enabled and (not old.auto_enabled or new.cadence_days<>old.cadence_days)
    and not exists(select 1 from public.review_runtime where ready) then
    raise exception 'SCHEDULER_UNAVAILABLE';
  end if;
  return new;
end $$;
revoke all on function private.ensure_review_runtime() from public,anon,authenticated;
create trigger review_runtime_guard before update on public.ai_permissions
for each row execute function private.ensure_review_runtime();
