-- New project only. No destructive changes to pre-existing data.
create schema if not exists private;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated, service_role;

create table public.profiles (
 id uuid primary key references auth.users(id) on delete cascade,
 display_name text not null default '' check (length(display_name)<=40),
 created_at timestamptz not null default now()
);
create table public.relationships (
 id uuid primary key default gen_random_uuid(),
 name text not null check(length(name) between 1 and 40),
 type text not null check(type in ('couple','friend','roommate','family','partner','custom')),
 created_by uuid not null references auth.users(id),
 status text not null default 'active' check(status in ('active','closed')),
 created_at timestamptz not null default now()
);
create table public.relationship_members (
 relationship_id uuid not null references public.relationships on delete cascade,
 user_id uuid not null references auth.users on delete cascade,
 joined_at timestamptz not null default now(),
 primary key(relationship_id,user_id)
);
create index on public.relationship_members(user_id,relationship_id);
create table public.relationship_invites (
 id uuid primary key default gen_random_uuid(),
 relationship_id uuid not null references public.relationships on delete cascade,
 token_hash text unique not null check(length(token_hash)=64),
 created_by uuid not null references auth.users,
 expires_at timestamptz not null,
 used_at timestamptz,
 revoked_at timestamptz,
 created_at timestamptz not null default now()
);
create table public.private_notes (
 id uuid primary key default gen_random_uuid(),
 relationship_id uuid not null references public.relationships on delete cascade,
 owner_id uuid not null default auth.uid() references auth.users on delete cascade,
 content text not null check(length(btrim(content)) between 1 and 4000),
 mood text not null default '平静' check(length(mood)<=20),
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now()
);
create index on public.private_notes(owner_id,relationship_id,created_at desc);
create table public.agent_threads (
 id uuid primary key default gen_random_uuid(),
 relationship_id uuid not null references public.relationships on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,
 created_at timestamptz not null default now(),
 unique(id,owner_id,relationship_id)
);
create table public.agent_messages (
 id uuid primary key default gen_random_uuid(),
 thread_id uuid not null,
 owner_id uuid not null references auth.users on delete cascade,
 relationship_id uuid not null,
 role text not null check(role in ('user','assistant')),
 content text not null check(length(content) between 1 and 8000),
 created_at timestamptz not null default now(),
 foreign key(thread_id,owner_id,relationship_id) references public.agent_threads(id,owner_id,relationship_id) on delete cascade
);
create index on public.agent_messages(owner_id,relationship_id,created_at desc);
create table public.negotiations (
 id uuid primary key default gen_random_uuid(),
 relationship_id uuid not null references public.relationships on delete cascade,
 created_by uuid not null references auth.users,
 topic text not null check(length(btrim(topic)) between 1 and 120),
 status text not null default 'INVITED' check(status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING','AGREED','CANCELLED','DECLINED','EXPIRED','FAILED')),
 current_version integer not null default 1 check(current_version>0),
 generation_id uuid,
 generation_started_at timestamptz,
 expires_at timestamptz not null default now()+interval '7 days',
 created_at timestamptz not null default now(),
 unique(id,relationship_id)
);
create table public.negotiation_contributions (
 negotiation_id uuid not null references public.negotiations on delete cascade,
 user_id uuid not null references auth.users on delete cascade,
 private_draft text not null default '' check(length(private_draft)<=2000),
 approved_brief text check(length(approved_brief)<=2000),
 consent_version integer,
 approved_at timestamptz,
 revoked_at timestamptz,
 primary key(negotiation_id,user_id)
);
create table public.proposals (
 id uuid primary key default gen_random_uuid(),
 negotiation_id uuid not null,
 relationship_id uuid not null,
 version integer not null,
 title text not null check(length(title) between 1 and 100),
 description text not null check(length(description)<=2000),
 rationale_public text not null check(length(rationale_public)<=1000),
 tasks_json jsonb not null check(jsonb_typeof(tasks_json)='array'),
 status text not null default 'pending' check(status in ('pending','agreed','invalidated')),
 created_at timestamptz not null default now(),
 unique(negotiation_id,version),
 unique(id,relationship_id),
 foreign key(negotiation_id,relationship_id) references public.negotiations(id,relationship_id) on delete cascade
);
create table public.proposal_votes (
 proposal_id uuid not null references public.proposals on delete cascade,
 user_id uuid not null references auth.users on delete cascade,
 decision text not null check(decision in ('accept','reject','revise')),
 voted_at timestamptz not null default now(),
 primary key(proposal_id,user_id)
);
create table public.shared_tasks (
 id uuid primary key default gen_random_uuid(),
 relationship_id uuid not null,
 proposal_id uuid not null,
 task_index integer not null,
 title text not null check(length(title) between 1 and 160),
 status text not null default 'open' check(status in ('open','done')),
 created_at timestamptz not null default now(),
 unique(proposal_id,task_index),
 foreign key(proposal_id,relationship_id) references public.proposals(id,relationship_id) on delete cascade
);
create table public.audit_events (
 id uuid primary key default gen_random_uuid(), actor_id uuid references auth.users on delete set null,
 event_type text not null, target_id uuid, created_at timestamptz not null default now()
);
create table private.ai_usage (
 user_id uuid not null references auth.users on delete cascade, day date not null default current_date,
 calls integer not null default 0, last_call timestamptz not null default now(), primary key(user_id,day)
);

create function private.is_member(rid uuid) returns boolean language sql stable security definer set search_path = '' as $$
 select exists(select 1 from public.relationship_members m join public.relationships r on r.id=m.relationship_id
 where m.relationship_id=rid and m.user_id=(select auth.uid()) and r.status='active');
$$;
revoke all on function private.is_member(uuid) from public,anon;
grant execute on function private.is_member(uuid) to authenticated;

do $$ declare t text; begin
 foreach t in array array['profiles','relationships','relationship_members','relationship_invites','private_notes','agent_threads','agent_messages','negotiations','negotiation_contributions','proposals','proposal_votes','shared_tasks','audit_events'] loop
 execute format('alter table public.%I enable row level security',t);
 execute format('revoke all on public.%I from anon,authenticated',t);
 end loop;
end $$;
grant select,insert on public.profiles to authenticated;
grant update(display_name) on public.profiles to authenticated;
create policy profile_read on public.profiles for select to authenticated using(id=auth.uid());
create policy profile_insert on public.profiles for insert to authenticated with check(id=auth.uid());
create policy profile_update on public.profiles for update to authenticated using(id=auth.uid()) with check(id=auth.uid());
grant select on public.relationships,public.relationship_members,public.agent_threads,public.agent_messages,public.negotiations,public.negotiation_contributions,public.proposals,public.proposal_votes,public.shared_tasks to authenticated;
create policy relation_read on public.relationships for select to authenticated using(private.is_member(id));
create policy members_read on public.relationship_members for select to authenticated using(private.is_member(relationship_id));
grant select,insert,delete on public.private_notes to authenticated;
grant update(content,mood,updated_at) on public.private_notes to authenticated;
create policy note_read on public.private_notes for select to authenticated using(owner_id=auth.uid() and private.is_member(relationship_id));
create policy note_insert on public.private_notes for insert to authenticated with check(owner_id=auth.uid() and private.is_member(relationship_id));
create policy note_update on public.private_notes for update to authenticated using(owner_id=auth.uid() and private.is_member(relationship_id)) with check(owner_id=auth.uid() and private.is_member(relationship_id));
create policy note_delete on public.private_notes for delete to authenticated using(owner_id=auth.uid() and private.is_member(relationship_id));
create policy thread_read on public.agent_threads for select to authenticated using(owner_id=auth.uid() and private.is_member(relationship_id));
create policy message_read on public.agent_messages for select to authenticated using(owner_id=auth.uid() and private.is_member(relationship_id));
create policy negotiation_read on public.negotiations for select to authenticated using(private.is_member(relationship_id));
create policy contribution_read on public.negotiation_contributions for select to authenticated using(user_id=auth.uid() and exists(select 1 from public.negotiations n where n.id=negotiation_id and private.is_member(n.relationship_id)));
create policy proposal_read on public.proposals for select to authenticated using(private.is_member(relationship_id) and status<>'invalidated');
create policy vote_read on public.proposal_votes for select to authenticated using(exists(select 1 from public.proposals p where p.id=proposal_id and private.is_member(p.relationship_id)));
create policy task_read on public.shared_tasks for select to authenticated using(private.is_member(relationship_id));
-- Invites and audit: no client privileges and no client policy. Deny all four operations.

create function private.cap_members() returns trigger language plpgsql security definer set search_path='' as $$
begin
 perform 1 from public.relationships where id=new.relationship_id for update;
 if (select count(*) from public.relationship_members where relationship_id=new.relationship_id)>=2 then raise exception 'SPACE_FULL'; end if;
 return new;
end $$;
revoke all on function private.cap_members() from public,anon,authenticated;
create trigger member_cap before insert on public.relationship_members for each row execute function private.cap_members();

-- Authenticated callers cannot impersonate actor_id: identity is taken from auth.uid().
create function private.relationship_action(action text,payload jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); rid uuid; inv public.relationship_invites; result jsonb;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 if action='create' then
  insert into public.relationships(name,type,created_by) values(btrim(payload->>'name'),payload->>'type',uid) returning id into rid;
  insert into public.relationship_members values(rid,uid,now());
  return jsonb_build_object('id',rid);
 elsif action='accept' then
  select * into inv from public.relationship_invites where token_hash=payload->>'tokenHash';
  if not found then raise exception 'INVITE_INVALID'; end if;
  perform 1 from public.relationships where id=inv.relationship_id and status='active' for update;
  if not found then raise exception 'SPACE_CLOSED'; end if;
  select * into inv from public.relationship_invites where id=inv.id for update;
  if inv.used_at is not null or inv.revoked_at is not null or inv.expires_at<=now() then raise exception 'INVITE_EXPIRED_OR_USED'; end if;
  if exists(select 1 from public.relationship_members where relationship_id=inv.relationship_id and user_id=uid) then raise exception 'ALREADY_MEMBER'; end if;
  insert into public.relationship_members values(inv.relationship_id,uid,now());
  update public.relationship_invites set used_at=now() where id=inv.id;
  return jsonb_build_object('id',inv.relationship_id);
 end if;
 rid:=(payload->>'relationshipId')::uuid;
 perform 1 from public.relationships where id=rid and status='active' for update;
 if not found or not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;
 if action='invite' then
  if (select count(*) from public.relationship_members where relationship_id=rid)>=2 then raise exception 'SPACE_FULL'; end if;
  update public.relationship_invites set revoked_at=now() where relationship_id=rid and used_at is null and revoked_at is null;
  insert into public.relationship_invites(relationship_id,token_hash,created_by,expires_at) values(rid,payload->>'tokenHash',uid,now()+interval '24 hours') returning jsonb_build_object('expiresAt',expires_at) into result;
  return result;
 elsif action='revoke-invite' then
  update public.relationship_invites set revoked_at=now() where relationship_id=rid and used_at is null;
  return '{}'::jsonb;
 elsif action='leave' then
  update public.relationships set status='closed' where id=rid;
  update public.relationship_invites set revoked_at=now() where relationship_id=rid;
  update public.negotiations set status='CANCELLED',generation_id=null where relationship_id=rid and status<>'AGREED';
  update public.negotiation_contributions set revoked_at=now(),approved_brief=null where negotiation_id in(select id from public.negotiations where relationship_id=rid);
  delete from public.private_notes where relationship_id=rid and owner_id=uid;
  delete from public.agent_threads where relationship_id=rid and owner_id=uid;
  delete from public.relationship_members where relationship_id=rid and user_id=uid;
  return '{}'::jsonb;
 end if;
 raise exception 'INVALID_ACTION';
end $$;
revoke all on function private.relationship_action(text,jsonb) from public,anon;
grant execute on function private.relationship_action(text,jsonb) to authenticated;
create function public.relationship_action(action text,payload jsonb) returns jsonb language sql security invoker set search_path='' as $$select private.relationship_action(action,payload);$$;
revoke all on function public.relationship_action(text,jsonb) from public,anon;
grant execute on function public.relationship_action(text,jsonb) to authenticated;

-- AI budget is charged before a provider call, even on failure (avoids free retry abuse).
create function private.charge_ai() returns void language plpgsql security definer set search_path='' as $$
declare usage private.ai_usage; uid uuid:=auth.uid();
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 insert into private.ai_usage(user_id,calls,last_call) values(uid,0,now()-interval '1 minute') on conflict do nothing;
 select * into usage from private.ai_usage where user_id=uid and day=current_date for update;
 if usage.calls>=30 or usage.last_call>now()-interval '5 seconds' then raise exception 'RATE_LIMITED'; end if;
 update private.ai_usage set calls=calls+1,last_call=now() where user_id=uid and day=current_date;
end $$;
revoke all on function private.charge_ai() from public,anon;
grant execute on function private.charge_ai() to authenticated;
create function public.charge_ai() returns void language sql security invoker set search_path='' as $$select private.charge_ai();$$;
revoke all on function public.charge_ai() from public,anon;
grant execute on function public.charge_ai() to authenticated;
