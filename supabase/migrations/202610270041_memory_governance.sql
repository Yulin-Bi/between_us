-- P0b. Governance only: no model, embedding, historical auto-enrolment or UI.
begin;
alter table private.source_revisions add column origin_at timestamptz not null default clock_timestamp();
alter table private.source_revisions add column forget_epoch bigint not null default 0;
update private.source_revisions v set origin_at=n.created_at from public.private_notes n where v.source_table='private_notes' and v.source_id=n.id;

create table private.memory_consents (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users on delete cascade,
 relationship_id uuid references public.relationships on delete cascade,
 purpose text not null check(purpose in ('profile_memory','space_memory','cross_user_advice','negotiation_profile')),
 enabled boolean not null default false, version bigint not null default 1,
 membership_epoch bigint,
 source_tables text[] not null default '{}', since_at timestamptz not null default clock_timestamp(),
 updated_at timestamptz not null default clock_timestamp(),
 check(purpose='profile_memory' or relationship_id is not null),
 check(source_tables <@ array['private_notes','personal_items','relationship_wish_cards']::text[])
);
create unique index memory_consent_global on private.memory_consents(owner_id,purpose) where relationship_id is null;
create unique index memory_consent_space on private.memory_consents(owner_id,relationship_id,purpose) where relationship_id is not null;
create table private.memory_units (
 id uuid primary key default gen_random_uuid(), scope_type text not null check(scope_type in ('personal','shared')),
 owner_id uuid references auth.users on delete cascade, relationship_id uuid references public.relationships on delete cascade,
 memory_type text not null check(memory_type in ('preference','goal','episode','pattern','shared_fact')),
 content text check(length(btrim(content)) between 1 and 1200), version bigint not null default 1,
 confirmation_state text not null default 'candidate' check(confirmation_state in ('candidate','confirmed')),
 lifecycle_state text not null default 'active' check(lifecycle_state in ('active','inactive','archived','paused')),
 authorization_snapshot jsonb not null, created_at timestamptz not null default clock_timestamp(), updated_at timestamptz not null default clock_timestamp(),
 check((scope_type='personal' and owner_id is not null) or (scope_type='shared' and owner_id is null and relationship_id is not null))
);
create table private.memory_sources (
 memory_id uuid not null references private.memory_units on delete cascade,
 source_table text not null, source_id uuid not null, source_version bigint not null,
 primary key(memory_id,source_table,source_id),
 foreign key(source_table,source_id) references private.source_revisions(source_table,source_id)
);
create index on private.memory_sources(source_table,source_id);
create table private.memory_dependencies (
 memory_id uuid not null references private.memory_units on delete cascade,
 consent_id uuid not null references private.memory_consents on delete cascade,
 consent_version bigint not null, primary key(memory_id,consent_id)
);
create table private.memory_suppressions (
 owner_id uuid not null references auth.users on delete cascade, source_table text not null, source_id uuid not null,
 created_at timestamptz not null default clock_timestamp(), primary key(owner_id,source_table,source_id)
);
create table private.memory_outbox (
 id uuid primary key default gen_random_uuid(), event_type text not null check(event_type in ('upsert','purge')),
 source_table text, source_id uuid, source_version bigint, memory_id uuid,
 generation_key text not null, authorization_snapshot jsonb,
 status text not null default 'pending' check(status in ('pending','running','done','cancelled','failed')),
 attempts integer not null default 0, retry_at timestamptz not null default now(), lease_token uuid, lease_until timestamptz,
 result_id uuid, created_at timestamptz not null default clock_timestamp(),
 unique(event_type,generation_key)
);
create index on private.memory_outbox(status,retry_at,created_at);
create table private.memory_audit (
 id uuid primary key default gen_random_uuid(), actor_id uuid, operation text not null,
 memory_id uuid, purpose text, status text not null, created_at timestamptz not null default clock_timestamp()
);
-- No private text in artifact metadata or dependency edges.
create table private.context_artifacts (
 artifact_kind text not null check(artifact_kind in ('personal_review','agent_message','relationship_advice','cache')),
 artifact_id uuid not null, owner_id uuid not null references auth.users on delete cascade,
 relationship_id uuid, context_allowed boolean not null default true, primary key(artifact_kind,artifact_id)
);
create table private.context_dependencies (
 id uuid primary key default gen_random_uuid(), artifact_kind text not null, artifact_id uuid not null,
 dependency_kind text not null check(dependency_kind in ('source','memory','artifact')),
 dependency_table text not null, dependency_id uuid not null, dependency_version bigint,
 foreign key(artifact_kind,artifact_id) references private.context_artifacts on delete cascade
);
create index on private.context_dependencies(dependency_kind,dependency_table,dependency_id);
create table private.legacy_context_blocks (
 owner_id uuid not null references auth.users on delete cascade, scene text not null,
 primary key(owner_id,scene)
);

create function private.invalidate_context(p_kind text,p_table text,p_id uuid) returns void
language sql security definer set search_path='' as $$
 with recursive affected(kind,id) as (
  select artifact_kind,artifact_id from private.context_dependencies
   where dependency_kind=p_kind and dependency_table=p_table and dependency_id=p_id
  union
  select d.artifact_kind,d.artifact_id from private.context_dependencies d join affected a
   on d.dependency_kind='artifact' and d.dependency_table=a.kind and d.dependency_id=a.id
 ) update private.context_artifacts c set context_allowed=false from affected a where c.artifact_kind=a.kind and c.artifact_id=a.id;
$$;
create function private.invalidate_memory(p_id uuid) returns void
language plpgsql security definer set search_path='' as $$
begin
 update private.memory_units set lifecycle_state='inactive',version=version+1,updated_at=clock_timestamp() where id=p_id and lifecycle_state<>'inactive';
 perform private.invalidate_context('memory','memory_units',p_id);
 insert into private.memory_outbox(event_type,memory_id,generation_key) values('purge',p_id,p_id::text) on conflict do nothing;
end $$;

create function private.effective_memory_consent(p_owner uuid,p_purpose text,p_relationship uuid) returns uuid
language sql security definer set search_path='' stable as $$
 select id from private.memory_consents where owner_id=p_owner and purpose=p_purpose
 and (relationship_id=p_relationship or relationship_id is null)
 order by relationship_id nulls last limit 1;
$$;
create function private.memory_source_authorization(p_table text,p_source uuid) returns jsonb
language plpgsql security definer set search_path='' stable as $$
declare s private.source_revisions; c private.memory_consents; refs jsonb:='[]'; epochs jsonb:='{}';
 uid uuid; parties uuid[]; required_purpose text; scope text; me bigint:=0;
begin
 select * into s from private.source_revisions where source_table=p_table and source_id=p_source and not deleted;
 if not found then return null; end if;
 if s.relationship_id is not null then
  if not exists(select 1 from public.relationships where id=s.relationship_id and status='active') then return null; end if;
  select epoch into me from private.membership_epochs where relationship_id=s.relationship_id;
 end if;
 if p_table='relationship_wish_cards' then
  scope:='shared'; required_purpose:='space_memory';
  select array[sender_id,recipient_id] into parties from public.relationship_wish_cards
   where id=p_source and status in ('sent','accepted','revise');
  if parties is null or (select count(*) from public.relationship_members where relationship_id=s.relationship_id and user_id=any(parties))<>2 then return null; end if;
 else
  scope:='personal'; required_purpose:='profile_memory'; parties:=array[s.owner_id];
  if s.relationship_id is not null and not exists(select 1 from public.relationship_members where relationship_id=s.relationship_id and user_id=s.owner_id) then return null; end if;
 end if;
 foreach uid in array parties loop
  if exists(select 1 from public.deletion_requests where user_id=uid)
   or exists(select 1 from private.memory_suppressions where owner_id=uid and source_table=p_table and source_id=p_source) then return null; end if;
  select * into c from private.memory_consents where id=private.effective_memory_consent(uid,required_purpose,s.relationship_id);
  if not found or not c.enabled or not (p_table=any(c.source_tables)) or s.origin_at<c.since_at then return null; end if;
  if required_purpose='space_memory' and c.membership_epoch is distinct from me then return null; end if;
  refs:=refs||jsonb_build_array(jsonb_build_object('id',c.id,'version',c.version));
  epochs:=epochs||jsonb_build_object(uid::text,coalesce((select epoch from private.processing_epochs where user_id=uid),0));
 end loop;
 return jsonb_build_object('scope_type',scope,'owner_id',case when scope='personal' then s.owner_id else null end,
  'relationship_id',s.relationship_id,'membership_epoch',coalesce(me,0),'processing_epochs',epochs,'consents',refs,'forget_epoch',s.forget_epoch);
end $$;

create function private.enqueue_memory_source(p_table text,p_source uuid) returns void
language plpgsql security definer set search_path='' as $$
declare a jsonb; rev bigint;
begin
 a:=private.memory_source_authorization(p_table,p_source);
 if a is null then return; end if;
 select revision into rev from private.source_revisions where source_table=p_table and source_id=p_source;
 if exists(select 1 from private.memory_units m join private.memory_sources ms on ms.memory_id=m.id
  where m.lifecycle_state='active' and m.content is not null and m.authorization_snapshot=a
   and ms.source_table=p_table and ms.source_id=p_source and ms.source_version=rev) then return; end if;
 insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot)
 values('upsert',p_table,p_source,rev,p_table||':'||p_source||':'||rev||':'||md5(a::text),a) on conflict do nothing;
end $$;
create function private.memory_source_changed() returns trigger
language plpgsql security definer set search_path='' as $$
declare mid uuid;
begin
 if TG_OP='UPDATE' and new.revision=old.revision and new.deleted=old.deleted and new.forget_epoch=old.forget_epoch then return null; end if;
 for mid in select memory_id from private.memory_sources where source_table=new.source_table and source_id=new.source_id loop
  perform private.invalidate_memory(mid);
 end loop;
 perform private.invalidate_context('source',new.source_table,new.source_id);
 if TG_OP='UPDATE' then
  insert into private.legacy_context_blocks values(new.owner_id,'personal_chat') on conflict do nothing;
  insert into private.legacy_context_blocks values(new.owner_id,case when new.source_table='private_notes' then 'emotion_review' else 'memo_review' end) on conflict do nothing;
 end if;
 perform private.enqueue_memory_source(new.source_table,new.source_id);
 return null;
end $$;
create trigger memory_source_changed after insert or update on private.source_revisions
 for each row execute function private.memory_source_changed();

create function private.memory_consent_before() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if TG_OP='UPDATE' then
  if new.id<>old.id or new.owner_id<>old.owner_id or new.relationship_id is distinct from old.relationship_id or new.purpose<>old.purpose then raise exception 'IMMUTABLE_CONSENT_SCOPE'; end if;
  new.version:=old.version+1;
 else new.version:=1;
 end if;
 new.membership_epoch:=case when new.purpose='profile_memory' then null else
  (select epoch from private.membership_epochs where relationship_id=new.relationship_id) end;
 new.updated_at:=clock_timestamp(); return new;
end $$;
create function private.memory_consent_after() returns trigger language plpgsql security definer set search_path='' as $$
declare cid uuid; mid uuid; s record;
begin
 cid:=case when TG_OP='DELETE' then old.id else new.id end;
 for mid in select memory_id from private.memory_dependencies where consent_id=cid loop perform private.invalidate_memory(mid); end loop;
 -- A newly added local deny also supersedes a formerly effective global allow.
 if TG_OP<>'DELETE' then
  for mid in select m.id from private.memory_units m where
   (owner_id=new.owner_id or (scope_type='shared' and relationship_id=new.relationship_id)) and
   (new.relationship_id is null or relationship_id=new.relationship_id) and exists(select 1 from private.memory_sources ms
    where ms.memory_id=m.id and private.memory_source_authorization(ms.source_table,ms.source_id) is distinct from m.authorization_snapshot)
   loop perform private.invalidate_memory(mid); end loop;
  if new.enabled then
   for s in select source_table,source_id from private.source_revisions where
    (owner_id=new.owner_id or (source_table='relationship_wish_cards' and relationship_id=new.relationship_id))
    and (new.relationship_id is null or relationship_id=new.relationship_id) and not deleted loop
    perform private.enqueue_memory_source(s.source_table,s.source_id);
   end loop;
  end if;
 end if;
 return null;
end $$;
create trigger consent_gate before insert or update or delete on private.memory_consents for each statement execute function private.ai_write_gate();
create trigger consent_version before insert or update on private.memory_consents for each row execute function private.memory_consent_before();
create trigger consent_changed after insert or update or delete on private.memory_consents for each row execute function private.memory_consent_after();

create function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,
 p_sources text[] default '{}',p_since timestamptz default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); c private.memory_consents;
begin
 perform private.lock_ai_state();
 if uid is null or p_enabled is null or p_purpose is null or p_purpose not in ('profile_memory','space_memory','cross_user_advice','negotiation_profile')
  or p_sources is null or not (p_sources <@ array['private_notes','personal_items','relationship_wish_cards']::text[])
  or (p_purpose<>'profile_memory' and p_relationship is null) then raise exception 'FORBIDDEN'; end if;
 if p_relationship is not null and not private.is_member(p_relationship) then raise exception 'FORBIDDEN'; end if;
 if p_enabled and exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 if p_enabled and (cardinality(p_sources)=0 or p_since>clock_timestamp()) then raise exception 'INVALID_CONSENT_RANGE'; end if;
 select * into c from private.memory_consents where owner_id=uid and purpose=p_purpose and relationship_id is not distinct from p_relationship;
 if found then
  update private.memory_consents set enabled=p_enabled,source_tables=p_sources,
   since_at=case when p_enabled then coalesce(p_since,clock_timestamp()) else since_at end where id=c.id returning * into c;
 else
  insert into private.memory_consents(owner_id,relationship_id,purpose,enabled,source_tables,since_at)
  values(uid,p_relationship,p_purpose,p_enabled,p_sources,coalesce(p_since,clock_timestamp())) returning * into c;
 end if;
 insert into private.memory_audit(actor_id,operation,purpose,status) values(uid,'consent',p_purpose,'updated');
 return jsonb_build_object('id',c.id,'version',c.version,'enabled',c.enabled);
end $$;
create function public.list_memory_consents() returns jsonb language sql security definer set search_path='' stable as $$
 select coalesce(jsonb_agg(jsonb_build_object('id',id,'purpose',purpose,'relationship_id',relationship_id,'enabled',enabled,
 'version',version,'source_tables',source_tables,'since_at',since_at,'membership_epoch',membership_epoch,
 'effective_enabled',enabled and (purpose='profile_memory' or membership_epoch=(select epoch from private.membership_epochs where relationship_id=memory_consents.relationship_id))) order by id),'[]') from private.memory_consents where owner_id=auth.uid();
$$;

-- P0b adds two explicit source adapters. Other source categories stay unsupported until P3.
alter table public.personal_items add column revision bigint not null default 1;
alter table public.relationship_wish_cards add column revision bigint not null default 1;
create trigger item_gate before insert or update or delete on public.personal_items for each statement execute function private.ai_write_gate();
create trigger card_gate before insert or update or delete on public.relationship_wish_cards for each statement execute function private.ai_write_gate();
create function private.governed_source_before() returns trigger language plpgsql security definer set search_path='' as $$
declare prior bigint;
begin
 if TG_OP='INSERT' then
  if exists(select 1 from private.source_revisions where source_table=TG_TABLE_NAME and source_id=new.id and deleted) then raise exception 'SOURCE_ID_RETIRED'; end if;
  select revision into prior from private.source_revisions where source_table=TG_TABLE_NAME and source_id=new.id;
  new.revision:=coalesce(prior,0)+1;
 else
  if new.id<>old.id then raise exception 'IMMUTABLE_SOURCE_SCOPE'; end if;
  if TG_TABLE_NAME='personal_items' then
   if new.owner_id<>old.owner_id then raise exception 'IMMUTABLE_SOURCE_SCOPE'; end if;
  elsif new.relationship_id<>old.relationship_id or new.sender_id<>old.sender_id or new.recipient_id<>old.recipient_id then raise exception 'IMMUTABLE_SOURCE_SCOPE';
  end if;
  new.revision:=old.revision+1;
 end if;
 return new;
end $$;
create function private.governed_source_after() returns trigger language plpgsql security definer set search_path='' as $$
declare d jsonb; uid uuid; rid uuid; rev bigint;
begin
 d:=case when TG_OP='DELETE' then to_jsonb(old) else to_jsonb(new) end;
 uid:=coalesce(d->>'owner_id',d->>'sender_id')::uuid; rid:=(d->>'relationship_id')::uuid;
 rev:=(d->>'revision')::bigint+case when TG_OP='DELETE' then 1 else 0 end;
 insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,deleted,origin_at)
 values(TG_TABLE_NAME,(d->>'id')::uuid,uid,rid,rev,TG_OP='DELETE',(d->>'created_at')::timestamptz)
 on conflict(source_table,source_id) do update set revision=excluded.revision,deleted=excluded.deleted,changed_at=clock_timestamp();
 return null;
end $$;
create trigger item_revision before insert or update on public.personal_items for each row execute function private.governed_source_before();
create trigger card_revision before insert or update on public.relationship_wish_cards for each row execute function private.governed_source_before();
create trigger item_source_event after insert or update or delete on public.personal_items for each row execute function private.governed_source_after();
create trigger card_source_event after insert or update or delete on public.relationship_wish_cards for each row execute function private.governed_source_after();
insert into private.source_revisions(source_table,source_id,owner_id,revision,origin_at)
 select 'personal_items',id,owner_id,revision,created_at from public.personal_items;
insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,origin_at)
 select 'relationship_wish_cards',id,sender_id,relationship_id,revision,created_at from public.relationship_wish_cards;

create function public.claim_memory_event() returns jsonb language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;
begin
 perform private.lock_ai_state();
 update private.memory_outbox set status=case when attempts>=3 then 'failed' else 'pending' end,lease_token=null,lease_until=null
  where status='running' and lease_until<=now();
 loop
  select * into e from private.memory_outbox where event_type='upsert' and status='pending' and attempts<3 and retry_at<=now()
   order by created_at,id for update skip locked limit 1;
  if not found then return null; end if;
  if private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
   or not exists(select 1 from private.source_revisions where source_table=e.source_table and source_id=e.source_id and revision=e.source_version and not deleted) then
   update private.memory_outbox set status='cancelled' where id=e.id; continue;
  end if;
  update private.memory_outbox set status='running',attempts=attempts+1,lease_token=gen_random_uuid(),lease_until=now()+interval '5 minutes'
   where id=e.id returning * into e;
  return jsonb_build_object('id',e.id,'token',e.lease_token,'source_table',e.source_table,'source_id',e.source_id,
    'revision',e.source_version,'authorization_snapshot',e.authorization_snapshot);
 end loop;
end $$;

create function public.commit_memory_event(p_event uuid,p_token uuid,p_content text,p_type text,p_sources jsonb default null) returns uuid
language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox; mid uuid; x jsonb; a jsonb; c jsonb; sources jsonb;
begin
 perform private.lock_ai_state();
 select * into e from private.memory_outbox where id=p_event and lease_token=p_token and event_type='upsert' for update;
 if not found then raise exception 'FORBIDDEN'; end if;
 if e.status='done' then return e.result_id; end if;
 if e.status<>'running' or e.lease_until<=now() then raise exception 'FORBIDDEN'; end if;
 if p_content is null or length(btrim(p_content)) not between 1 and 1200 or p_type is null
  or p_type not in ('preference','goal','episode','pattern','shared_fact') then raise exception 'INVALID_MEMORY'; end if;
 a:=private.memory_source_authorization(e.source_table,e.source_id);
 if a is null or a<>e.authorization_snapshot then raise exception 'STALE_CONTEXT'; end if;
 sources:=coalesce(p_sources,jsonb_build_array(jsonb_build_object('table',e.source_table,'id',e.source_id,'revision',e.source_version)));
 if jsonb_typeof(sources)<>'array' or jsonb_array_length(sources) not between 1 and 20
  or not sources @> jsonb_build_array(jsonb_build_object('table',e.source_table,'id',e.source_id,'revision',e.source_version)) then raise exception 'INVALID_SOURCES'; end if;
 for x in select * from jsonb_array_elements(sources) loop
  if not exists(select 1 from private.source_revisions where source_table=x->>'table' and source_id=(x->>'id')::uuid and revision=(x->>'revision')::bigint and not deleted)
   or private.memory_source_authorization(x->>'table',(x->>'id')::uuid) is distinct from a then raise exception 'STALE_CONTEXT'; end if;
 end loop;
 insert into private.memory_units(scope_type,owner_id,relationship_id,memory_type,content,authorization_snapshot)
 values(a->>'scope_type',(a->>'owner_id')::uuid,(a->>'relationship_id')::uuid,p_type,p_content,a) returning id into mid;
 for x in select * from jsonb_array_elements(sources) loop
  insert into private.memory_sources values(mid,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint);
 end loop;
 for c in select * from jsonb_array_elements(a->'consents') loop
  insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);
 end loop;
 update private.memory_outbox set status='done',result_id=mid where id=e.id;
 insert into private.memory_audit(operation,memory_id,status) values('write',mid,'done');
 return mid;
end $$;
create function public.fail_memory_event(p_event uuid,p_token uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 update private.memory_outbox set status=case when attempts>=3 then 'failed' else 'pending' end,retry_at=now()+interval '5 minutes',lease_token=null,lease_until=null
 where id=p_event and lease_token=p_token and status='running' and lease_until>now();
end $$;
create function private.memory_unit_valid(p_id uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.memory_units m where m.id=p_id and m.lifecycle_state='active' and m.content is not null
 and exists(select 1 from private.memory_sources where memory_id=m.id)
 and not exists(select 1 from private.memory_sources s where s.memory_id=m.id and (
  not exists(select 1 from private.source_revisions v where v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted)
  or private.memory_source_authorization(s.source_table,s.source_id) is distinct from m.authorization_snapshot)));
$$;
create function public.recall_memory(p_owner uuid,p_relationship uuid,p_scene text,p_limit integer default 5) returns jsonb
language plpgsql security definer set search_path='' as $$
declare result jsonb; c private.memory_consents;
begin
 perform private.lock_ai_state();
 if p_scene is null or p_scene not in ('personal_chat','memo_review','emotion_review','negotiation','cross_user_advice')
  or exists(select 1 from public.deletion_requests where user_id=p_owner) then raise exception 'FORBIDDEN'; end if;
 if p_relationship is not null and not exists(select 1 from public.relationship_members m join public.relationships r on r.id=m.relationship_id
  where m.relationship_id=p_relationship and m.user_id=p_owner and r.status='active') then raise exception 'FORBIDDEN'; end if;
 if p_scene in ('memo_review','emotion_review') and not exists(select 1 from public.ai_permissions where owner_id=p_owner and scope=case when p_scene='memo_review' then 'memo' else 'emotion' end and enabled and auto_enabled) then raise exception 'FORBIDDEN'; end if;
 if p_scene in ('cross_user_advice','negotiation') then
  if p_relationship is null then raise exception 'FORBIDDEN'; end if;
  select * into c from private.memory_consents where id=private.effective_memory_consent(p_owner,case when p_scene='cross_user_advice' then 'cross_user_advice' else 'negotiation_profile' end,p_relationship);
  if not found or not c.enabled or c.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id=p_relationship) then return '[]'; end if;
  if p_scene='cross_user_advice' and not coalesce((select enabled from public.relationship_advice_settings where relationship_id=p_relationship and owner_id=p_owner),true) then return '[]'; end if;
 end if;
 select coalesce(jsonb_agg(jsonb_build_object('id',q.id,'content',q.content,'version',q.version)),'[]') into result
 from (select m.id,m.content,m.version from private.memory_units m where
  ((m.scope_type='personal' and m.owner_id=p_owner
    and (select enabled from private.memory_consents where id=private.effective_memory_consent(p_owner,'profile_memory',p_relationship)) is true and
    (m.relationship_id is not distinct from p_relationship or (m.relationship_id is null and m.confirmation_state='confirmed')))
   or (m.scope_type='shared' and m.relationship_id=p_relationship and p_scene not in ('memo_review','emotion_review')))
  and (p_scene not in ('negotiation','cross_user_advice') or m.confirmation_state='confirmed')
  and (p_scene not in ('negotiation','cross_user_advice') or not exists(select 1 from private.memory_sources ms join private.source_revisions v
    on v.source_table=ms.source_table and v.source_id=ms.source_id where ms.memory_id=m.id and
    (not ms.source_table=any(c.source_tables) or v.origin_at<c.since_at)))
  and private.memory_unit_valid(m.id) order by m.updated_at desc,m.id limit least(greatest(coalesce(p_limit,5),0),20)) q;
 return result;
end $$;
create function public.list_own_memories() returns jsonb language sql security definer set search_path='' stable as $$
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'content',m.content,'relationship_id',m.relationship_id,'type',m.memory_type,
 'confirmation_state',m.confirmation_state,'version',m.version) order by m.id),'[]') from private.memory_units m
 where m.owner_id=auth.uid() and private.memory_unit_valid(m.id);
$$;
create function public.manage_memory(p_id uuid,p_action text) returns void language plpgsql security definer set search_path='' as $$
declare m private.memory_units; s record; uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();
 select * into m from private.memory_units where id=p_id for update;
 if uid is null or not found or m.owner_id is distinct from uid then raise exception 'FORBIDDEN'; end if;
 if p_action='confirm' then
  if private.memory_unit_valid(p_id) is not true then raise exception 'FORBIDDEN'; end if;
  update private.memory_units set confirmation_state='confirmed',version=version+1,updated_at=clock_timestamp() where id=p_id;
 elsif p_action='archive' then
  update private.memory_units set lifecycle_state='archived',version=version+1 where id=p_id;
  perform private.invalidate_context('memory','memory_units',p_id);
 elsif p_action='forget' then
  for s in select * from private.memory_sources where memory_id=p_id loop
   insert into private.memory_suppressions(owner_id,source_table,source_id) values(uid,s.source_table,s.source_id) on conflict do nothing;
   update private.source_revisions set forget_epoch=forget_epoch+1 where source_table=s.source_table and source_id=s.source_id;
  end loop;
  perform private.invalidate_memory(p_id);
 else raise exception 'INVALID_ACTION'; end if;
 insert into private.memory_audit(actor_id,operation,memory_id,status) values(uid,p_action,p_id,'done');
end $$;
create function public.restore_memory_source(p_table text,p_source uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 if auth.uid() is null or not exists(select 1 from private.source_revisions where source_table=p_table and source_id=p_source and owner_id=auth.uid()) then raise exception 'FORBIDDEN'; end if;
 delete from private.memory_suppressions where owner_id=auth.uid() and source_table=p_table and source_id=p_source;
 update private.source_revisions set forget_epoch=forget_epoch+1 where source_table=p_table and source_id=p_source;
end $$;
create function public.purge_memory_batch(p_limit integer default 100) returns integer language plpgsql security definer set search_path='' as $$
declare e record; n integer:=0;
begin
 perform private.lock_ai_state();
 for e in select * from private.memory_outbox where event_type='purge' and status='pending' order by created_at,id for update skip locked limit least(greatest(p_limit,0),500) loop
  delete from private.memory_units where id=e.memory_id;
  update private.memory_outbox set status='done' where id=e.id;
  n:=n+1;
 end loop;
 return n;
end $$;

-- Invalidate immediately on membership and deletion state changes; grants remain reversible.
create function private.memory_processing_changed() returns trigger language plpgsql security definer set search_path='' as $$
declare m record; a jsonb; x record; valid boolean; uid uuid;
begin
 uid:=(to_jsonb(new)->>'user_id')::uuid;
 for m in select * from private.memory_units where
  (TG_TABLE_NAME='membership_epochs' and relationship_id=(to_jsonb(new)->>'relationship_id')::uuid)
  or (TG_TABLE_NAME='processing_epochs' and (owner_id=uid or authorization_snapshot->'processing_epochs' ? uid::text)) loop
  if TG_TABLE_NAME='membership_epochs' then perform private.invalidate_memory(m.id);
  elsif exists(select 1 from public.deletion_requests where user_id=uid) then
   -- Grace period is reversible: stop reads and invalidate generation snapshots, retain body.
   update private.memory_units set lifecycle_state='paused',version=version+1 where id=m.id and lifecycle_state='active';
   perform private.invalidate_context('memory','memory_units',m.id);
  elsif m.lifecycle_state='paused' then
   if exists(select 1 from jsonb_object_keys(m.authorization_snapshot->'processing_epochs') party
    join public.deletion_requests d on d.user_id=party::uuid) then continue; end if;
   valid:=true; a:=null;
   for x in select * from private.memory_sources where memory_id=m.id loop
    if not exists(select 1 from private.source_revisions where source_table=x.source_table and source_id=x.source_id and revision=x.source_version and not deleted) then valid:=false; exit; end if;
    if a is null then a:=private.memory_source_authorization(x.source_table,x.source_id);
    elsif a is distinct from private.memory_source_authorization(x.source_table,x.source_id) then valid:=false; end if;
   end loop;
   if valid and a is not null then
    update private.memory_units set lifecycle_state='active',authorization_snapshot=a,version=version+1 where id=m.id;
   else perform private.invalidate_memory(m.id); end if;
  end if;
 end loop;
 if TG_TABLE_NAME='processing_epochs' and not exists(select 1 from public.deletion_requests where user_id=uid) then
  for x in select source_table,source_id from private.source_revisions v where not deleted and (owner_id=uid or
    (source_table='relationship_wish_cards' and exists(select 1 from public.relationship_wish_cards c where c.id=v.source_id and uid in(c.sender_id,c.recipient_id)))) loop
   perform private.enqueue_memory_source(x.source_table,x.source_id);
  end loop;
 end if;
 return null;
end $$;
create trigger memory_membership_changed after insert or update on private.membership_epochs for each row execute function private.memory_processing_changed();
create trigger memory_processing_changed after insert or update on private.processing_epochs for each row execute function private.memory_processing_changed();

-- An explicit erasure removes bodies and private descendants, not the peer's shared originals.
alter function private.erase_private_data() rename to erase_private_data_p0a;
create function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 insert into private.processing_epochs(user_id,epoch) values(auth.uid(),1)
 on conflict(user_id) do update set epoch=private.processing_epochs.epoch+1;
 perform private.erase_private_data_p0a();
 update private.memory_consents set enabled=false where owner_id=auth.uid();
 delete from private.memory_units where owner_id=auth.uid();
 delete from private.context_artifacts where owner_id=auth.uid();
 delete from public.relationship_advice where source_user_id=auth.uid() or target_user_id=auth.uid();
end $$;
alter function public.execute_account_deletion(uuid) rename to execute_account_deletion_p0a;
alter function public.execute_account_deletion_p0a(uuid) set schema private;
create function public.execute_account_deletion(p_user uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 perform private.execute_account_deletion_p0a(p_user);
 delete from private.memory_units where owner_id=p_user or authorization_snapshot->'processing_epochs' ? p_user::text;
 delete from private.memory_consents where owner_id=p_user;
 delete from private.memory_suppressions where owner_id=p_user;
 delete from private.context_artifacts where owner_id=p_user;
 update private.memory_outbox set status='cancelled',lease_token=null,lease_until=null
  where authorization_snapshot->'processing_epochs' ? p_user::text and status in ('pending','running');
end $$;

-- Deny all direct table access, even to service_role: use checked RPCs.
do $$ declare t record; f record; begin
 for t in select tablename from pg_tables where schemaname='private' and tablename in ('memory_consents','memory_units','memory_sources',
 'memory_dependencies','memory_suppressions','memory_outbox','memory_audit','context_artifacts','context_dependencies','legacy_context_blocks') loop
  execute format('alter table private.%I enable row level security',t.tablename);
  execute format('revoke all on private.%I from public,anon,authenticated,service_role',t.tablename);
 end loop;
 for f in select p.oid::regprocedure sig from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='private'
 and (p.proname like '%memory%' or p.proname in ('invalidate_context','governed_source_before','governed_source_after','execute_account_deletion_p0a','erase_private_data_p0a')) loop
  execute format('revoke all on function %s from public,anon,authenticated,service_role',f.sig);
 end loop;
end $$;
revoke all on function private.erase_private_data() from public,anon,service_role;
grant execute on function private.erase_private_data() to authenticated;
revoke all on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz),public.list_memory_consents(),public.list_own_memories(),
 public.manage_memory(uuid,text),public.restore_memory_source(text,uuid) from public,anon,service_role;
grant execute on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz),public.list_memory_consents(),public.list_own_memories(),
 public.manage_memory(uuid,text),public.restore_memory_source(text,uuid) to authenticated;
revoke all on function public.claim_memory_event(),public.commit_memory_event(uuid,uuid,text,text,jsonb),public.fail_memory_event(uuid,uuid),
 public.recall_memory(uuid,uuid,text,integer),public.purge_memory_batch(integer),public.execute_account_deletion(uuid) from public,anon,authenticated;
grant execute on function public.claim_memory_event(),public.commit_memory_event(uuid,uuid,text,text,jsonb),public.fail_memory_event(uuid,uuid),
 public.recall_memory(uuid,uuid,text,integer),public.purge_memory_batch(integer),public.execute_account_deletion(uuid) to service_role;
commit;
