-- The scheduler checks for expired leases every tick, independently of
-- owner and space. Keep completed jobs out of this lookup.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

create index advice_running_lease on private.advice_jobs(lease_until)
  where status='running';

-- Since 078 only shared facts are extracted through the outbox. A fresh
-- personal record with no existing references has nothing to invalidate.
-- Portrait and advice changes run in their own triggers and still fire.
-- Keep the entire original path for edits, deletes and existing references.
do $migration$
declare
  body text := pg_get_functiondef('private.memory_source_changed()'::regprocedure);
  marker text := $m$if TG_OP='UPDATE' and new.revision=old.revision$m$;
begin
  if strpos(body,marker)=0 then raise exception 'Unexpected source change trigger'; end if;
  execute replace(body, marker, $fast$
 if TG_OP='INSERT' and new.source_table in ('personal_items','private_notes')
    and new.revision=1 and not new.deleted
    and not exists(select from private.memory_sources where source_table=new.source_table and source_id=new.source_id)
    and not exists(select from private.context_dependencies where dependency_kind='source'
                   and dependency_table=new.source_table and dependency_id=new.source_id)
 then return null; end if;
 $fast$ || marker);
end $migration$;
commit;
