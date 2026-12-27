-- Fixed product schedules. Existing consent and completed reviews are preserved.
begin;
alter table public.ai_permissions drop constraint ai_permissions_cadence_days_check;
drop trigger review_runtime_guard on public.ai_permissions;

-- Old in-flight windows must not publish after their schedule is replaced.
update public.review_jobs j set status='cancelled',lease_token=null,lease_until=null
from public.ai_permissions p
where j.owner_id=p.owner_id and j.scope=p.scope and j.status in ('pending','running')
  and p.cadence_days<>case p.scope when 'memo' then 7 else 5 end;
update public.ai_permissions
set cadence_days=case scope when 'memo' then 7 else 5 end,
    next_run_at=case when auto_enabled then
      ((now() at time zone 'Asia/Shanghai')::date + case scope when 'memo' then 7 else 5 end + time '08:00') at time zone 'Asia/Shanghai'
      else null end
where cadence_days<>case scope when 'memo' then 7 else 5 end;

alter table public.ai_permissions alter column cadence_days set default 7;
alter table public.ai_permissions add constraint ai_permissions_cadence_days_check
  check ((scope='memo' and cadence_days=7) or (scope='emotion' and cadence_days=5));
create function private.initialize_review_cadence() returns trigger
language plpgsql set search_path='' as $$
begin
  new.cadence_days=case new.scope when 'memo' then 7 else 5 end;
  return new;
end $$;
revoke all on function private.initialize_review_cadence() from public,anon,authenticated;
create trigger initialize_review_cadence before insert on public.ai_permissions
for each row execute function private.initialize_review_cadence();
create trigger review_runtime_guard before update on public.ai_permissions
for each row execute function private.ensure_review_runtime();

-- Remove the client-controlled frequency parameter entirely.
drop function public.configure_review(text,boolean,integer);
create function public.configure_review(target_scope text,allow_processing boolean) returns void
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); p public.ai_permissions; days integer;
begin
  if uid is null or target_scope is null or target_scope not in ('memo','emotion') or allow_processing is null then raise exception 'FORBIDDEN'; end if;
  days=case target_scope when 'memo' then 7 else 5 end;
  insert into public.ai_permissions(owner_id,scope) values(uid,target_scope) on conflict do nothing;
  select * into p from public.ai_permissions where owner_id=uid and scope=target_scope for update;
  if p.enabled=allow_processing and p.auto_enabled=allow_processing then return; end if;
  update public.ai_permissions set enabled=allow_processing,auto_enabled=allow_processing,version=version+1,updated_at=now(),
    next_run_at=case when allow_processing then ((now() at time zone 'Asia/Shanghai')::date + days + time '08:00') at time zone 'Asia/Shanghai' else null end
    where owner_id=uid and scope=target_scope;
  if not allow_processing then delete from public.private_insights where owner_id=uid and scope=target_scope; end if;
end $$;
revoke all on function public.configure_review(text,boolean) from public,anon;
grant execute on function public.configure_review(text,boolean) to authenticated;
commit;
