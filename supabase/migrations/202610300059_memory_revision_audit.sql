-- Explicit replacement is a user decision, not confirmation of a whole topic.
-- Audit metadata must never become a second copy of deleted/corrected prose.
begin;
alter table private.memory_audit add column change_summary jsonb check(change_summary is null or jsonb_typeof(change_summary)='object');

create function private.audit_memory_change() returns trigger
language plpgsql security definer set search_path='' as $$
declare fields text[]:='{}';
begin
 if new.content is distinct from old.content then fields:=array_append(fields,'content');end if;
 if new.factual_basis is distinct from old.factual_basis then fields:=array_append(fields,'evidence');end if;
 if new.confirmation_state<>old.confirmation_state then fields:=array_append(fields,'confirmation');end if;
 if new.lifecycle_state<>old.lifecycle_state then fields:=array_append(fields,'lifecycle');end if;
 if new.operation is distinct from old.operation then fields:=array_append(fields,'operation');end if;
 if cardinality(fields)>0 then
  insert into private.memory_audit(actor_id,operation,memory_id,status,change_summary)
   values(auth.uid(),'memory_change',new.id,'done',jsonb_build_object('fields',fields,'from_version',old.version,'to_version',new.version,
    'old_length',char_length(old.content),'new_length',char_length(new.content)));
 end if;return null;
end $$;
create trigger memory_change_audit after update on private.memory_units for each row execute function private.audit_memory_change();

-- A legacy link is safe to version only when its target has not changed since
-- the candidate was created. Other old links remain unversioned, not guessed.
update private.memory_units m set related_memory_version=old.version from private.memory_units old
 where m.related_memory=old.id and m.related_memory_version is null and old.updated_at<=m.created_at;

create or replace function public.manage_memory(p_id uuid,p_action text) returns void
language plpgsql security definer set search_path='' as $$
declare m private.memory_units;previous private.memory_units;uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();
 select * into m from private.memory_units where id=p_id for update;
 if uid is null or not found or m.owner_id is distinct from uid or m.scope_type<>'personal' then raise exception 'FORBIDDEN';end if;
 if p_action='replace' then
  if private.memory_unit_valid(p_id) is not true or m.related_memory is null or m.related_memory_version is null
   or exists(select 1 from private.memory_sources where memory_id=p_id and source_table='profile_entries') then raise exception 'STALE_CONTEXT';end if;
  select * into previous from private.memory_units where id=m.related_memory for update;
  if not found or previous.id=m.id or previous.owner_id is distinct from uid or previous.scope_type<>m.scope_type
   or previous.relationship_id is distinct from m.relationship_id or previous.memory_type<>m.memory_type
   or previous.context_tag is distinct from m.context_tag or previous.version<>m.related_memory_version
   or private.memory_unit_valid(previous.id) is not true
   or exists(select 1 from private.memory_sources where memory_id=previous.id and source_table='profile_entries') then raise exception 'STALE_CONTEXT';end if;
  -- Keep all source erasure/consent boundaries, while retiring the old model
  -- interpretation without causing the accepted replacement to invalidate itself.
  perform private.materialize_memory_inputs(p_id);
 end if;
 perform private.manage_memory_p2(p_id,case when p_action='replace' then 'confirm' else p_action end);
 if p_action in ('confirm','replace') and m.memory_type='preference' then update private.memory_units set valid_until=null where id=p_id;end if;
 if p_action='replace' then
  update private.memory_units set lifecycle_state='archived',version=version+1,operation='SUPERSEDE',updated_at=clock_timestamp() where id=previous.id;
  perform private.invalidate_context('memory','memory_units',previous.id);
 end if;
end $$;

alter function public.get_personal_memory() rename to get_personal_memory_before_learning;
alter function public.get_personal_memory_before_learning() set schema private;
create function public.get_personal_memory() returns jsonb
language plpgsql security definer set search_path='' as $$
declare data jsonb;items jsonb;
begin
 data:=private.get_personal_memory_before_learning();
 select coalesce(jsonb_agg(x||jsonb_build_object('related_memory_version',m.related_memory_version)),'[]') into items
  from jsonb_array_elements(data->'memories') x join private.memory_units m on m.id=(x->>'id')::uuid;
 return data||jsonb_build_object('memories',items);
end $$;

revoke all on function private.audit_memory_change(),private.get_personal_memory_before_learning() from public,anon,authenticated,service_role;
revoke all on function public.manage_memory(uuid,text),public.get_personal_memory() from public,anon,service_role;
grant execute on function public.manage_memory(uuid,text),public.get_personal_memory() to authenticated;
commit;
