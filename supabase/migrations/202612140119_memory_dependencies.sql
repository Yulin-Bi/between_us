-- Both dependency types are versioned edges. A consent and an input memory
-- with the same UUID must remain distinct, and both must keep real FKs.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();
lock table private.memory_dependencies, private.memory_comparison_dependencies in access exclusive mode;

alter table private.memory_dependencies
  drop constraint memory_dependencies_pkey,
  alter column consent_id drop not null,
  add column input_memory_id uuid references private.memory_units(id) on delete cascade;
alter table private.memory_dependencies rename column consent_version to dependency_version;

-- Exactly one target. NULLS NOT DISTINCT gives this nullable pair one logical
-- key per parent, even under concurrent inserts (PostgreSQL 15+).
alter table private.memory_dependencies
  add constraint memory_dependency_target check ((consent_id is null) <> (input_memory_id is null)),
  add constraint memory_dependency_not_self check (memory_id <> input_memory_id),
  add constraint memory_dependency_key unique nulls not distinct (memory_id,input_memory_id,consent_id);
insert into private.memory_dependencies(memory_id,input_memory_id,dependency_version)
  select memory_id,input_memory_id,input_version from private.memory_comparison_dependencies;

do $verify$
begin
  if exists (
    select memory_id,input_memory_id,input_version from private.memory_comparison_dependencies
    except
    select memory_id,input_memory_id,dependency_version from private.memory_dependencies
    where input_memory_id is not null
  ) then raise exception 'Incomplete comparison dependency migration'; end if;
end $verify$;

-- The logical key covers lookups and cascades by memory_id. Reverse queries
-- have distinct predicates and should only index the relevant target type.
drop index private.idx_memory_dependencies_memory_id, private.idx_memory_dependencies_consent_id;
create index memory_dependency_consent on private.memory_dependencies(consent_id)
  where consent_id is not null;
create index memory_dependency_input on private.memory_dependencies(input_memory_id)
  where input_memory_id is not null;
drop table private.memory_comparison_dependencies restrict;

-- Keep recursive walks, materialization and cascading invalidation scoped to
-- input edges. This is an updatable projection, never a second store.
create view private.memory_comparison_dependencies with (security_invoker = true) as
  select memory_id, input_memory_id, dependency_version as input_version
  from private.memory_dependencies where input_memory_id is not null
  with local check option;
revoke all on private.memory_comparison_dependencies, private.memory_dependencies
  from public, anon, authenticated, service_role;
alter table private.memory_dependencies enable row level security;

-- Pin the three consent writers to named columns. Do not duplicate the long
-- validation logic for creating portraits or change its security attributes.
do $writers$
declare
  f record;
  ddl text;
begin
  for f in select * from (values
    ('private.sync_preference(uuid)'::regprocedure,
      'insert into private.memory_dependencies values(',
      'insert into private.memory_dependencies(memory_id,consent_id,dependency_version) values('),
    ('private.insert_cross_source_memory_candidates(uuid,jsonb,jsonb,jsonb)'::regprocedure,
      'private.memory_dependencies (memory_id, consent_id, consent_version)',
      'private.memory_dependencies (memory_id, consent_id, dependency_version)'),
    ('public.finish_extraction_job(uuid,uuid,jsonb)'::regprocedure,
      'private.memory_dependencies(memory_id,consent_id,consent_version)',
      'private.memory_dependencies(memory_id,consent_id,dependency_version)')
  ) as x(signature,prior,replacement) loop
    ddl := pg_get_functiondef(f.signature);
    if strpos(ddl,f.prior)=0 then raise exception 'Unexpected definition of %', f.signature; end if;
    execute replace(ddl,f.prior,f.replacement);
  end loop;
end $writers$;
analyze private.memory_dependencies;
commit;
