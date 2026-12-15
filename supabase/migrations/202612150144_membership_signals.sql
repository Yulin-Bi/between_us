begin;
set local lock_timeout = '4s';

-- Realtime v2.34 cannot apply row policies to DELETE. A deleted membership's
-- composite key identifies both the user and the space. Publish only a refresh
-- signal per user. Its own deletion on account removal exposes a random key.
create table public.membership_signals (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references auth.users(id) on delete cascade,
  changed_at timestamptz not null default clock_timestamp()
);
alter table public.membership_signals enable row level security;
revoke all on public.membership_signals from public, anon, authenticated;
grant select on public.membership_signals to authenticated;
create policy own_membership_signal on public.membership_signals
  for select to authenticated using (user_id = (select auth.uid()));

create function private.signal_membership_change() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  previous_space uuid;
  previous_user uuid;
  next_space uuid;
  next_user uuid;
begin
  if tg_op <> 'INSERT' then
    previous_space := old.relationship_id;
    previous_user := old.user_id;
  end if;
  if tg_op <> 'DELETE' then
    next_space := new.relationship_id;
    next_user := new.user_id;
  end if;

  -- Include departing users even after the membership is gone. Skip deleted
  -- accounts during FK cascades and the shared non-interactive companion.
  insert into public.membership_signals(user_id)
    select u.id from auth.users u
    join (
      select m.user_id from public.relationship_members m
        where m.relationship_id in (previous_space, next_space)
      union select previous_user
      union select next_user
    ) recipients on recipients.user_id = u.id
    where u.id <> private.mango_companion_id()
    order by u.id
    on conflict (user_id) do update set changed_at = excluded.changed_at;
  return null;
end $$;
revoke all on function private.signal_membership_change() from public, anon, authenticated, service_role;
create trigger signal_membership_change
  after insert or update or delete on public.relationship_members
  for each row execute function private.signal_membership_change();

do $$
begin
  if exists (select from pg_publication where pubname = 'supabase_realtime') then
    alter publication supabase_realtime drop table public.relationship_members;
    alter publication supabase_realtime add table public.membership_signals;
  end if;
end $$;
commit;
