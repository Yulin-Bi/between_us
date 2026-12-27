-- Source edits already run under the exclusive AI gate. Trim the work while
-- holding it, without changing which operations take that gate or when.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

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

  -- Derived memories have their own edges and always need invalidation.
  for mid in select memory_id from private.memory_sources
      where source_table=new.source_table and source_id=new.source_id loop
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
commit;
