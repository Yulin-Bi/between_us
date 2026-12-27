-- 115. audit_events never acquired a producer. Manual private insights retired in 013.
-- Empty installations only. On other installations require a deliberate data migration.
begin;
set local lock_timeout='5s';
select private.lock_ai_state();
lock table public.audit_events,public.private_insights in access exclusive mode;
do $guard$
declare
  f record;
  ddl text;
begin
  if exists (select from public.audit_events) or exists (select from public.private_insights) then
    raise exception 'RETIRED_TABLE_HAS_DATA: preserve and review existing history before proceeding';
  end if;
  -- Retain the existing review, erasure and account teardown logic, changing only
  -- the three now-unnecessary deletes. Abort on an unexpected function definition.
  for f in select * from (values
    ('private.erase_private_data_pre_p0()'::regprocedure,
     'delete from public.private_insights where owner_id=uid;'),
    ('private.execute_account_deletion_pre_p0(uuid)'::regprocedure,
     'delete from public.private_insights where owner_id=p_user;'),
    ('private.configure_review_before_defaults(text,boolean)'::regprocedure,
     E'if not allow_processing then\n    delete from public.private_insights where owner_id = uid and scope = target_scope;\n  end if;')
  ) as x(signature,old_statement) loop
    ddl:=replace(pg_get_functiondef(f.signature),chr(13),'');
    if strpos(ddl,f.old_statement)=0 then
      raise exception 'Unexpected definition for %', f.signature;
    end if;
    execute replace(ddl,f.old_statement,'');
  end loop;
  if exists (select from pg_proc
              where pronamespace in ('public'::regnamespace,'private'::regnamespace)
                and prosrc ~* '\m(audit_events|private_insights)\M') then
    raise exception 'Retired table is still used by a database function';
  end if;
end $guard$;
drop table public.private_insights,public.audit_events restrict;
notify pgrst,'reload schema';
commit;
