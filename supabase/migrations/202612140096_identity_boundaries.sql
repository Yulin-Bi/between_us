-- Keep former pairs separate from new relationships. A locked space stays
-- visible to its remaining member, including that member's private records.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

alter table public.relationships
  add column pairing_locked boolean not null default false;

create function private.seal_former_pairs(p_ids uuid[]) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if coalesce(cardinality(p_ids), 0) = 0 then return; end if;
  update public.relationships set pairing_locked = true
    where id = any(p_ids) and not pairing_locked;

  update public.relationship_invites set revoked_at = clock_timestamp()
    where relationship_id = any(p_ids) and used_at is null and revoked_at is null;

  -- Even if the departing member never wrote a contribution, the existing
  -- negotiation and any in-flight generation belong to the previous pair.
  update public.negotiations set status = 'CANCELLED', generation_id = null,
    generation_started_at = null, current_version = current_version + 1
    where relationship_id = any(p_ids)
      and status not in ('AGREED','CANCELLED','DECLINED','EXPIRED');
  update public.proposals set status = 'invalidated'
    where relationship_id = any(p_ids) and status = 'pending';
  update public.negotiation_contributions c
    set share_with_peer = false, revoked_at = coalesce(c.revoked_at, clock_timestamp())
    from public.negotiations n
    where n.id = c.negotiation_id and n.relationship_id = any(p_ids)
      and n.status = 'CANCELLED' and (c.share_with_peer or c.revoked_at is null);
end $$;
revoke all on function private.seal_former_pairs(uuid[]) from public,anon,authenticated,service_role;

-- A normal new space has epoch 2 (space and founder). Pre-040 spaces
-- started at epoch 1, so check retained evidence of pairing separately.
select private.seal_former_pairs(array(
  select r.id from public.relationships r
  join public.relationship_members m on m.relationship_id = r.id
  left join private.membership_epochs e on e.relationship_id = r.id
  where not r.is_companion and r.status = 'active'
    and not exists (select from public.relationship_members other
      where other.relationship_id = r.id and other.user_id <> m.user_id)
    and (r.created_by <> m.user_id or e.epoch > 2
      or exists (select from public.relationship_invites i where i.relationship_id = r.id and i.used_at is not null)
      or exists (select from public.negotiations n where n.relationship_id = r.id)
      or exists (select from public.relationship_wish_cards c where c.relationship_id = r.id)
      or exists (select from public.relationship_advice a where a.relationship_id = r.id)
      or exists (select from private.ace_advice_playbooks p where p.relationship_id = r.id)
      or exists (select from private.memory_units u where u.relationship_id = r.id and u.scope_type = 'shared'))
));

-- Enforce at both writes, covering short codes, token links and future RPCs.
create function private.reject_reused_pair() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if (select pairing_locked from public.relationships where id = new.relationship_id for update) then
    raise exception 'SPACE_PAIRING_LOCKED';
  end if;
  return new;
end $$;
revoke all on function private.reject_reused_pair() from public,anon,authenticated,service_role;
create trigger reject_reused_pair before insert or update of relationship_id, user_id
  on public.relationship_members for each row execute function private.reject_reused_pair();
create trigger reject_reused_pair before insert or update of relationship_id
  on public.relationship_invites for each row execute function private.reject_reused_pair();

-- The auth row survives anonymization to preserve shared foreign keys.
-- Keep a separate minimal fence after removing the worker's queue entry.
create table private.account_deletion_fences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  completed boolean not null default false
);
alter table private.account_deletion_fences enable row level security;
revoke all on private.account_deletion_fences from public,anon,authenticated,service_role;
insert into private.account_deletion_fences(user_id)
  select user_id from public.deletion_requests where status = 'executing';
-- Only trust the worker's exact anonymized address AND a live Auth ban.
-- Older test/bootstrap schemas may not have these GoTrue columns.
do $$
begin
  if (select count(*) from information_schema.columns where table_schema='auth'
      and table_name='users' and column_name in ('email','banned_until')) = 2 then
    insert into private.account_deletion_fences(user_id, completed)
      select id, true from auth.users
      where email = 'deleted-' || id::text || '@anonymized.invalid' and banned_until > now()
      on conflict do nothing;
  end if;
end $$;

-- Use a shared per-user lock for ordinary requests. Execution takes the
-- exclusive lock after the AI gate, waits out older writes and then sweeps.
create function private.assert_account_writable(p_user uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if p_user is null then raise exception 'UNAUTHENTICATED'; end if;
  perform pg_catalog.pg_advisory_xact_lock_shared(pg_catalog.hashtextextended(p_user::text, 96001));
  if exists (select from private.account_deletion_fences where user_id = p_user)
    or exists (select from public.deletion_requests where user_id = p_user and status = 'executing')
  then raise exception 'DELETION_IN_PROGRESS'; end if;
end $$;
revoke all on function private.assert_account_writable(uuid) from public,anon,authenticated,service_role;

create function private.check_request_identity() returns uuid
language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  headers jsonb := nullif(current_setting('request.headers', true), '')::jsonb;
begin
  if uid is null then raise exception 'UNAUTHENTICATED'; end if;
  if headers ? 'x-expected-user-id'
     and lower(headers->>'x-expected-user-id') is distinct from uid::text then
    raise exception 'ACCOUNT_CHANGED';
  end if;
  perform private.assert_account_writable(uid);
  return uid;
end $$;
revoke all on function private.check_request_identity() from public,anon,authenticated,service_role;

create function private.guard_account_write() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  -- PostgREST's SET LOCAL ROLE survives SECURITY DEFINER calls. Maintenance
  -- transactions and service_role cleanup must be able to remove blocked rows.
  if current_setting('role', true) = 'authenticated' or session_user = 'authenticated' then
    perform private.check_request_identity();
  end if;
  return null;
end $$;
revoke all on function private.guard_account_write() from public,anon,authenticated,service_role;

-- Check once per statement, after existing advisory gates. This also covers
-- authenticated RPCs that write as the table owner, outside table RLS.
do $$
declare tbl regclass;
begin
  foreach tbl in array array[
    'public.profiles','public.relationships','public.relationship_members','public.relationship_invites',
    'public.private_notes','public.personal_items','public.private_insights','public.ai_permissions',
    'public.agent_threads','public.agent_messages','public.review_jobs','public.personal_reviews',
    'public.negotiations','public.negotiation_contributions','public.contribution_versions',
    'public.proposals','public.proposal_votes','public.shared_tasks','public.relationship_wish_cards',
    'public.lightweight_agreements','public.wish_card_replies','public.relationship_advice',
    'public.relationship_advice_settings','public.advice_feedback','public.deletion_requests',
    'public.plaza_posts','public.plaza_comments','public.plaza_post_likes','public.plaza_reports',
    'public.plaza_user_state','public.plaza_hidden_posts','public.drift_bottles','public.drift_user_state',
    'private.preference_state','private.profile_entries','private.memory_consents','private.memory_units',
    'private.memory_suppressions','private.memory_confirmations','private.chat_requests',
    'private.ai_usage','private.advice_feedback_evolutions','private.processing_epochs'
  ]::regclass[] loop
    execute format('create trigger zz_guard_account_write before insert or update or delete on %s
      for each statement execute function private.guard_account_write()', tbl);
  end loop;
end $$;

-- Keep client profile updates compatible, but apply the same reserved-name
-- rules to Auth synchronization and direct table writes. Leave legacy rows
-- untouched. Empty names are only for the Auth avatar-only placeholder.
create function private.validate_profile_identity() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  new.display_name := btrim(new.display_name);
  if new.display_name = '已注销用户'
     and current_setting('role', true) is distinct from 'authenticated'
     and exists(select from public.deletion_requests where user_id = new.id and status = 'executing')
  then
    new.avatar := null;
    return new;
  end if;
  perform private.assert_account_writable(new.id);
  if new.display_name in ('已注销用户','知间朋友') then raise exception 'NICKNAME_RESERVED'; end if;
  if new.display_name = '' and current_setting('role', true) = 'authenticated' then
    raise exception 'NICKNAME_EMPTY';
  end if;
  if char_length(new.display_name) > 9 then raise exception 'NICKNAME_TOO_LONG'; end if;
  return new;
end $$;
revoke all on function private.validate_profile_identity() from public,anon,authenticated,service_role;
create trigger validate_profile_identity before insert or update on public.profiles
  for each row execute function private.validate_profile_identity();

create or replace function public.request_account_deletion() returns timestamptz
language plpgsql security definer set search_path = '' as $$
declare uid uuid; deadline timestamptz;
begin
  perform private.lock_ai_state();
  uid := private.check_request_identity();
  select scheduled_at into deadline from public.deletion_requests where user_id = uid for update;
  if found then return deadline; end if;
  insert into public.deletion_requests(user_id) values (uid) returning scheduled_at into deadline;
  return deadline;
end $$;

-- Refresh just the owner's processing epoch. Deleted or edited sources,
-- changed consents, changed membership and stale comparison parents fail
-- closed. Neither the archived state nor the content/version is modified.
create function private.refresh_archived_authorization(p_owner uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare epoch_now bigint;
begin
  select epoch into epoch_now from private.processing_epochs where user_id = p_owner;
  if not found then return; end if;
  with candidates as (
    select m.id, jsonb_set(m.authorization_snapshot, array['processing_epochs',p_owner::text],
      to_jsonb(epoch_now), false) as refreshed
    from private.memory_units m
    where m.owner_id = p_owner and m.scope_type = 'personal' and m.lifecycle_state = 'archived'
      and m.content is not null and m.authorization_snapshot->'processing_epochs' ? p_owner::text
      and (m.relationship_id is null or private.is_member(m.relationship_id))
      and exists (select from private.memory_sources where memory_id = m.id)
      and not exists (
        select from private.memory_comparison_dependencies d
        where d.memory_id = m.id and not exists (
          select from private.memory_units parent where parent.id = d.input_memory_id
            and parent.version = d.input_version and private.memory_unit_valid(parent.id)))
  )
  update private.memory_units m set authorization_snapshot = c.refreshed
    from candidates c where m.id = c.id and m.authorization_snapshot is distinct from c.refreshed
    and not exists (
      select from private.memory_sources s where s.memory_id = c.id and (
        not exists (select from private.source_revisions v where v.source_table = s.source_table
          and v.source_id = s.source_id and v.owner_id = p_owner
          and v.revision = s.source_version and not v.deleted)
        or private.memory_source_authorization(s.source_table,s.source_id) is distinct from c.refreshed
      ));
end $$;
revoke all on function private.refresh_archived_authorization(uuid) from public,anon,authenticated,service_role;

create or replace function public.withdraw_account_deletion() returns void
language plpgsql security definer set search_path = '' as $$
declare uid uuid;
begin
  perform private.lock_ai_state();
  uid := private.check_request_identity();
  delete from public.deletion_requests where user_id = uid and status = 'pending';
  if found then perform private.refresh_archived_authorization(uid); end if;
end $$;

-- Retain all cleanup introduced through 086, without exposing a second
-- entry point that can skip the account fence and former-pair checks.
alter function public.execute_account_deletion(uuid) set schema private;
alter function private.execute_account_deletion(uuid) rename to execute_account_deletion_086;
revoke all on function private.execute_account_deletion_086(uuid) from public,anon,authenticated,service_role;

create function public.execute_account_deletion(p_user uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare req public.deletion_requests;
begin
  if p_user is null then raise exception 'DELETION_NOT_DUE'; end if;
  perform private.lock_ai_state();
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_user::text, 96001));
  select * into req from public.deletion_requests where user_id = p_user for update;
  if not found then
    if exists (select from private.account_deletion_fences where user_id = p_user and completed)
      then return; end if;
    raise exception 'DELETION_NOT_DUE';
  end if;
  if req.status <> 'executing' and req.scheduled_at > now() then raise exception 'DELETION_NOT_DUE'; end if;
  insert into private.account_deletion_fences(user_id) values (p_user) on conflict do nothing;
  perform private.seal_former_pairs(array(
    select r.id from public.relationships r
    join public.relationship_members m on m.relationship_id = r.id
    where m.user_id = p_user and r.status = 'active' and not r.is_companion
      and exists (select from public.relationship_members other
        where other.relationship_id = r.id and other.user_id <> p_user)
  ));
  perform private.execute_account_deletion_086(p_user);
end $$;

create or replace function public.complete_account_deletion(p_user uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare phase text;
begin
  perform private.lock_ai_state();
  select status into phase from public.deletion_requests where user_id = p_user for update;
  if not found then return; end if;
  if phase <> 'executing' then raise exception 'DELETION_NOT_DUE'; end if;
  -- Also sweep accounts already executing when this migration landed.
  perform public.execute_account_deletion(p_user);
  update private.account_deletion_fences set completed = true where user_id = p_user;
  delete from public.deletion_requests where user_id = p_user and status = 'executing';
end $$;

revoke all on function public.execute_account_deletion(uuid),public.complete_account_deletion(uuid)
  from public,anon,authenticated;
grant execute on function public.execute_account_deletion(uuid),public.complete_account_deletion(uuid)
  to service_role;
revoke all on function public.request_account_deletion(),public.withdraw_account_deletion()
  from public,anon,service_role;
grant execute on function public.request_account_deletion(),public.withdraw_account_deletion()
  to authenticated;
notify pgrst, 'reload schema';
commit;
