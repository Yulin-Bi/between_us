create table public.ai_permissions (
 owner_id uuid not null references auth.users on delete cascade,
 scope text not null check(scope in ('memo','emotion')),
 enabled boolean not null default false,
 version integer not null default 1,
 updated_at timestamptz not null default now(),
 primary key(owner_id,scope)
);
alter table public.ai_permissions enable row level security;
grant select on public.ai_permissions to authenticated;
create policy ai_permissions_read on public.ai_permissions for select to authenticated using(owner_id=auth.uid());
create table public.private_insights (
 id uuid primary key default gen_random_uuid(),
 owner_id uuid not null references auth.users on delete cascade,
 scope text not null check(scope in ('memo','emotion')),
 relationship_id uuid references public.relationships on delete cascade,
 permission_version integer not null,
 content text not null check(length(content) between 1 and 8000),
 source_count integer not null check(source_count between 1 and 20),
 created_at timestamptz not null default now(),
 check((scope='memo' and relationship_id is null) or (scope='emotion' and relationship_id is not null))
);
create index private_insights_owner on public.private_insights(owner_id,scope,created_at desc);
alter table public.private_insights enable row level security;
grant select,delete on public.private_insights to authenticated;
create policy insights_read on public.private_insights for select to authenticated using(owner_id=auth.uid() and (relationship_id is null or private.is_member(relationship_id)) and exists(select 1 from public.ai_permissions p where p.owner_id=auth.uid() and p.scope=private_insights.scope and p.enabled and p.version=private_insights.permission_version));
create policy insights_delete on public.private_insights for delete to authenticated using(owner_id=auth.uid());
create function public.set_ai_permission(target_scope text,allow_processing boolean) returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();
begin
 if uid is null or target_scope not in ('memo','emotion') or target_scope is null or allow_processing is null then raise exception 'FORBIDDEN'; end if;
 insert into public.ai_permissions(owner_id,scope) values(uid,target_scope) on conflict do nothing;
 perform 1 from public.ai_permissions where owner_id=uid and scope=target_scope for update;
 update public.ai_permissions set enabled=allow_processing,version=version+1,updated_at=now() where owner_id=uid and scope=target_scope and enabled is distinct from allow_processing;
 if not allow_processing then delete from public.private_insights where owner_id=uid and scope=target_scope; end if;
end $$;
revoke all on function public.set_ai_permission(text,boolean) from public,anon;
grant execute on function public.set_ai_permission(text,boolean) to authenticated;
create function public.save_insight_admin(actor uuid,target_scope text,rid uuid,expected_version integer,answer text,item_count integer) returns uuid language plpgsql security definer set search_path='' as $$
declare result uuid;
begin
 perform 1 from public.ai_permissions where owner_id=actor and scope=target_scope and enabled and version=expected_version for update;
 if not found then raise exception 'FORBIDDEN'; end if;
 if target_scope='emotion' then
  perform 1 from public.relationships r join public.relationship_members m on m.relationship_id=r.id where r.id=rid and r.status='active' and m.user_id=actor for update of r;
  if not found then raise exception 'FORBIDDEN'; end if;
 end if;
 insert into public.private_insights(owner_id,scope,relationship_id,permission_version,content,source_count) values(actor,target_scope,rid,expected_version,answer,item_count) returning id into result;
 return result;
end $$;
revoke all on function public.save_insight_admin(uuid,text,uuid,integer,text,integer) from public,anon,authenticated;
grant execute on function public.save_insight_admin(uuid,text,uuid,integer,text,integer) to service_role;
create or replace function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 update public.ai_permissions set enabled=false,version=version+1,updated_at=now() where owner_id=uid;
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
 delete from public.private_insights where owner_id=uid;

end $$;

