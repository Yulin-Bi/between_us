-- Preserve the deletion fast path from 142 alongside the version-aware
-- handling of completion-only changes from 155.
begin;
set local lock_timeout='4s';

CREATE OR REPLACE FUNCTION private.memory_source_changed()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  mid uuid;
  memo_edit boolean;
  skip_shared boolean;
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

  -- A deleted private source cannot become a shared extraction input.
  -- Never use this shortcut for the memory edge checks below.
  skip_shared := memo_edit or (new.deleted and new.source_table in ('personal_items','private_notes'));

  -- A completion-only todo edit can advance an unchanged portrait edge
  -- under the same write gate. Other edits and revocations always cascade.
  for mid in select memory_id from private.memory_sources
      where source_table=new.source_table and source_id=new.source_id
        and not (memo_edit and source_version=new.revision and source_authorization is not null) loop
    perform private.invalidate_memory(mid);
  end loop;
  -- Match the anchor of invalidate_context. Without a direct edge, the
  -- recursive walk cannot reach any descendants. The gate excludes new edges.
  if not skip_shared or exists(select from private.context_dependencies
      where dependency_kind='source' and dependency_table=new.source_table and dependency_id=new.source_id) then
    perform private.invalidate_context('source',new.source_table,new.source_id);
  end if;
  if tg_op='UPDATE' then
    insert into private.legacy_context_blocks values(new.owner_id,'personal_chat') on conflict do nothing;
    insert into private.legacy_context_blocks values(new.owner_id,case when new.source_table='private_notes'
      then 'emotion_review' else 'memo_review' end) on conflict do nothing;
  end if;

  -- Since 078 the outbox only extracts shared facts. A private item
  -- cannot qualify. Its portrait ticket is maintained by a separate trigger
  -- (113), including the consent, suppression and source revision checks.
  if not skip_shared then
    perform private.enqueue_memory_source(new.source_table,new.source_id);
  end if;
  return null;
end $function$
;

revoke all on function private.memory_source_changed() from public,anon,authenticated,service_role;
commit;
