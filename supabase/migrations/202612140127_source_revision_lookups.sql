-- Match both columns of source_revisions(source_table text, source_id uuid).
-- TG_TABLE_NAME retains the name type's "C" collation even after ::text.
-- Match the column's default collation or the leading key becomes a filter.
begin;
set local lock_timeout = '5s';

-- Keep the revision, retirement and owner fallback logic unchanged. Only
-- adjust the existing predicates in the trigger functions from 040/041/047.
do $lookup$
declare
  item record;
  body text;
  predicate constant text := 'source_table=TG_TABLE_NAME and source_id=';
begin
  for item in select * from (values
    ('private.source_revision_before()'::regprocedure, 2),
    ('private.governed_source_before()'::regprocedure, 2),
    ('private.joint_source_before()'::regprocedure, 1),
    ('private.joint_source_after()'::regprocedure, 1)
  ) targets(fn, expected)
  loop
    body := pg_get_functiondef(item.fn);
    if cardinality(string_to_array(body, predicate)) <> item.expected + 1 then
      raise exception 'Unexpected source revision lookup in %', item.fn;
    end if;
    execute replace(body, predicate, 'source_table=TG_TABLE_NAME::text collate "default" and source_id=');
  end loop;
end $lookup$;
commit;
