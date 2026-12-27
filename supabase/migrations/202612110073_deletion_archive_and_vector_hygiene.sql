-- 073: Deletion, Archive Restore & pgvector Hygiene
-- 1) Zero-lag pgvector pruning trigger when memory_units are archived/invalidated/deleted.
-- 2) Support `manage_memory(p_id, 'restore')` to restore valid archived personal memories.
-- 3) Clean up shared vectors, ACE playbooks, advice state, and 0-member orphan spaces on `leave`.
-- 4) Paginate `list_confirmed_memories_for_vectors(p_limit, p_offset)` so >200 active memories never get mis-pruned.
-- 5) Complete `execute_account_deletion` cleanup for `user_worker_state`, companion playbooks, and `openjiuwen_memory_vectors`.

-- ---------------------------------------------------------------------------
-- 1) Zero-lag pgvector pruning trigger on private.memory_units
-- ---------------------------------------------------------------------------
create or replace function private.prune_memory_unit_vector()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if to_regclass('private.openjiuwen_memory_vectors') is null then
    return coalesce(new, old);
  end if;

  if tg_op = 'DELETE'
     or new.lifecycle_state is distinct from 'active'
     or new.confirmation_state is distinct from 'confirmed' then
    execute 'delete from private.openjiuwen_memory_vectors where doc_id = $1'
      using 'ledger:' || old.id::text;
  end if;

  return coalesce(new, old);
end;
$$;

revoke all on function private.prune_memory_unit_vector() from public, anon, authenticated, service_role;

drop trigger if exists prune_memory_unit_vector_trg on private.memory_units;
create trigger prune_memory_unit_vector_trg
after update of lifecycle_state, confirmation_state or delete on private.memory_units
for each row execute function private.prune_memory_unit_vector();

-- ---------------------------------------------------------------------------
-- 2) Support `restore` action in public.manage_memory (for archived personal memories)
-- ---------------------------------------------------------------------------
create or replace function public.manage_memory(p_id uuid, p_action text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  m private.memory_units;
  previous private.memory_units;
  uid uuid := auth.uid();
begin
  perform private.lock_ai_state();
  select * into m from private.memory_units where id = p_id for update;
  if uid is null or not found or m.owner_id is distinct from uid or m.scope_type <> 'personal' then
    raise exception 'FORBIDDEN';
  end if;

  if p_action = 'restore' then
    if exists (select 1 from public.deletion_requests where user_id = uid) then
      raise exception 'FORBIDDEN';
    end if;
    if m.lifecycle_state <> 'archived'
       or m.content is null
       or exists (
         select 1 from private.memory_sources
         where memory_id = p_id and source_table = 'profile_entries'
       ) then
      raise exception 'STALE_CONTEXT';
    end if;

    update private.memory_units
    set lifecycle_state = 'active',
        version = version + 1,
        updated_at = clock_timestamp(),
        valid_until = case
          when valid_until is not null and valid_until <= now() then null
          else valid_until
        end
    where id = p_id;

    -- Re-check full validity (sources not deleted/suppressed, auth snapshot intact,
    -- comparison parents valid); raising rolls back the UPDATE atomically.
    if private.memory_unit_valid(p_id) is not true then
      raise exception 'STALE_CONTEXT';
    end if;

    perform private.invalidate_context('memory', 'memory_units', p_id);
    insert into private.memory_audit(actor_id, operation, memory_id, status)
    values (uid, 'restore', p_id, 'done');
    return;
  end if;

  if p_action = 'replace' then
    if private.memory_unit_valid(p_id) is not true
       or m.related_memory is null
       or m.related_memory_version is null
       or exists (
         select 1 from private.memory_sources
         where memory_id = p_id and source_table = 'profile_entries'
       ) then
      raise exception 'STALE_CONTEXT';
    end if;
    select * into previous from private.memory_units where id = m.related_memory for update;
    if not found or previous.id = m.id or previous.owner_id is distinct from uid
       or previous.scope_type <> m.scope_type
       or previous.relationship_id is distinct from m.relationship_id
       or previous.memory_type <> m.memory_type
       or previous.context_tag is distinct from m.context_tag
       or previous.version <> m.related_memory_version
       or private.memory_unit_valid(previous.id) is not true
       or exists (
         select 1 from private.memory_sources
         where memory_id = previous.id and source_table = 'profile_entries'
       ) then
      raise exception 'STALE_CONTEXT';
    end if;
    perform private.materialize_memory_inputs(p_id);
  end if;

  perform private.manage_memory_p2(
    p_id,
    case when p_action = 'replace' then 'confirm' else p_action end
  );

  if p_action in ('confirm', 'replace') and m.memory_type = 'preference' then
    update private.memory_units set valid_until = null where id = p_id;
  end if;

  if p_action = 'replace' then
    update private.memory_units
    set lifecycle_state = 'archived',
        version = version + 1,
        operation = 'SUPERSEDE',
        updated_at = clock_timestamp()
    where id = previous.id;
    perform private.invalidate_context('memory', 'memory_units', previous.id);
  end if;
end;
$$;

revoke all on function public.manage_memory(uuid, text) from public, anon, service_role;
grant execute on function public.manage_memory(uuid, text) to authenticated;

-- ---------------------------------------------------------------------------
-- 3) Clean shared vectors, playbooks, advice & 0-member orphan spaces on `leave`
-- ---------------------------------------------------------------------------
create or replace function private.relationship_action(action text, payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  rid uuid;
  res jsonb;
  remaining_members integer;
begin
  if action in ('invite', 'leave') then
    rid := (payload->>'relationshipId')::uuid;
    if rid is not null and exists (
      select 1 from public.relationships where id = rid and is_companion = true
    ) then
      raise exception 'FORBIDDEN';
    end if;
  end if;

  res := private.relationship_action_before_companion(action, payload);

  if action = 'leave' and rid is not null then
    -- Immediately purge shared pgvector embeddings, ACE playbooks, and space advice state.
    if to_regclass('private.openjiuwen_memory_vectors') is not null then
      execute 'delete from private.openjiuwen_memory_vectors where scope_id = $1'
        using 'shared:' || rid::text;
    end if;

    delete from private.ace_advice_playbooks where relationship_id = rid;
    delete from public.relationship_advice where relationship_id = rid;
    delete from public.relationship_advice_settings where relationship_id = rid;
    delete from private.advice_jobs where relationship_id = rid;
    delete from private.advice_source_events where relationship_id = rid;

    -- If zero members remain (solo space before partner joined), delete the empty ghost space cleanly.
    select count(*) into remaining_members
    from public.relationship_members
    where relationship_id = rid;

    if remaining_members = 0 then
      delete from public.agent_messages
      where thread_id in (select id from public.agent_threads where relationship_id = rid);
      delete from public.agent_threads where relationship_id = rid;
      delete from public.private_notes where relationship_id = rid;
      delete from public.wish_card_replies
      where card_id in (select id from public.relationship_wish_cards where relationship_id = rid);
      delete from public.relationship_wish_cards where relationship_id = rid;
      delete from public.negotiations where relationship_id = rid;
      delete from public.relationship_invites where relationship_id = rid;
      delete from private.memory_units where relationship_id = rid;
      delete from private.source_revisions where relationship_id = rid;
      delete from private.advice_source_events where relationship_id = rid;
      delete from public.relationships where id = rid;
    end if;
  end if;

  return res;
end;
$$;

revoke all on function private.relationship_action(text, jsonb) from public, anon;
grant execute on function private.relationship_action(text, jsonb) to authenticated;

-- ---------------------------------------------------------------------------
-- 4) Paginated `list_confirmed_memories_for_vectors(p_limit, p_offset)`
-- ---------------------------------------------------------------------------
drop function if exists public.list_confirmed_memories_for_vectors(integer);

create or replace function public.list_confirmed_memories_for_vectors(
  p_limit integer default 200,
  p_offset integer default 0
)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'scope_type', m.scope_type,
        'owner_id', m.owner_id,
        'relationship_id', m.relationship_id,
        'memory_type', m.memory_type,
        'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end,
        'updated_at', m.updated_at
      )
      order by m.id asc
    ),
    '[]'::jsonb
  )
  from (
    select m.*
    from private.memory_units m
    where m.confirmation_state = 'confirmed'
      and m.lifecycle_state = 'active'
      and private.memory_unit_valid(m.id) is true
      and not exists (
        select 1
        from private.memory_sources ms
        where ms.memory_id = m.id
          and ms.source_table = 'profile_entries'
      )
      and (
        m.owner_id is null
        or not exists (
          select 1 from public.deletion_requests d where d.user_id = m.owner_id
        )
      )
    order by m.id asc
    limit least(greatest(coalesce(p_limit, 200), 1), 500)
    offset greatest(coalesce(p_offset, 0), 0)
  ) m;
$$;

revoke all on function public.list_confirmed_memories_for_vectors(integer, integer) from public, anon, authenticated;
grant execute on function public.list_confirmed_memories_for_vectors(integer, integer) to service_role;

-- ---------------------------------------------------------------------------
-- 5) Complete `execute_account_deletion` cleanup for worker state, playbooks & vectors
-- ---------------------------------------------------------------------------
create or replace function public.execute_account_deletion(p_user uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.lock_ai_state();

  -- Clean user's companion space playbooks & shared vectors before deleting the companion space
  delete from private.ace_advice_playbooks
  where relationship_id in (
    select id from public.relationships where created_by = p_user and is_companion = true
  );

  if to_regclass('private.openjiuwen_memory_vectors') is not null then
    execute 'delete from private.openjiuwen_memory_vectors
             where user_id = $1
                or scope_id = $2
                or scope_id in (
                  select ''shared:'' || id::text
                  from public.relationships
                  where created_by = $3 and is_companion = true
                )'
      using p_user::text, 'personal:' || p_user::text, p_user;
  end if;

  delete from private.user_worker_state where user_id = p_user;
  delete from public.relationships where created_by = p_user and is_companion = true;
  perform private.execute_account_deletion_before_solo(p_user);
end;
$$;

revoke all on function public.execute_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;
