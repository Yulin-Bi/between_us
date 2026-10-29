-- P3: explicit raw-source enrolment, joint-source adapters and candidate metadata.
begin;
alter table private.memory_consents drop constraint memory_consents_purpose_check;
alter table private.memory_consents add check(purpose in ('profile_memory','source_memory','space_memory','cross_user_advice','negotiation_profile'));
alter table private.memory_consents drop constraint memory_consents_check;
alter table private.memory_consents add check(purpose in ('profile_memory','source_memory') or relationship_id is not null);
alter table private.memory_consents drop constraint memory_consents_source_tables_check;
alter table private.memory_consents add check(source_tables <@ array['private_notes','personal_items','relationship_wish_cards','profile_entries','lightweight_agreements','proposals']::text[]);
alter table private.source_revisions drop constraint source_revisions_source_table_check;
alter table private.source_revisions add check(source_table in ('private_notes','personal_items','relationship_wish_cards','profile_entries','lightweight_agreements','proposals'));
alter table private.memory_units add column factual_basis jsonb not null default '[]';
alter table private.memory_units add column context_tag text check(length(context_tag)<=80);
alter table private.memory_units add column confidence numeric check(confidence between 0 and 1);
alter table private.memory_units add column valid_until timestamptz;
alter table private.memory_units add column operation text;
alter table private.memory_units add column related_memory uuid;
create table private.memory_confirmations(memory_id uuid references private.memory_units on delete cascade,
 user_id uuid references auth.users on delete cascade,version bigint not null,primary key(memory_id,user_id));
alter table private.memory_confirmations enable row level security;
revoke all on private.memory_confirmations from public,anon,authenticated,service_role;
-- Origin means the record's creation time, not when its ledger row was written.
-- Preserve the P0 advice event protocol while fixing new/imported note metadata.
create or replace function private.note_revision_after() returns trigger language plpgsql security definer set search_path='' as $$
declare n public.private_notes;rev bigint;
begin
 if TG_OP='DELETE' then n:=old;rev:=old.revision+1;else n:=new;rev:=new.revision;end if;
 insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,deleted,origin_at)
 values('private_notes',n.id,n.owner_id,n.relationship_id,rev,TG_OP='DELETE',n.created_at)
 on conflict(source_table,source_id) do update set revision=excluded.revision,deleted=excluded.deleted,changed_at=clock_timestamp();
 if TG_OP<>'INSERT' or n.created_at=transaction_timestamp() or n.created_at>clock_timestamp()-interval '24 hours' then
  insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type)
  values(n.relationship_id,n.owner_id,n.id,rev,case when TG_OP='DELETE' then 'delete' else 'upsert' end) on conflict do nothing;
 end if;return null;
end $$;
update private.source_revisions v set origin_at=n.created_at from public.private_notes n where v.source_table='private_notes' and v.source_id=n.id and v.origin_at is distinct from n.created_at;

alter function private.memory_source_authorization(text,uuid) rename to memory_source_authorization_p2;
create function private.memory_source_authorization(p_table text,p_source uuid) returns jsonb
language plpgsql security definer set search_path='' stable as $$
declare s private.source_revisions;c private.memory_consents; parties uuid[];uid uuid; required_purpose text;scope text;refs jsonb:='[]';epochs jsonb:='{}';me bigint:=0; parent jsonb:='{}';
begin
 if p_table='profile_entries' then return private.memory_source_authorization_p2(p_table,p_source); end if;
 select * into s from private.source_revisions where source_table=p_table and source_id=p_source and not deleted;
 if not found then return null; end if;
 if p_table in ('personal_items','private_notes') and not exists(select 1 from private.memory_consents where owner_id=s.owner_id and purpose='source_memory') then
  -- Retain P0 governance RPC compatibility. The actual P3 worker additionally
  -- requires source_memory, so old grants never silently enrol model extraction.
  return private.memory_source_authorization_p2(p_table,p_source);
 end if;
 if s.relationship_id is not null then
  if not exists(select 1 from public.relationships where id=s.relationship_id and status='active') then return null; end if;
  select epoch into me from private.membership_epochs where relationship_id=s.relationship_id;
 end if;
 if p_table in ('relationship_wish_cards','lightweight_agreements','proposals') then
  scope:='shared';required_purpose:='space_memory';
  if (select count(*) from public.relationship_members where relationship_id=s.relationship_id)<>2 then return null; end if;
  select array_agg(user_id order by user_id) into parties from public.relationship_members where relationship_id=s.relationship_id;
  if p_table='relationship_wish_cards' and not exists(select 1 from public.relationship_wish_cards where id=p_source and status in ('sent','accepted','revise') and sender_id=any(parties) and recipient_id=any(parties)) then return null; end if;
  if p_table='relationship_wish_cards' then
   if exists(select 1 from private.memory_suppressions x join public.lightweight_agreements ag on ag.id=x.source_id where x.source_table='lightweight_agreements' and ag.card_id=p_source and x.owner_id=any(parties)) then return null;end if;
   parent:=parent||jsonb_build_object('alias_epoch',coalesce((select sum(v.forget_epoch) from private.source_revisions v join public.lightweight_agreements ag on ag.id=v.source_id where v.source_table='lightweight_agreements' and ag.card_id=p_source),0));
  end if;
  if p_table='lightweight_agreements' then
   select jsonb_build_object('parent_id',card.id,'parent_revision',card.revision,'parent_forget_epoch',v.forget_epoch) into parent from public.lightweight_agreements a join public.relationship_wish_cards card on card.id=a.card_id
    join private.source_revisions v on v.source_table='relationship_wish_cards' and v.source_id=card.id
    where a.id=p_source and card.status='accepted' and card.sender_id=any(parties) and card.recipient_id=any(parties);
   if parent is null then return null; end if;
   if exists(select 1 from private.memory_suppressions where source_table='relationship_wish_cards' and source_id=(parent->>'parent_id')::uuid and owner_id=any(parties)) then return null;end if;
  end if;
  if p_table='proposals' then
   select jsonb_build_object('parent_id',n.id,'parent_version',n.current_version) into parent from public.proposals p join public.negotiations n on n.id=p.negotiation_id
    where p.id=p_source and p.status='agreed' and n.status='AGREED' and p.version=n.current_version;
   if parent is null then return null; end if;
  end if;
 else scope:='personal';required_purpose:='source_memory';parties:=array[s.owner_id];
  if s.relationship_id is not null and not exists(select 1 from public.relationship_members where relationship_id=s.relationship_id and user_id=s.owner_id) then return null; end if;
 end if;
 foreach uid in array parties loop
  if exists(select 1 from public.deletion_requests where user_id=uid) or exists(select 1 from private.memory_suppressions where owner_id=uid and source_table=p_table and source_id=p_source) then return null; end if;
  select * into c from private.memory_consents where id=private.effective_memory_consent(uid,required_purpose,case when required_purpose='source_memory' then null else s.relationship_id end);
  if not found or not c.enabled or not p_table=any(c.source_tables) or s.origin_at<c.since_at or (required_purpose='space_memory' and c.membership_epoch is distinct from me) then return null; end if;
  refs:=refs||jsonb_build_array(jsonb_build_object('id',c.id,'version',c.version));
  epochs:=epochs||jsonb_build_object(uid::text,coalesce((select epoch from private.processing_epochs where user_id=uid),0));
 end loop;
 return jsonb_build_object('scope_type',scope,'owner_id',case when scope='personal' then s.owner_id end,'relationship_id',s.relationship_id,
  'membership_epoch',me,'processing_epochs',epochs,'consents',refs,'forget_epoch',s.forget_epoch)||parent;
end $$;

create or replace function private.memory_consent_before() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if TG_OP='UPDATE' then
  if new.id<>old.id or new.owner_id<>old.owner_id or new.relationship_id is distinct from old.relationship_id or new.purpose<>old.purpose then raise exception 'IMMUTABLE_CONSENT_SCOPE'; end if;
  new.version:=old.version+1;
 else new.version:=1;end if;
 new.membership_epoch:=case when new.purpose in ('profile_memory','source_memory') then null else (select epoch from private.membership_epochs where relationship_id=new.relationship_id) end;
 new.updated_at:=clock_timestamp();return new;
end $$;
create or replace function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,p_sources text[] default '{}',p_since timestamptz default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();c private.memory_consents;
begin
 perform private.lock_ai_state();
 if uid is null or p_enabled is null or p_purpose is null or p_purpose not in ('profile_memory','source_memory','space_memory','cross_user_advice','negotiation_profile')
  or p_sources is null or not p_sources<@array['private_notes','personal_items','relationship_wish_cards','profile_entries','lightweight_agreements','proposals']::text[]
  or (p_purpose not in ('profile_memory','source_memory') and p_relationship is null)
  or (p_purpose='source_memory' and (p_relationship is not null or not p_sources<@array['personal_items','private_notes']::text[]))
  or (p_purpose='space_memory' and not p_sources<@array['relationship_wish_cards','lightweight_agreements','proposals']::text[]) then raise exception 'FORBIDDEN';end if;
 if p_relationship is not null and not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 if p_enabled and exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 if p_enabled and (cardinality(p_sources)=0 or p_since>clock_timestamp()) then raise exception 'INVALID_CONSENT_RANGE';end if;
 select * into c from private.memory_consents where owner_id=uid and purpose=p_purpose and relationship_id is not distinct from p_relationship;
 if found then update private.memory_consents set enabled=p_enabled,source_tables=p_sources,since_at=case when p_enabled then coalesce(p_since,clock_timestamp()) else since_at end where id=c.id returning * into c;
 else insert into private.memory_consents(owner_id,relationship_id,purpose,enabled,source_tables,since_at) values(uid,p_relationship,p_purpose,p_enabled,p_sources,coalesce(p_since,clock_timestamp())) returning * into c;end if;
 -- Generic P0 consent hooks handle old sources; enrol new joint adapters here.
 if p_enabled and p_purpose='space_memory' then perform private.enqueue_memory_source(v.source_table,v.source_id) from private.source_revisions v where relationship_id=p_relationship and source_table in ('lightweight_agreements','proposals') and not deleted;end if;
 insert into private.memory_audit(actor_id,operation,purpose,status) values(uid,'consent',p_purpose,'updated');
 return jsonb_build_object('id',c.id,'version',c.version,'enabled',c.enabled);
end $$;
create or replace function public.list_memory_consents() returns jsonb language sql security definer set search_path='' stable as $$
 select coalesce(jsonb_agg(jsonb_build_object('id',id,'purpose',purpose,'relationship_id',relationship_id,'enabled',enabled,'version',version,'source_tables',source_tables,'since_at',since_at,'effective_enabled',enabled and (purpose in ('profile_memory','source_memory') or membership_epoch=(select epoch from private.membership_epochs where relationship_id=memory_consents.relationship_id)))),'[]') from private.memory_consents where owner_id=auth.uid();
$$;

-- All new business writes and negotiation entry points take the same gate first.
alter function private.negotiation_action(text,jsonb) rename to negotiation_action_pre_p3;
create function private.negotiation_action(action text,payload jsonb) returns jsonb language plpgsql security definer set search_path='' as $$
begin perform private.lock_ai_state();return private.negotiation_action_pre_p3(action,payload);end $$;
alter table public.lightweight_agreements add column revision bigint not null default 1;
alter table public.proposals add column revision bigint not null default 1;
create function private.joint_source_before() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if TG_OP='INSERT' then
  if exists(select 1 from private.source_revisions where source_table=TG_TABLE_NAME and source_id=new.id and deleted) then raise exception 'SOURCE_ID_RETIRED';end if;
  new.revision:=1;
 else
  if new.id<>old.id or new.relationship_id<>old.relationship_id or (to_jsonb(new)->>'card_id') is distinct from (to_jsonb(old)->>'card_id') or (to_jsonb(new)->>'negotiation_id') is distinct from (to_jsonb(old)->>'negotiation_id') then raise exception 'IMMUTABLE_SOURCE_SCOPE';end if;
  new.revision:=old.revision+1;
 end if;return new;
end $$;
create function private.joint_source_after() returns trigger language plpgsql security definer set search_path='' as $$
declare d jsonb;uid uuid;
begin
 d:=case when TG_OP='DELETE' then to_jsonb(old) else to_jsonb(new) end;
 if TG_TABLE_NAME='proposals' then select created_by into uid from public.negotiations where id=(d->>'negotiation_id')::uuid;
 else select sender_id into uid from public.relationship_wish_cards where id=(d->>'card_id')::uuid;end if;
 uid:=coalesce(uid,(select owner_id from private.source_revisions where source_table=TG_TABLE_NAME and source_id=(d->>'id')::uuid));
 insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,deleted,origin_at)
 values(TG_TABLE_NAME,(d->>'id')::uuid,uid,(d->>'relationship_id')::uuid,(d->>'revision')::bigint+case when TG_OP='DELETE' then 1 else 0 end,TG_OP='DELETE',(d->>'created_at')::timestamptz)
 on conflict(source_table,source_id) do update set revision=excluded.revision,deleted=excluded.deleted,changed_at=clock_timestamp();return null;
end $$;
do $$declare t text;begin foreach t in array array['lightweight_agreements','proposals'] loop
 execute format('create trigger joint_gate before insert or update or delete on public.%I for each statement execute function private.ai_write_gate()',t);
 execute format('create trigger joint_revision before insert or update on public.%I for each row execute function private.joint_source_before()',t);
 execute format('create trigger joint_source after insert or update or delete on public.%I for each row execute function private.joint_source_after()',t);
end loop;end $$;
create trigger negotiation_gate before insert or update or delete on public.negotiations for each statement execute function private.ai_write_gate();
create function private.joint_parent_changed() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if TG_TABLE_NAME='negotiations' then update public.proposals set revision=revision where negotiation_id=new.id;
 else update public.lightweight_agreements set revision=revision where card_id=new.id;end if;return null;
end $$;
create trigger joint_negotiation_parent after update on public.negotiations for each row execute function private.joint_parent_changed();
create trigger joint_card_parent after update on public.relationship_wish_cards for each row execute function private.joint_parent_changed();
insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,origin_at)
 select 'lightweight_agreements',a.id,c.sender_id,a.relationship_id,a.revision,a.created_at from public.lightweight_agreements a join public.relationship_wish_cards c on c.id=a.card_id;
insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,origin_at)
 select 'proposals',p.id,n.created_by,p.relationship_id,p.revision,p.created_at from public.proposals p join public.negotiations n on n.id=p.negotiation_id;

alter function private.memory_unit_valid(uuid) rename to memory_unit_valid_pre_p3;
create function private.memory_unit_valid(p_id uuid) returns boolean language sql security definer set search_path='' stable as $$
 select private.memory_unit_valid_pre_p3(p_id) and exists(select 1 from private.memory_units where id=p_id and (valid_until is null or valid_until>clock_timestamp()));
$$;
revoke all on function private.memory_source_authorization_p2(text,uuid),private.memory_source_authorization(text,uuid),private.joint_source_before(),private.joint_source_after(),private.joint_parent_changed(),private.memory_unit_valid_pre_p3(uuid),private.memory_unit_valid(uuid),private.negotiation_action_pre_p3(text,jsonb) from public,anon,authenticated,service_role;
revoke all on function private.negotiation_action(text,jsonb) from public,anon,service_role;
grant execute on function private.negotiation_action(text,jsonb) to authenticated;
commit;
