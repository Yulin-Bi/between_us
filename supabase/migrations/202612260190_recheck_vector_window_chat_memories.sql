-- 1A follow-up: complete vector lifecycle for confirmed personal chat long-term memories.
--
-- Fixes three legacy pre-1A exclusions:
-- 1. Drop `chat_vector_exclusion` trigger on `private.memory_sources` so newly
--    recorded chat memories (`agent_messages`) keep their `private.vector_changes`
--    ticket and get embedded into `personal:{owner_id}` within seconds.
--    (`profile_vector_exclusion` for `profile_entries` remains intact.)
-- 2. Update `public.recheck_vector_window()` so periodic maintenance no longer
--    prunes active confirmed chat memory vectors (while still pruning revoked,
--    forgotten, superseded, deleted, or `profile_entries` vectors).
-- 3. Update `private.revoke_deleted_chat_memories()` so deleting a chat message
--    or thread synchronously purges the corresponding `private.openjiuwen_memory_vectors`
--    and `private.vector_changes` rows immediately.
-- 4. Backfill active confirmed chat memories into `private.vector_changes` and wake
--    the vector worker.

begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- 1. Stop pruning vector tickets when `private.record_chat_memory` inserts `agent_messages` provenance.
drop trigger if exists chat_vector_exclusion on private.memory_sources;

-- 2. Stop periodic maintenance from pruning valid active confirmed chat memory vectors.
create or replace function public.recheck_vector_window()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  w private.worker_leases;
  ids uuid[];
  docs text[];
  changed uuid[];
  n int;
begin
  if to_regclass('private.openjiuwen_memory_vectors') is null then
    return 0;
  end if;
  insert into private.worker_leases(task) values ('vector_cursor') on conflict do nothing;
  select * into w from private.worker_leases where task = 'vector_cursor' for update;

  ids := array(
    select id
      from private.memory_units
     where id > coalesce(w.cursor_id, '00000000-0000-0000-0000-000000000000')
       and lifecycle_state = 'active'
       and confirmation_state = 'confirmed'
     order by id
     limit 500
  );
  docs := array(
    select doc_id
      from private.openjiuwen_memory_vectors
     where collection_name = 'zhijian_semantic_memories'
       and doc_id > coalesce(w.cursor_doc, '')
     order by doc_id
     limit 32
  );
  changed := array(
    select m.id
      from private.memory_units m
      left join private.openjiuwen_memory_vectors v
        on v.collection_name = 'zhijian_semantic_memories'
       and v.doc_id = 'ledger:' || m.id::text
     where m.id = any(ids)
       and (
         v.doc_id is null
         or v.metadata->>'ledger_version' is distinct from m.version::text
         or v.metadata->>'content_hash' is null
       )
       and not exists (
         select from private.memory_sources s
          where s.memory_id = m.id
            and s.source_table = 'profile_entries'
       )
       and not exists (
         select from public.deletion_requests d
          where d.user_id = m.owner_id
       )
       and private.memory_unit_valid(m.id)
  );

  -- Prune only after taking the same fence as memory edits and verifying again.
  if cardinality(docs) > 0 and exists (
    select from private.openjiuwen_memory_vectors v
     where v.collection_name = 'zhijian_semantic_memories'
       and v.doc_id = any(docs)
       and (
         v.doc_id like 'distilled:%'
         or (
           v.doc_id like 'ledger:%'
           and not exists (
             select from private.memory_units m
              where m.id = case
                  when substring(v.doc_id from 8) ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                    then substring(v.doc_id from 8)::uuid
                end
                and m.lifecycle_state = 'active'
                and m.confirmation_state = 'confirmed'
                and private.memory_unit_valid(m.id)
                and not exists (
                  select from private.memory_sources s
                   where s.memory_id = m.id
                     and s.source_table = 'profile_entries'
                )
                and not exists (
                  select from public.deletion_requests d
                   where d.user_id = m.owner_id
                )
           )
         )
       )
  ) then
    perform private.lock_ai_state();
    delete from private.openjiuwen_memory_vectors v
     where v.collection_name = 'zhijian_semantic_memories'
       and v.doc_id = any(docs)
       and (
         v.doc_id like 'distilled:%'
         or (
           v.doc_id like 'ledger:%'
           and not exists (
             select from private.memory_units m
              where m.id = case
                  when substring(v.doc_id from 8) ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                    then substring(v.doc_id from 8)::uuid
                end
                and m.lifecycle_state = 'active'
                and m.confirmation_state = 'confirmed'
                and private.memory_unit_valid(m.id)
                and not exists (
                  select from private.memory_sources s
                   where s.memory_id = m.id
                     and s.source_table = 'profile_entries'
                )
                and not exists (
                  select from public.deletion_requests d
                   where d.user_id = m.owner_id
                )
           )
         )
       );
  end if;

  insert into private.vector_changes(memory_id)
  select id from private.memory_units where id = any(changed)
  on conflict do nothing;
  get diagnostics n = row_count;

  update private.worker_leases
     set cursor_id = case when cardinality(ids) = 500 then ids[500] end,
         cursor_doc = case when cardinality(docs) = 32 then docs[32] end
   where task = 'vector_cursor';
  return n;
end $$;

revoke all on function public.recheck_vector_window()
  from public, anon, authenticated;
grant execute on function public.recheck_vector_window()
  to service_role;

-- 3. Synchronously purge vectors and pending tickets when chat messages or threads are deleted.
create or replace function private.revoke_deleted_chat_memories()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  vec_reg regclass := to_regclass('private.openjiuwen_memory_vectors');
  mids uuid[];
begin
  update private.source_revisions v
     set revision = v.revision + 1,
         deleted = true,
         changed_at = clock_timestamp()
    from removed_messages d
   where v.source_table = 'agent_messages'
     and v.source_id = d.id
     and not v.deleted;

  select array_agg(distinct s.memory_id)
    into mids
    from private.memory_sources s
    join removed_messages d on d.id = s.source_id
   where s.source_table = 'agent_messages';

  if mids is not null and cardinality(mids) > 0 then
    delete from private.vector_changes where memory_id = any(mids);
    if vec_reg is not null then
      if exists (
        select 1
          from pg_catalog.pg_attribute
         where attrelid = vec_reg
           and attname = 'unit_id'
           and not attisdropped
      ) then
        execute 'delete from private.openjiuwen_memory_vectors where unit_id = any($1) or doc_id = any($2)'
          using mids, array(select 'ledger:' || x::text from unnest(mids) x);
      else
        execute 'delete from private.openjiuwen_memory_vectors where doc_id = any($1)'
          using array(select 'ledger:' || x::text from unnest(mids) x);
      end if;
    end if;
  end if;
  return null;
end $$;

revoke all on function private.revoke_deleted_chat_memories()
  from public, anon, authenticated, service_role;

-- 4. Backfill confirmed active chat memories missing from openjiuwen_memory_vectors.
insert into private.vector_changes (memory_id, available_at, route_id)
select m.id, clock_timestamp(), coalesce(m.owner_id, m.relationship_id)
  from private.memory_units m
 where m.scope_type = 'personal'
   and m.context_tag = 'chat'
   and m.lifecycle_state = 'active'
   and m.confirmation_state = 'confirmed'
   and m.content is not null
   and private.memory_unit_valid(m.id) is true
   and not exists (
     select 1 from public.deletion_requests d where d.user_id = m.owner_id
   )
on conflict (memory_id) do update
   set available_at = excluded.available_at,
       route_id = excluded.route_id,
       ticket = null;

select pg_notify('zhijian_vector_wake', '1');

commit;
