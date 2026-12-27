-- Completion changes matter to chat, care and reviews, but completed_at is
-- not a portrait input. Preserve the source fence for every consumer.
begin;
set local lock_timeout='4s';
select private.lock_ai_state();

create or replace function private.governed_source_after() returns trigger
language plpgsql security definer set search_path='' as $$
declare
  d jsonb;
  uid uuid;
  rid uuid;
  rev bigint;
  skip_new_ticket boolean := false;
  ignored constant text[] := array['completed_at','updated_at','revision','next_occurrence_generated'];
  auth_now jsonb;
begin
  d:=case when tg_op='DELETE' then to_jsonb(old) else to_jsonb(new) end;
  uid:=coalesce(d->>'owner_id',d->>'sender_id')::uuid;
  rid:=(d->>'relationship_id')::uuid;
  rev:=(d->>'revision')::bigint+case when tg_op='DELETE' then 1 else 0 end;

  if tg_op='UPDATE' and tg_table_name='personal_items' then
    if old.kind='todo' and old.completed_at is distinct from new.completed_at
       and d-ignored=to_jsonb(old)-ignored and rev=old.revision+1
       and exists(select from private.source_revisions r where r.source_table='personal_items'
         and r.source_id=new.id and r.owner_id=uid and not r.deleted and r.revision=old.revision) then
      -- Pending work still needs to be processed. Rotate its ticket so a
      -- pre-edit batch cannot acknowledge a stale source revision.
      skip_new_ticket := not exists(select from private.portrait_changes
        where source_table='personal_items' and source_id=new.id);
      if exists(select from private.memory_sources where source_table='personal_items' and source_id=new.id) then
        auth_now:=private.memory_source_authorization('personal_items',new.id);
        -- Never rebind an outdated or revoked edge. Legacy inputs without
        -- a per-source grant take the regular invalidation path.
        update private.memory_sources s set source_version=rev
          from private.memory_units m
          where s.source_table='personal_items' and s.source_id=new.id
            and s.source_version=old.revision and s.source_authorization=auth_now
            and m.id=s.memory_id and m.owner_id=uid and m.scope_type='personal'
            and m.lifecycle_state in ('active','archived');
        if exists(select from private.memory_sources s join private.memory_units m on m.id=s.memory_id
          where s.source_table='personal_items' and s.source_id=new.id and s.source_version<>rev
            and m.lifecycle_state='active') then
          skip_new_ticket := false;
        end if;
      end if;
    end if;
  end if;
  insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,deleted,origin_at)
  values(tg_table_name,(d->>'id')::uuid,uid,rid,rev,tg_op='DELETE',(d->>'created_at')::timestamptz)
  on conflict(source_table,source_id) do update set revision=excluded.revision,
    deleted=excluded.deleted,changed_at=clock_timestamp();

  if skip_new_ticket then
    delete from private.portrait_changes
      where source_table='personal_items' and source_id=new.id and owner_id=uid and revision=rev;
  end if;
  return null;
end $$;

create or replace function private.memory_source_changed() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  mid uuid;
  memo_edit boolean;
begin
  -- Keep the original first-write shortcut (124) and no-op check (041).
  if tg_op='INSERT' and new.source_table in ('personal_items','private_notes')
     and new.revision=1 and not new.deleted
     and not exists(select from private.memory_sources where source_table=new.source_table and source_id=new.source_id)
     and not exists(select from private.context_dependencies where dependency_kind='source'
                    and dependency_table=new.source_table and dependency_id=new.source_id)
  then return null; end if;
  if tg_op='UPDATE' and new.revision=old.revision and new.deleted=old.deleted and new.forget_epoch=old.forget_epoch
  then return null; end if;

  memo_edit := tg_op='UPDATE' and new.source_table='personal_items'
    and not old.deleted and not new.deleted and new.revision<>old.revision and new.forget_epoch=old.forget_epoch;

  -- A completion-only todo edit can advance an unchanged portrait edge
  -- under the same write gate. Other edits and revocations always cascade.
  for mid in select memory_id from private.memory_sources
      where source_table=new.source_table and source_id=new.source_id
        and not (memo_edit and source_version=new.revision and source_authorization is not null) loop
    perform private.invalidate_memory(mid);
  end loop;
  -- Match the anchor of invalidate_context. Without a direct edge, the
  -- recursive walk cannot reach any descendants. The gate excludes new edges.
  if not memo_edit or exists(select from private.context_dependencies
      where dependency_kind='source' and dependency_table=new.source_table and dependency_id=new.source_id) then
    perform private.invalidate_context('source',new.source_table,new.source_id);
  end if;
  if tg_op='UPDATE' then
    insert into private.legacy_context_blocks values(new.owner_id,'personal_chat') on conflict do nothing;
    insert into private.legacy_context_blocks values(new.owner_id,case when new.source_table='private_notes'
      then 'emotion_review' else 'memo_review' end) on conflict do nothing;
  end if;

  -- Since 078 the outbox only extracts shared facts. A personal item
  -- cannot qualify. Its portrait ticket is maintained by a separate trigger
  -- (113), including the consent, suppression and source revision checks.
  if not memo_edit then
    perform private.enqueue_memory_source(new.source_table,new.source_id);
  end if;
  return null;
end $$;

revoke all on function private.governed_source_after(),private.memory_source_changed()
  from public,anon,authenticated,service_role;
commit;
