-- Opt-in, verbatim memories from one owner's private conversations. A solo
-- assistant has its own relationship id. Never widen the portrait allowlist.
begin;
set local lock_timeout='5s';
select private.lock_ai_state();

create table private.chat_memory_settings (
  owner_id uuid primary key references auth.users on delete cascade,
  enabled boolean not null default false,
  version bigint not null default 0 check(version >= 0),
  enabled_at timestamptz,
  check(enabled = (enabled_at is not null))
);
-- No second copy of discarded text. This per-grant digest prevents an
-- archived or forgotten quote from coming back in a later conversation.
create table private.chat_memory_keys (
  owner_id uuid not null references private.chat_memory_settings on delete cascade,
  relationship_id uuid not null references public.relationships on delete cascade,
  fingerprint bytea not null,
  primary key(owner_id,relationship_id,fingerprint)
);
alter table private.chat_memory_settings enable row level security;
alter table private.chat_memory_keys enable row level security;
revoke all on private.chat_memory_settings,private.chat_memory_keys from public,anon,authenticated,service_role;
create trigger zz_guard_account_write before insert or update or delete on private.chat_memory_settings
  for each statement execute function private.guard_account_write();

alter table private.source_revisions drop constraint source_revisions_source_table_check;
alter table private.source_revisions add constraint source_revisions_source_table_check
  check(source_table in ('personal_items','private_notes','relationship_wish_cards',
    'profile_entries','lightweight_agreements','proposals','agent_messages')) not valid;
alter table private.source_revisions validate constraint source_revisions_source_table_check;

create function private.chat_source_authorization(p_id uuid) returns jsonb
language sql stable security definer set search_path='' as $$
  select jsonb_build_object(
    'scope_type','personal','owner_id',v.owner_id,'relationship_id',v.relationship_id,
    'membership_epoch',coalesce(e.epoch,0),'consents','[]'::jsonb,
    'processing_epochs',jsonb_build_object(v.owner_id::text,coalesce(pe.epoch,0)),
    'chat_version',g.version,'forget_epoch',v.forget_epoch)
  from private.source_revisions v
  join private.chat_memory_settings g on g.owner_id=v.owner_id and g.enabled and v.origin_at>=g.enabled_at
  join public.agent_messages a on a.id=v.source_id and a.role='user' and a.owner_id=v.owner_id
    and a.relationship_id=v.relationship_id and a.created_at=v.origin_at
  join public.relationships r on r.id=v.relationship_id and r.status='active'
  join public.relationship_members rm on rm.relationship_id=r.id and rm.user_id=v.owner_id
  left join private.membership_epochs e on e.relationship_id=r.id
  left join private.processing_epochs pe on pe.user_id=v.owner_id
  where v.source_table='agent_messages' and v.source_id=p_id and not v.deleted
    and not exists(select from public.deletion_requests d where d.user_id=v.owner_id)
    and not exists(select from private.memory_suppressions s where s.owner_id=v.owner_id
      and s.source_table=v.source_table and s.source_id=v.source_id);
$$;

alter function private.memory_source_authorization(text,uuid) rename to memory_source_authorization_before_chat;
create function private.memory_source_authorization(p_table text,p_source uuid) returns jsonb
language plpgsql stable security definer set search_path='' as $$
begin
  if p_table='agent_messages' then return private.chat_source_authorization(p_source);end if;
  return private.memory_source_authorization_before_chat(p_table,p_source);
end $$;

create function private.chat_memory_allowed(p_memory uuid,p_owner uuid,p_relationship uuid)
returns boolean language sql stable security definer set search_path='' as $$
  select exists(
    select from private.memory_units m
    join private.memory_sources s on s.memory_id=m.id and s.source_table='agent_messages'
    join private.source_revisions v using(source_table,source_id)
    where m.id=p_memory and m.scope_type='personal' and m.owner_id=p_owner
      and m.relationship_id=p_relationship and m.context_tag='chat'
      and m.lifecycle_state='active' and m.confirmation_state='confirmed'
      and m.content is not null and v.owner_id=p_owner and v.relationship_id=p_relationship
      and v.revision=s.source_version and not v.deleted
      and s.source_authorization=private.chat_source_authorization(s.source_id)
  );
$$;

create function private.chat_fingerprint(p_owner uuid,p_relationship uuid,p_content text)
returns bytea language sql immutable strict set search_path='' as $$
  select sha256(convert_to(p_owner::text||':'||p_relationship::text||':'||lower(btrim(p_content)), 'UTF8'));
$$;
create function private.chat_memory_duplicate(p_owner uuid,p_relationship uuid,p_content text)
returns boolean language sql stable security definer set search_path='' as $$
  select exists(select from private.chat_memory_keys k where k.owner_id=p_owner
    and k.relationship_id=p_relationship and k.fingerprint=private.chat_fingerprint(p_owner,p_relationship,p_content));
$$;

-- The chat finalizer holds the write gate, checks the request's grant version
-- and supplies the ID returned by save_chat_turn. No client may invoke this.
create function private.record_chat_memory(p_owner uuid,p_relationship uuid,p_user_message uuid,p_content text)
returns uuid language plpgsql security definer set search_path='' as $$
declare
  a jsonb;
  mid uuid;
  quote_text text:=btrim(p_content);
begin
  if quote_text is null or length(quote_text) not between 1 and 300 then raise exception 'FORBIDDEN';end if;
  insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,origin_at)
    select 'agent_messages',m.id,m.owner_id,m.relationship_id,1,m.created_at
    from public.agent_messages m
    join private.context_artifacts c on c.artifact_kind='agent_message' and c.artifact_id=m.id
      and c.owner_id=m.owner_id and c.context_allowed
    where m.id=p_user_message and m.owner_id=p_owner and m.relationship_id=p_relationship
      and m.role='user' and strpos(m.content,quote_text)>0
    on conflict do nothing;
  if not found then raise exception 'STALE_CONTEXT';end if;
  a:=private.chat_source_authorization(p_user_message);
  if a is null then raise exception 'STALE_CONTEXT';end if;
  insert into private.chat_memory_keys values(p_owner,p_relationship,
    private.chat_fingerprint(p_owner,p_relationship,quote_text)) on conflict do nothing;
  if not found then raise exception 'STALE_CONTEXT';end if;
  insert into private.memory_units(
    scope_type,owner_id,relationship_id,memory_type,context_tag,content,confirmation_state,
    authorization_snapshot,operation,factual_basis
  ) values(
    'personal',p_owner,p_relationship,'episode','chat',quote_text,'confirmed',
    a,'ADD',jsonb_build_array(jsonb_build_object('source_id',p_user_message,'quote',quote_text))
  ) returning id into mid;
  insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
    values(mid,'agent_messages',p_user_message,1,a);
  return mid;
end $$;

-- Only an author can correct a quote through the existing portrait controls.
-- The original excerpt remains the evidence, but is not fresh model context.
create function private.retire_chat_context() returns trigger
language plpgsql security definer set search_path='' as $$
declare msg uuid;
begin
  select source_id into msg from private.memory_sources where memory_id=old.id and source_table='agent_messages';
  if not found then return null;end if;
  if new.content is distinct from old.content and new.content is not null then
    insert into private.chat_memory_keys values(old.owner_id,old.relationship_id,
      private.chat_fingerprint(old.owner_id,old.relationship_id,new.content)) on conflict do nothing;
  end if;
  update private.context_artifacts set context_allowed=false
    where artifact_kind='agent_message' and artifact_id=msg and context_allowed;
  if found then perform private.invalidate_context('artifact','agent_message',msg);end if;
  return null;
end $$;
create trigger retire_chat_context after update of lifecycle_state,content on private.memory_units
  for each row when (old.context_tag='chat' and (
    (old.lifecycle_state<>new.lifecycle_state and new.lifecycle_state in ('archived','inactive'))
    or old.content is distinct from new.content))
  execute function private.retire_chat_context();

create function private.retire_chat_memory(p_owner uuid,p_memory uuid,p_version bigint,p_forget boolean)
returns void language plpgsql security definer set search_path='' as $$
declare rel uuid;
begin
  select relationship_id into rel from private.memory_units where id=p_memory
    and version=p_version and owner_id=p_owner for update;
  if not found or p_forget is null or not private.chat_memory_allowed(p_memory,p_owner,rel)
      or not private.memory_unit_valid(p_memory) then raise exception 'STALE_CONTEXT';end if;
  if p_forget then
    insert into private.memory_suppressions(owner_id,source_table,source_id)
      select p_owner,source_table,source_id from private.memory_sources where memory_id=p_memory
      on conflict do nothing;
    update private.source_revisions v set forget_epoch=forget_epoch+1 from private.memory_sources s
      where s.memory_id=p_memory and s.source_table=v.source_table and s.source_id=v.source_id;
  else
    update private.memory_units set lifecycle_state='archived',version=version+1,
      operation='SUPERSEDE',updated_at=clock_timestamp() where id=p_memory;
    perform private.invalidate_context('memory','memory_units',p_memory);
  end if;
end $$;

-- Chat history remains readable by the owner after revocation. The private
-- memory and its supporting excerpt are removed in the same transaction.
create function private.clear_chat_memories(p_owner uuid) returns void
language plpgsql security definer set search_path='' as $$
declare ids uuid[];
begin
  select array_agg(m.id) into ids from private.memory_units m
    join private.memory_sources s on s.memory_id=m.id
    where m.owner_id=p_owner and s.source_table='agent_messages';
  -- A later turn can depend on every earlier turn in a long thread.
  -- Traverse the union of their descendants once, before the per-record
  -- retirement hook. Already blocked nodes can still have live descendants.
  with recursive affected(kind,id) as (
    select 'agent_message'::text,s.source_id from private.memory_sources s
      where s.memory_id=any(ids) and s.source_table='agent_messages'
    union
    select d.artifact_kind,d.artifact_id
      from affected a join private.context_dependencies d
        on d.dependency_kind='artifact' and d.dependency_table=a.kind and d.dependency_id=a.id
  )
  update private.context_artifacts c set context_allowed=false from affected a
    where c.artifact_kind=a.kind and c.artifact_id=a.id and c.context_allowed;
  perform private.invalidate_consent_memories(ids);
  delete from private.memory_units where id=any(ids);
  delete from private.memory_suppressions where owner_id=p_owner and source_table='agent_messages';
  delete from private.source_revisions where owner_id=p_owner and source_table='agent_messages';
  delete from private.chat_memory_keys where owner_id=p_owner;
end $$;

create function public.chat_memory_access() returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); g private.chat_memory_settings;
begin
  if uid is null or exists(select from public.deletion_requests where user_id=uid) then
    raise exception 'FORBIDDEN';
  end if;
  select * into g from private.chat_memory_settings where owner_id=uid;
  return jsonb_build_object('enabled',coalesce(g.enabled,false),'version',coalesce(g.version,0));
end $$;

create function public.set_chat_memory_access(p_owner uuid,p_enabled boolean,p_version bigint)
returns jsonb language plpgsql security definer set search_path='' as $$
declare g private.chat_memory_settings;
begin
  if p_owner is null or p_owner is distinct from auth.uid() or p_enabled is null then
    raise exception 'FORBIDDEN';
  end if;
  perform private.lock_ai_state();
  if exists(select from public.deletion_requests where user_id=p_owner) then raise exception 'FORBIDDEN';end if;
  insert into private.chat_memory_settings(owner_id) values(p_owner) on conflict do nothing;
  select * into g from private.chat_memory_settings where owner_id=p_owner for update;
  if g.version is distinct from p_version then raise exception 'STALE_CONTEXT';end if;
  if g.enabled<>p_enabled then
    update private.chat_memory_settings set enabled=p_enabled,version=version+1,
      enabled_at=case when p_enabled then clock_timestamp() end where owner_id=p_owner;
    if not p_enabled then perform private.clear_chat_memories(p_owner);end if;
  end if;
  return public.chat_memory_access();
end $$;

create function private.revoke_deleted_chat_memories() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  update private.source_revisions v set revision=v.revision+1,deleted=true,changed_at=clock_timestamp()
    from removed_messages d where v.source_table='agent_messages' and v.source_id=d.id and not v.deleted;
  return null;
end $$;
create trigger revoke_deleted_chat_memories after delete on public.agent_messages
  referencing old table as removed_messages for each statement execute function private.revoke_deleted_chat_memories();

create function private.revoke_changed_chat_memory() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  update private.source_revisions set revision=revision+1,deleted=true,changed_at=clock_timestamp()
    where source_table='agent_messages' and source_id=old.id and not deleted;
  return null;
end $$;
create trigger revoke_changed_chat_memory after update on public.agent_messages
  for each row when ((new.id,new.owner_id,new.relationship_id,new.role,new.thread_id,new.content,new.created_at)
    is distinct from (old.id,old.owner_id,old.relationship_id,old.role,old.thread_id,old.content,old.created_at))
  execute function private.revoke_changed_chat_memory();

-- Keep the existing ownership/revision checks. Return only the quoted
-- fraction of the original message in personal portrait evidence.
do $patch$
declare f text; patched text;
begin
  f:=pg_get_functiondef('public.get_memory_sources(uuid)'::regprocedure);
  patched:=replace(f,$old$private.extraction_record(s.source_table, s.source_id) as record$old$,
    $new$case when s.source_table='agent_messages' then
            jsonb_build_object('content',m.factual_basis #>> '{0,quote}','at',v.origin_at)
          else private.extraction_record(s.source_table, s.source_id) end as record$new$);
  if patched=f then raise exception 'unexpected get_memory_sources projection';end if;
  f:=replace(patched,$old$s.source_table in ('personal_items','private_notes')$old$,
    $new$s.source_table in ('personal_items','private_notes','agent_messages')$new$);
  if patched=f then raise exception 'unexpected get_memory_sources scope';end if;
  execute f;

  -- Include the originating space on the existing paginated portrait card.
  f:=pg_get_functiondef('public.personal_portraits(boolean,timestamptz,uuid,uuid)'::regprocedure);
  patched:=replace(f,$old$'context_tag',m.context_tag,$old$,
    $new$'chat_space',case when m.context_tag='chat' then
        (select r.name from public.relationships r where r.id=m.relationship_id and private.is_member(r.id)) end,
      'context_tag',m.context_tag,$new$);
  if patched=f then raise exception 'unexpected personal_portraits projection';end if;
  execute patched;
end $patch$;

-- The generic vector collection routes personal items by owner alone.
-- Apply the same exclusion as direct profile entries, including repair runs.
create trigger chat_vector_exclusion after insert on private.memory_sources
  for each row when (new.source_table='agent_messages') execute function private.prune_profile_ticket();
do $patch$
declare fn regprocedure; f text; patched text;
begin
  foreach fn in array array[
    'private.enqueue_vector_change()'::regprocedure,
    'public.recheck_vector_window()'::regprocedure,
    'public.vector_ledger_page(integer,uuid,uuid)'::regprocedure,
    'public.claim_vector_changes(uuid,integer)'::regprocedure,
    'public.verify_confirmed_memory_versions(jsonb)'::regprocedure
  ] loop
    f:=pg_get_functiondef(fn);
    patched:=regexp_replace(f,$old$source_table\s*=\s*'profile_entries'$old$,
       $new$source_table in ('profile_entries','agent_messages')$new$,'g');
    if patched=f then raise exception 'unexpected vector guard %',fn;end if;
    execute patched;
  end loop;
end $patch$;

-- The private erase RPC keeps the account. Preserve a monotonically
-- increasing, disabled grant so an old client cannot re-authorize by replay.
do $patch$
declare f text; patched text;
begin
  f:=pg_get_functiondef('private.erase_private_data()'::regprocedure);
  patched:=replace(f,'perform private.erase_private_data_p0b();',
    $new$update private.chat_memory_settings set enabled=false,enabled_at=null,version=version+1
      where owner_id=auth.uid();
    perform private.clear_chat_memories(auth.uid());
    perform private.erase_private_data_p0b();$new$);
  if patched=f then raise exception 'unexpected erase_private_data';end if;
  execute patched;
  f:=pg_get_functiondef('public.execute_account_deletion(uuid)'::regprocedure);
  patched:=replace(f,'perform private.execute_account_deletion_086(p_user);',
    $new$perform private.clear_chat_memories(p_user);
    delete from private.chat_memory_settings where owner_id=p_user;
    perform private.execute_account_deletion_086(p_user);$new$);
  if patched=f then raise exception 'unexpected execute_account_deletion';end if;
  execute patched;
end $patch$;

revoke all on function
  private.memory_source_authorization_before_chat(text,uuid),
  private.memory_source_authorization(text,uuid),private.chat_source_authorization(uuid),
  private.chat_memory_allowed(uuid,uuid,uuid),private.chat_fingerprint(uuid,uuid,text),
  private.chat_memory_duplicate(uuid,uuid,text),private.record_chat_memory(uuid,uuid,uuid,text),
  private.retire_chat_memory(uuid,uuid,bigint,boolean),private.retire_chat_context(),
  private.clear_chat_memories(uuid),private.revoke_deleted_chat_memories(),private.revoke_changed_chat_memory(),
  public.chat_memory_access(),public.set_chat_memory_access(uuid,boolean,bigint)
  from public,anon,authenticated,service_role;
grant execute on function public.chat_memory_access(),public.set_chat_memory_access(uuid,boolean,bigint)
  to authenticated;
commit;
