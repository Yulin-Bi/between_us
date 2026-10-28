-- P1: owner-confirmed preferences. No model calls or automatic source extraction.
begin;
alter table private.source_revisions drop constraint source_revisions_source_table_check;
alter table private.source_revisions add check(source_table in ('private_notes','personal_items','relationship_wish_cards','profile_entries'));
alter table private.memory_consents drop constraint memory_consents_source_tables_check;
alter table private.memory_consents add check(source_tables <@ array['private_notes','personal_items','relationship_wish_cards','profile_entries']::text[]);

create table private.preference_state (
 owner_id uuid primary key references auth.users on delete cascade,
 version bigint not null default 0,
 onboarding_status text not null default 'pending' check(onboarding_status in ('pending','completed','skipped','existing'))
);
create table private.profile_entries (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users on delete cascade,
 field text not null check(field in ('care','conflict','tone','avoid','focus')),
 value text not null check(length(btrim(value)) between 1 and 200),
 revision bigint not null default 1, created_at timestamptz not null default clock_timestamp(),
 updated_at timestamptz not null default clock_timestamp(), unique(owner_id,field)
);
-- Existing accounts get the settings entry; only newly registered accounts get the modal.
insert into private.preference_state(owner_id,onboarding_status) select id,'existing' from auth.users;
create function private.initialize_preferences() returns trigger language plpgsql security definer set search_path='' as $$
begin insert into private.preference_state(owner_id) values(new.id); return new; end $$;
create trigger initialize_preferences after insert on auth.users for each row execute function private.initialize_preferences();
create trigger profile_gate before insert or update or delete on private.profile_entries for each statement execute function private.ai_write_gate();
create function private.profile_revision_before() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if TG_OP='UPDATE' then
  if new.id<>old.id or new.owner_id<>old.owner_id or new.field<>old.field then raise exception 'IMMUTABLE_SOURCE_SCOPE'; end if;
  new.revision:=old.revision+1;
 else
  if exists(select 1 from private.source_revisions where source_table='profile_entries' and source_id=new.id and deleted) then raise exception 'SOURCE_ID_RETIRED'; end if;
  new.revision:=1;
 end if;
 return new;
end $$;
create trigger profile_revision before insert or update on private.profile_entries for each row execute function private.profile_revision_before();
create trigger profile_source after insert or update or delete on private.profile_entries for each row execute function private.governed_source_after();

alter function private.memory_source_authorization(text,uuid) rename to memory_source_authorization_p0;
create function private.memory_source_authorization(p_table text,p_source uuid) returns jsonb
language plpgsql security definer set search_path='' stable as $$
declare s private.source_revisions; c private.memory_consents;
begin
 if p_table<>'profile_entries' then return private.memory_source_authorization_p0(p_table,p_source); end if;
 select * into s from private.source_revisions where source_table=p_table and source_id=p_source and not deleted;
 if not found or not exists(select 1 from private.profile_entries where id=p_source and owner_id=s.owner_id)
  or exists(select 1 from public.deletion_requests where user_id=s.owner_id)
  or exists(select 1 from private.memory_suppressions where owner_id=s.owner_id and source_table=p_table and source_id=p_source) then return null; end if;
 select * into c from private.memory_consents where owner_id=s.owner_id and purpose='profile_memory' and relationship_id is null;
 if not found or not c.enabled or not ('profile_entries'=any(c.source_tables)) then return null; end if;
 -- Explicitly submitted answers can be mapped when the owner enables analysis; no historical raw records are scanned.
 return jsonb_build_object('scope_type','personal','owner_id',s.owner_id,'relationship_id',null,'membership_epoch',0,
  'processing_epochs',jsonb_build_object(s.owner_id::text,coalesce((select epoch from private.processing_epochs where user_id=s.owner_id),0)),
  'consents',jsonb_build_array(jsonb_build_object('id',c.id,'version',c.version)),'forget_epoch',s.forget_epoch);
end $$;

create function private.sync_preference(p_id uuid) returns void language plpgsql security definer set search_path='' as $$
declare e private.profile_entries; a jsonb; mid uuid; c jsonb;
begin
 select * into e from private.profile_entries where id=p_id;
 if not found then return; end if;
 a:=private.memory_source_authorization('profile_entries',p_id);
 if a is null then return; end if;
 if exists(select 1 from private.memory_units m join private.memory_sources s on s.memory_id=m.id
  where s.source_table='profile_entries' and s.source_id=p_id and s.source_version=e.revision
  and ((m.lifecycle_state='active' and m.authorization_snapshot=a) or m.lifecycle_state='archived')) then return; end if;
 for mid in select memory_id from private.memory_sources where source_table='profile_entries' and source_id=p_id loop
  perform private.invalidate_memory(mid);
  delete from private.memory_units where id=mid;
 end loop;
 insert into private.memory_units(scope_type,owner_id,memory_type,content,confirmation_state,authorization_snapshot)
 values('personal',e.owner_id,case when e.field='focus' then 'goal' else 'preference' end,
  (case e.field when 'care' then '希望被关心的方式：' when 'conflict' then '分歧时的沟通偏好：'
   when 'tone' then '喜欢的建议语气：' when 'avoid' then '不喜欢的提醒方式：' else '近期关注的目标：' end)||e.value,'confirmed',a) returning id into mid;
 insert into private.memory_sources values(mid,'profile_entries',p_id,e.revision);
 for c in select * from jsonb_array_elements(a->'consents') loop
  insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);
 end loop;
 insert into private.memory_audit(actor_id,operation,memory_id,status) values(e.owner_id,'preference_map',mid,'done');
end $$;
alter function private.enqueue_memory_source(text,uuid) rename to enqueue_memory_source_p0;
create function private.enqueue_memory_source(p_table text,p_source uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 if p_table='profile_entries' then perform private.sync_preference(p_source);
 else perform private.enqueue_memory_source_p0(p_table,p_source); end if;
end $$;

create function public.get_personal_memory() returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); st private.preference_state; answers jsonb; memories jsonb;
begin
 if uid is null then raise exception 'FORBIDDEN'; end if;
 select * into st from private.preference_state where owner_id=uid;
 select coalesce(jsonb_agg(jsonb_build_object('id',e.id,'field',e.field,'value',e.value,'version',e.revision,
  'suppressed',exists(select 1 from private.memory_suppressions where owner_id=uid and source_table='profile_entries' and source_id=e.id)) order by e.field),'[]') into answers
 from private.profile_entries e where owner_id=uid;
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'content',m.content,'type',m.memory_type,'version',m.version,
  'relationship_id',m.relationship_id,'confirmation_state',m.confirmation_state,'lifecycle_state',m.lifecycle_state,'updated_at',m.updated_at,
  'source_kind',case when exists(select 1 from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries') then 'user_confirmed' else 'inferred' end,
  'source_refs',(select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'version',s.source_version)),'[]') from private.memory_sources s where s.memory_id=m.id)) order by m.updated_at desc),'[]') into memories
 from private.memory_units m where m.owner_id=uid and private.memory_unit_valid(m.id);
 return jsonb_build_object('version',coalesce(st.version,0),'onboarding_status',coalesce(st.onboarding_status,'existing'),
  'analysis_enabled',coalesce((select enabled and 'profile_entries'=any(source_tables) from private.memory_consents where owner_id=uid and purpose='profile_memory' and relationship_id is null),false),
  'paused',exists(select 1 from public.deletion_requests where user_id=uid),'entries',answers,'memories',memories);
end $$;

create function public.save_personal_preferences(p_answers jsonb,p_enabled boolean,p_version bigint) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); st private.preference_state; c private.memory_consents; x record;
begin
 perform private.lock_ai_state();
 if uid is null or p_enabled is null or p_version is null or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 if p_answers is null or jsonb_typeof(p_answers)<>'object' then raise exception 'INVALID_PREFERENCES'; end if;
 for x in select * from jsonb_each(p_answers) loop
  if x.key not in ('care','conflict','tone','avoid','focus') or jsonb_typeof(x.value)<>'string' or length(btrim(x.value#>>'{}'))>200 then raise exception 'INVALID_PREFERENCES'; end if;
 end loop;
 insert into private.preference_state(owner_id,onboarding_status) values(uid,'existing') on conflict do nothing;
 select * into st from private.preference_state where owner_id=uid for update;
 if st.version<>p_version then raise exception 'PREFERENCES_CONFLICT'; end if;
 -- Disable first, preventing transient mappings during an opt-out. Preserve other separately authorized source categories.
 select * into c from private.memory_consents where owner_id=uid and purpose='profile_memory' and relationship_id is null;
 if not found then
  insert into private.memory_consents(owner_id,purpose,enabled,source_tables) values(uid,'profile_memory',p_enabled,array['profile_entries']);
 elsif c.enabled is distinct from p_enabled or not ('profile_entries'=any(c.source_tables)) then
  update private.memory_consents set enabled=p_enabled,source_tables=array(select distinct unnest(c.source_tables||array['profile_entries'])) where id=c.id;
 end if;
 delete from private.profile_entries where owner_id=uid and coalesce(btrim(p_answers->>field),'')='';
 for x in select key,btrim(value#>>'{}') val from jsonb_each(p_answers) where btrim(value#>>'{}')<>'' loop
  insert into private.profile_entries(owner_id,field,value) values(uid,x.key,x.val)
  on conflict(owner_id,field) do update set value=excluded.value,updated_at=clock_timestamp() where profile_entries.value<>excluded.value;
 end loop;
 update private.preference_state set version=version+1,onboarding_status='completed' where owner_id=uid;
 return public.get_personal_memory();
end $$;
create function public.skip_preference_onboarding() returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 if auth.uid() is null then raise exception 'FORBIDDEN'; end if;
 update private.preference_state set onboarding_status='skipped',version=version+1 where owner_id=auth.uid() and onboarding_status='pending';
end $$;

-- The single global preference consent covers confirmed questionnaire entries in later scenes.
-- Other personal sources still require the existing additional per-space purpose grants.
alter function public.recall_memory(uuid,uuid,text,integer) rename to recall_memory_p0;
alter function public.recall_memory_p0(uuid,uuid,text,integer) set schema private;
create function public.recall_memory(p_owner uuid,p_relationship uuid,p_scene text,p_limit integer default 5) returns jsonb
language plpgsql security definer set search_path='' as $$
declare original jsonb; extras jsonb;
begin
 perform private.lock_ai_state();
 original:=private.recall_memory_p0(p_owner,p_relationship,p_scene,p_limit);
 if p_scene in ('negotiation','cross_user_advice') then
  if exists(select 1 from public.relationship_members m join public.deletion_requests d on d.user_id=m.user_id where m.relationship_id=p_relationship)
   or (p_scene='cross_user_advice' and not coalesce((select enabled from public.relationship_advice_settings where owner_id=p_owner and relationship_id=p_relationship),true)) then return '[]'; end if;
 end if;
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'content',m.content,'version',m.version)),'[]') into extras
  from private.memory_units m where m.owner_id=p_owner and m.scope_type='personal' and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id)
   and exists(select 1 from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
   and not exists(select 1 from private.memory_sources s where s.memory_id=m.id and s.source_table<>'profile_entries');
 original:=original||extras;
 return (select coalesce(jsonb_agg(q.value||jsonb_build_object('source_refs',
  (select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'version',s.source_version)),'[]') from private.memory_sources s where s.memory_id=(q.value->>'id')::uuid),
  'confidence',null,'validity','current')),'[]') from (select distinct on(value->>'id') value from jsonb_array_elements(original)
  order by value->>'id' limit least(greatest(coalesce(p_limit,5),0),20)) q);
end $$;

alter function private.erase_private_data() rename to erase_private_data_p0b;
create function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state(); perform private.erase_private_data_p0b();
 delete from private.profile_entries where owner_id=auth.uid();
 update private.preference_state set onboarding_status='skipped',version=version+1 where owner_id=auth.uid();
end $$;
alter function public.execute_account_deletion(uuid) rename to execute_account_deletion_p0b;
alter function public.execute_account_deletion_p0b(uuid) set schema private;
create function public.execute_account_deletion(p_user uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state(); perform private.execute_account_deletion_p0b(p_user);
 delete from private.profile_entries where owner_id=p_user;
 delete from private.preference_state where owner_id=p_user;
 delete from private.memory_suppressions where owner_id=p_user;
end $$;

alter table private.preference_state enable row level security;
alter table private.profile_entries enable row level security;
revoke all on private.preference_state,private.profile_entries from public,anon,authenticated,service_role;
revoke all on function private.initialize_preferences(),private.profile_revision_before(),private.memory_source_authorization_p0(text,uuid),private.memory_source_authorization(text,uuid),
 private.sync_preference(uuid),private.enqueue_memory_source_p0(text,uuid),private.enqueue_memory_source(text,uuid),
 private.recall_memory_p0(uuid,uuid,text,integer),private.erase_private_data_p0b(),private.execute_account_deletion_p0b(uuid)
 from public,anon,authenticated,service_role;
revoke all on function public.get_personal_memory(),public.save_personal_preferences(jsonb,boolean,bigint),public.skip_preference_onboarding(),private.erase_private_data() from public,anon,service_role;
grant execute on function public.get_personal_memory(),public.save_personal_preferences(jsonb,boolean,bigint),public.skip_preference_onboarding(),private.erase_private_data() to authenticated;
revoke all on function public.recall_memory(uuid,uuid,text,integer),public.execute_account_deletion(uuid) from public,anon,authenticated;
grant execute on function public.recall_memory(uuid,uuid,text,integer),public.execute_account_deletion(uuid) to service_role;
commit;
