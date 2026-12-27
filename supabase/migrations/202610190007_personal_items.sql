-- Personal hub: no relationship membership can grant access to these records.
create table public.personal_items (
 id uuid primary key default gen_random_uuid(),
 owner_id uuid not null default auth.uid() references auth.users on delete cascade,
 kind text not null check(kind in ('memo','todo')),
 content text not null check(length(btrim(content)) between 1 and 4000),
 completed_at timestamptz,
 due_at date,
 ai_opt_in boolean not null default false check(ai_opt_in = false),
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(),
 check(kind='todo' or (completed_at is null and due_at is null))
);
comment on column public.personal_items.ai_opt_in is 'Reserved, locked false until purpose-specific consent and processing are implemented.';
create index personal_items_owner_cursor on public.personal_items(owner_id,created_at desc,id desc);
alter table public.personal_items enable row level security;
grant select,delete on public.personal_items to authenticated;
grant insert(id,kind,content,completed_at,due_at) on public.personal_items to authenticated;
grant update(kind,content,completed_at,due_at) on public.personal_items to authenticated;
create policy personal_items_read on public.personal_items for select to authenticated using(owner_id=auth.uid());
create policy personal_items_insert on public.personal_items for insert to authenticated with check(owner_id=auth.uid());
create policy personal_items_update on public.personal_items for update to authenticated using(owner_id=auth.uid()) with check(owner_id=auth.uid());
create policy personal_items_delete on public.personal_items for delete to authenticated using(owner_id=auth.uid());
create function private.personal_item_timestamp() returns trigger language plpgsql set search_path='' as $$
begin new.updated_at=now(); return new; end $$;
create trigger personal_item_timestamp before update on public.personal_items for each row execute function private.personal_item_timestamp();
revoke all on function private.personal_item_timestamp() from public,anon,authenticated;

create or replace function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 for n in select * from public.negotiations where id in(select negotiation_id from public.negotiation_contributions where user_id=uid) order by id for update loop
  if n.status<>'AGREED' then
   update public.negotiations set status='CANCELLED',current_version=current_version+1,generation_id=null where id=n.id;
   update public.proposals set status='invalidated' where negotiation_id=n.id;
   update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now() where negotiation_id=n.id;
  end if;
 end loop;
 delete from public.negotiation_contributions where user_id=uid;
 delete from public.private_notes where owner_id=uid;
 delete from public.agent_threads where owner_id=uid;
 delete from public.personal_items where owner_id=uid;
end $$;
