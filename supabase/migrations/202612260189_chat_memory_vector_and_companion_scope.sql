-- 1A + 2A: Personal vector indexing for confirmed chat long-term memories &
-- layered cross-space readability for solo companion-space (is_companion=true)
-- chat memories.
--
-- Privacy & isolation invariants preserved:
-- 1. Chat memories remain strictly `scope_type = 'personal'` and owned by
--    `owner_id`. They enter ONLY the owner's personal vector scope
--    (`personal:{owner_id}`), never any `shared` scope or partner view.
-- 2. Two-person space A (`is_companion = false`) chat memories stay strictly
--    locked to space A — never leaking into solo mode or two-person space B.
-- 3. Solo companion-space (`is_companion = true`) chat memories are readable
--    and forgettable by their own owner across all active spaces where that
--    owner chats with their private assistant (never visible to any partner).
-- 4. Disabling chat memory (`set_chat_memory_access(..., false)`), forgetting,
--    superseding, or deleting/editing the source message synchronously purges
--    the corresponding vector rows from `private.openjiuwen_memory_vectors`.

begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- 1. Helper: true iff `p_relationship` is an active solo companion space for `p_owner`.
create or replace function private.is_companion_space_member(
  p_owner uuid,
  p_relationship uuid
) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select p_owner is not null
     and p_relationship is not null
     and exists (
       select 1
         from public.relationships r
         join public.relationship_members rm on rm.relationship_id = r.id
        where r.id = p_relationship
          and r.is_companion is true
          and r.status = 'active'
          and rm.user_id = p_owner
     );
$$;

revoke all on function private.is_companion_space_member(uuid, uuid)
  from public, anon, authenticated, service_role;

-- 2. Layered 2A authorization for personal chat memories.
create or replace function private.chat_memory_allowed(
  p_memory uuid,
  p_owner uuid,
  p_relationship uuid
) returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
      from private.memory_units m
      join private.memory_sources s
        on s.memory_id = m.id
       and s.source_table = 'agent_messages'
      join private.source_revisions v using (source_table, source_id)
     where m.id = p_memory
       and m.scope_type = 'personal'
       and m.owner_id = p_owner
       and m.context_tag = 'chat'
       and m.lifecycle_state = 'active'
       and m.confirmation_state = 'confirmed'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and (
         (p_relationship is not null and m.relationship_id = p_relationship)
         or private.is_companion_space_member(p_owner, m.relationship_id)
       )
       and v.owner_id = p_owner
       and v.relationship_id = m.relationship_id
       and v.revision = s.source_version
       and not v.deleted
       and s.source_authorization = private.chat_source_authorization(s.source_id)
  );
$$;

revoke all on function private.chat_memory_allowed(uuid, uuid, uuid)
  from public, anon, authenticated, service_role;

-- 3. 1A vector sync queue: admit confirmed active chat memories (keep profile_entries excluded).
create or replace function private.enqueue_vector_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.lifecycle_state = 'active'
     and new.confirmation_state = 'confirmed'
     and not exists (
       select 1
         from private.memory_sources
        where memory_id = new.id
          and source_table = 'profile_entries'
     )
  then
    insert into private.vector_changes(memory_id, route_id)
    values (new.id, coalesce(new.owner_id, new.relationship_id))
    on conflict (memory_id) do update
       set ticket = gen_random_uuid(),
           available_at = clock_timestamp(),
           route_id = excluded.route_id;
  else
    delete from private.vector_changes where memory_id = new.id;
  end if;
  return null;
end $$;

revoke all on function private.enqueue_vector_change()
  from public, anon, authenticated, service_role;

-- 4. 1A revocation safety: deleting/editing an agent_message synchronously prunes vectors.
create or replace function private.revoke_changed_chat_memory()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  vec_reg regclass := to_regclass('private.openjiuwen_memory_vectors');
  mids uuid[];
begin
  update private.source_revisions
     set revision = revision + 1,
         deleted = true,
         changed_at = clock_timestamp()
   where source_table = 'agent_messages'
     and source_id = old.id
     and not deleted;

  if found then
    select array_agg(distinct s.memory_id)
      into mids
      from private.memory_sources s
     where s.source_table = 'agent_messages'
       and s.source_id = old.id;

    if mids is not null and vec_reg is not null then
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

    if mids is not null then
      delete from private.vector_changes where memory_id = any(mids);
    end if;
  end if;

  return null;
end $$;

revoke all on function private.revoke_changed_chat_memory()
  from public, anon, authenticated, service_role;

-- 5. 1A vector worker claim RPC: allow agent_messages memories validated by valid_vector_roots.
create or replace function public.claim_vector_changes(
  p_user uuid default null::uuid,
  p_limit integer default 32
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  result jsonb;
  cutoff timestamptz := clock_timestamp();
  routes uuid[];
begin
  if p_user is not null then
    routes := array(
      select p_user
      union all
      select rm.relationship_id
        from public.relationship_members rm
        join public.relationships r on r.id = rm.relationship_id
       where rm.user_id = p_user and r.status = 'active'
    );
  end if;
  with global_due as (
    select v.memory_id from private.vector_changes v
     where p_user is null and v.available_at <= cutoff
     order by v.available_at, v.memory_id
     limit greatest(1, least(p_limit, 64)) for update of v skip locked
  ), scoped_due as (
    select v.memory_id from private.vector_changes v
     where p_user is not null and v.available_at <= cutoff
       and v.route_id = any(routes)
       and exists(
         select from private.memory_units m where m.id = v.memory_id and (
           (m.scope_type = 'personal' and m.owner_id = p_user) or
           (m.scope_type = 'shared' and exists(
             select from public.relationship_members rm
             join public.relationships r on r.id = rm.relationship_id
             where rm.user_id = p_user and rm.relationship_id = m.relationship_id and r.status = 'active'
           ))
         )
         offset 0
       )
     order by v.available_at, v.memory_id
     limit greatest(1, least(p_limit, 64)) for update of v skip locked
  ), due as (
    select memory_id from global_due union all select memory_id from scoped_due
  ), taken as (
    update private.vector_changes v
       set available_at = clock_timestamp() + interval '5 minutes',
           ticket = gen_random_uuid()
      from due
     where v.memory_id = due.memory_id
     returning v.memory_id, v.ticket
  ), candidates as materialized (
    select m.* from taken v cross join lateral (
      select * from private.memory_units u where u.id = v.memory_id offset 0
    ) m
  ), eligible as materialized (
    select m.* from candidates m
     where m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and not exists(
         select 1
           from private.memory_sources s
          where s.memory_id = m.id
            and s.source_table = 'profile_entries'
       )
       and not exists(select 1 from public.deletion_requests d where d.user_id = m.owner_id)
  ), valid as materialized (
    select m.* from eligible m
    join private.valid_vector_roots(array(select id from eligible)) ok(id) on ok.id = m.id
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', v.memory_id,
    'ticket', v.ticket,
    'version', m.version,
    'owner_id', m.owner_id,
    'relationship_id', m.relationship_id,
    'scope_type', m.scope_type,
    'memory_type', m.memory_type,
    'context_tag', m.context_tag,
    'updated_at', m.updated_at,
    'event_at', m.event_at,
    'valid_from', m.valid_from,
    'valid_until', m.valid_until,
    'source_occurred_at', m.source_occurred_at,
    'supersedes_id', m.supersedes_id,
    'memory_tier', m.memory_tier,
    'importance_category', m.importance_category,
    'content', case when m.scope_type = 'shared' then private.format_validated_shared_memory(m::private.memory_units) else m.content end
  )), '[]')
    into result
    from taken v
    left join valid m on m.id = v.memory_id;
  return result;
end $$;

revoke all on function public.claim_vector_changes(uuid, integer)
  from public, anon, authenticated;
grant execute on function public.claim_vector_changes(uuid, integer)
  to service_role;

-- 6. 1A full ledger vector page RPC: allow agent_messages memories validated by memory_unit_valid.
create or replace function public.vector_ledger_page(
  p_limit integer default 200,
  p_after uuid default null::uuid,
  p_user uuid default null::uuid
) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'version', m.version,
        'scope_type', m.scope_type,
        'owner_id', m.owner_id,
        'relationship_id', m.relationship_id,
        'memory_type', m.memory_type,
        'context_tag', m.context_tag,
        'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end,
        'updated_at', m.updated_at,
        'event_at', m.event_at,
        'valid_from', m.valid_from,
        'valid_until', m.valid_until,
        'source_occurred_at', m.source_occurred_at,
        'supersedes_id', m.supersedes_id,
        'memory_tier', m.memory_tier,
        'importance_category', m.importance_category
      )
      order by m.id asc
    ),
    '[]'::jsonb
  )
  from (
    select m.*
      from private.memory_units m
     where (p_after is null or m.id > p_after)
       and m.confirmation_state = 'confirmed'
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
       and (
         p_user is null
         or (m.scope_type = 'personal' and m.owner_id = p_user)
         or (
           m.scope_type = 'shared'
           and exists (
             select 1
               from public.relationship_members rm
               join public.relationships r on r.id = rm.relationship_id
              where rm.relationship_id = m.relationship_id
                and rm.user_id = p_user
                and r.status = 'active'
           )
         )
       )
     order by m.id asc
     limit least(greatest(coalesce(p_limit, 200), 1), 500)
  ) m;
$$;

revoke all on function public.vector_ledger_page(integer, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.vector_ledger_page(integer, uuid, uuid)
  to service_role;

-- 7. 1A vector version revalidation RPC: allow agent_messages memories validated by valid_vector_roots.
create or replace function public.verify_confirmed_memory_versions(p_items jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare valid_ids jsonb;
begin
  perform pg_catalog.pg_advisory_xact_lock_shared(1429627981, 0);
  with candidates as materialized (
    select distinct m.id
      from jsonb_to_recordset(coalesce(p_items, '[]'::jsonb)) as req(id uuid, version bigint)
      join private.memory_units m
        on m.id = req.id
       and (req.version is null or m.version = req.version)
     where m.confirmation_state = 'confirmed'
       and m.lifecycle_state = 'active'
       and not exists (
         select 1
           from private.memory_sources s
          where s.memory_id = m.id
            and s.source_table = 'profile_entries'
       )
       and not exists (select 1 from public.deletion_requests d where d.user_id = m.owner_id)
  )
  select coalesce(jsonb_agg(v.id::text order by v.id::text), '[]'::jsonb)
    into valid_ids
    from private.valid_vector_roots(array(select id from candidates)) v(id);
  return valid_ids;
end $$;

revoke all on function public.verify_confirmed_memory_versions(jsonb)
  from public, anon, authenticated;
grant execute on function public.verify_confirmed_memory_versions(jsonb)
  to service_role;

-- 8. 2A begin_chat_request: snapshot both current-space and solo companion-space chat memories.
create or replace function public.begin_chat_request(
  p_request uuid,
  p_relationship uuid,
  p_thread uuid,
  p_message text,
  p_context jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
set plan_cache_mode to 'force_generic_plan'
as $$
declare
  uid uuid := auth.uid();
  r private.chat_requests;
  memory jsonb;
  refs jsonb;
  scope_id uuid;
  sid uuid;
  grant_version bigint;
  chat_refs jsonb;
  until_at timestamptz := clock_timestamp() + interval '2 minutes';
begin
  perform private.lock_chat_owner(uid);
  if uid is null or p_request is null or p_message is null or length(btrim(p_message)) not between 1 and 2000
    or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id = uid)
  then
    raise exception 'FORBIDDEN';
  end if;
  select * into r from private.chat_requests where owner_id = uid and request_id = p_request;
  if found then
    if r.relationship_id <> p_relationship or (r.input_hash is not null and
      (r.input_thread is distinct from p_thread or r.input_hash <> private.chat_input_hash(p_relationship, p_thread, p_message)))
    then
      raise exception 'REQUEST_MISMATCH';
    end if;
    return public.chat_request_status(p_request, p_relationship) || jsonb_build_object('claimed', false);
  end if;
  if p_thread is not null then
    for r in select * from private.chat_requests where owner_id = uid and relationship_id = p_relationship
      and input_thread = p_thread and status = 'running' and lease_until > clock_timestamp()
    loop
      begin
        perform private.checked_chat_input(uid, r.request_id, r.token);
      exception when raise_exception then
        if sqlerrm not in ('STALE_CONTEXT', 'FORBIDDEN') then raise; end if;
        update private.chat_requests set status = 'cancelled', token = null, error_code = 'STALE_CONTEXT'
          where owner_id = uid and request_id = r.request_id and status = 'running';
        continue;
      end;
      insert into private.chat_requests(owner_id, request_id, relationship_id, input_thread, input_hash,
        status, mode, lease_until, error_code)
      values(uid, p_request, p_relationship, p_thread, private.chat_input_hash(p_relationship, p_thread, p_message),
        'failed', 'stream', clock_timestamp(), 'THREAD_BUSY');
      return private.chat_request_result(uid, p_request) || jsonb_build_object('claimed', false);
    end loop;
  end if;
  if p_context is not null and (p_context->'history') is distinct from 'true'::jsonb then
    if p_thread is not null and not exists(select from public.agent_threads where id = p_thread
      and owner_id = uid and relationship_id = p_relationship)
    then
      raise exception 'FORBIDDEN';
    end if;
    sid := private.snapshot_chat_history(uid, p_relationship, null, false);
    update private.chat_input_snapshots set thread_id = p_thread where id = sid;
  else
    sid := private.snapshot_chat_history(uid, p_relationship, p_thread,
      p_message ~* '((整个|全部|所有|完整|整段|所有的|全部的)(聊天|对话|记录|历史|谈话|过程|会话)|从头(到尾|回顾|总结|梳理|说起)|最开始|最早|最初|一直以来|(entire|whole) (thread|conversation|chat|history)|from the (start|beginning))');
  end if;
  if p_context is not null then
    refs := private.scoped_chat_refs(uid, p_relationship, p_context);
    if jsonb_array_length(refs) > 0 then
      insert into private.memory_context_snapshots(owner_id, relationship_id, scene, items, expires_at)
        values(uid, p_relationship, 'personal_chat', refs, until_at) returning id into scope_id;
    end if;
    memory := jsonb_build_object('snapshot_id', scope_id, 'memories', refs);
  else
    if exists(select from private.memory_units m where m.owner_id = uid and m.scope_type = 'personal'
        and m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active')
      or exists(select from private.memory_units m where m.relationship_id = p_relationship and m.scope_type = 'shared'
        and m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active')
    then
      memory := private.capture_personal_memory(uid, p_relationship, 'personal_chat', until_at);
    else
      memory := jsonb_build_object('snapshot_id', null, 'memories', '[]'::jsonb);
    end if;
  end if;
  -- Lazily initialize default-on chat memory setting for fresh accounts before
  -- snapshotting grant_version; explicit opt-outs (enabled = false) are respected.
  if p_context is null or p_context->'personal' = 'true'::jsonb then
    insert into private.chat_memory_settings(owner_id, enabled, version, enabled_at)
    values (uid, true, 1, clock_timestamp())
    on conflict (owner_id) do nothing;
    select version into grant_version from private.chat_memory_settings where owner_id = uid and enabled;
  end if;
  if grant_version is not null then
    select jsonb_agg(jsonb_build_object('id', c.id, 'version', c.version) order by c.updated_at desc, c.id)
    into chat_refs from (
      select m.id, m.version, m.updated_at from private.memory_units m
      cross join lateral (
        select 1 where private.chat_memory_allowed(m.id, uid, p_relationship)
          and private.memory_unit_valid(m.id) offset 0
      ) allowed
      where m.owner_id = uid
        and m.scope_type = 'personal'
        and m.context_tag = 'chat'
        and m.confirmation_state = 'confirmed'
        and m.lifecycle_state = 'active'
        and (
          m.relationship_id = p_relationship
          or private.is_companion_space_member(uid, m.relationship_id)
        )
      order by m.updated_at desc, m.id limit 32
    ) c;
    if chat_refs is not null then
      scope_id := (memory->>'snapshot_id')::uuid;
      if scope_id is null then
        insert into private.memory_context_snapshots(owner_id, relationship_id, scene, items, expires_at)
          values(uid, p_relationship, 'personal_chat', chat_refs, until_at) returning id into scope_id;
        memory := jsonb_build_object('snapshot_id', scope_id, 'memories', chat_refs);
      else
        update private.memory_context_snapshots set items = items || chat_refs where id = scope_id;
      end if;
    end if;
  end if;
  update private.chat_input_snapshots set
    chat_memory_version = grant_version,
    memory_snapshot = (memory->>'snapshot_id')::uuid,
    expires_at = until_at,
    allow_personal_recall = p_context is null or coalesce(p_context->'personal' = 'true'::jsonb, false),
    allow_shared_recall = p_context is null or coalesce(p_context->'shared' = 'true'::jsonb, false)
  where id = sid;
  insert into private.chat_requests(owner_id, request_id, relationship_id, input_thread, input_hash, mode, token, lease_until, snapshot_id)
  values(uid, p_request, p_relationship, p_thread, private.chat_input_hash(p_relationship, p_thread, p_message),
    'stream', gen_random_uuid(), until_at, sid)
  returning * into r;
  return jsonb_build_object('status', 'running', 'claimed', true, 'mode', r.mode, 'token', r.token);
end $$;

revoke all on function public.begin_chat_request(uuid, uuid, uuid, text, jsonb)
  from public, anon, service_role;
grant execute on function public.begin_chat_request(uuid, uuid, uuid, text, jsonb)
  to authenticated;

-- 9. 2A chat_request_context: annotate companion-space chat memories with `companion_global`.
create or replace function public.chat_request_context(
  p_owner uuid,
  p_request uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
set plan_cache_mode to 'force_generic_plan'
as $$
declare
  r private.chat_requests;
  s private.chat_input_snapshots;
  history jsonb;
  memories jsonb;
begin
  s := private.checked_chat_input(p_owner, p_request, p_token);
  if s.chat_memory_version is not null and not exists(
    select from private.chat_memory_settings
     where owner_id = p_owner and enabled and version = s.chat_memory_version
  ) then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into strict r
    from private.chat_requests
   where owner_id = p_owner and request_id = p_request;
  select coalesce(jsonb_agg(case when id = any(s.digest_ids)
      then jsonb_build_object('role', role, 'content', private.chat_history_excerpt(content), 'earlier', true)
      else jsonb_build_object('role', role, 'content', content) end order by created_at, id), '[]') into history
    from public.agent_messages
   where id = any(s.history_ids)
     and owner_id = p_owner
     and relationship_id = r.relationship_id
     and thread_id = s.thread_id;
  memories := '[]';
  if s.memory_snapshot is not null then
    select coalesce(jsonb_agg(private.with_chat_links(jsonb_build_object(
      'id', m.id,
      'version', m.version,
      'updated_at', m.updated_at,
      'event_at', m.event_at,
      'valid_from', m.valid_from,
      'valid_until', m.valid_until,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'summary_l0', m.summary_l0,
      'summary_l1', m.summary_l1,
      'scope_type', m.scope_type,
      'owner_id', m.owner_id,
      'relationship_id', m.relationship_id,
      'companion_global', (
        m.scope_type = 'personal'
        and m.context_tag = 'chat'
        and private.is_companion_space_member(p_owner, m.relationship_id)
      ),
      'field', coalesce(e.field, case when m.scope_type = 'shared' then 'shared'
        when m.context_tag = 'chat' and s.chat_memory_version is not null
          and private.chat_memory_allowed(m.id, p_owner, s.relationship_id) then 'chat'
        else 'inferred' end),
      'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end
    ))), '[]') into memories
      from private.memory_context_snapshots snap
      cross join jsonb_array_elements(snap.items) x
      join private.memory_units m on m.id = (x->>'id')::uuid
      left join private.memory_sources ms on ms.memory_id = m.id and ms.source_table = 'profile_entries'
      left join private.profile_entries e on e.id = ms.source_id
     where snap.id = s.memory_snapshot and snap.owner_id = p_owner;
  end if;
  return jsonb_build_object(
    'history', history,
    'expanded_history', s.expanded_history,
    'chat_memory_version', s.chat_memory_version,
    'confirmed_memories', memories,
    'mode', r.mode
  );
end $$;

revoke all on function public.chat_request_context(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.chat_request_context(uuid, uuid, uuid)
  to service_role;

-- 10. 1A + 2A extend_chat_recall: admit companion-space chat memories in vector/older expansion.
create or replace function public.extend_chat_recall(
  p_owner uuid,
  p_relationship uuid,
  p_request uuid,
  p_token uuid,
  p_candidates jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  s private.chat_input_snapshots;
  m private.memory_units;
  prior jsonb;
  additions jsonb := '[]';
  result jsonb := '[]';
  personal_enabled boolean;
  chat_enabled boolean := false;
  shared_enabled boolean;
  seen_personal int := 0;
  seen_shared int := 0;
  kept_personal int := 0;
  kept_shared int := 0;
  body text;
  ref jsonb;
begin
  if p_owner is null or (p_request is null) <> (p_token is null)
     or (p_request is not null and p_relationship is null)
  then
    raise exception 'FORBIDDEN';
  end if;
  if jsonb_typeof(p_candidates) is distinct from 'array' or jsonb_array_length(p_candidates) > 24 then
    raise exception 'INVALID_INPUT';
  end if;

  if p_request is null then
    perform private.lock_chat_owner(p_owner);
    if exists (select from public.deletion_requests where user_id = p_owner) then
      raise exception 'FORBIDDEN';
    end if;
    if p_relationship is null then
      if not exists (select from auth.users where id = p_owner) then
        raise exception 'FORBIDDEN';
      end if;
    elsif not exists (
      select from public.relationships r
      join public.relationship_members rm on rm.relationship_id = r.id
      where r.id = p_relationship and r.status = 'active' and rm.user_id = p_owner
    ) then
      raise exception 'FORBIDDEN';
    end if;
    chat_enabled := exists (
      select from private.chat_memory_settings g
       where g.owner_id = p_owner and g.enabled
    );
  else
    s := private.checked_chat_input(p_owner, p_request, p_token);
    if s.relationship_id is distinct from p_relationship or s.owner_id is distinct from p_owner then
      raise exception 'FORBIDDEN';
    end if;
    if s.memory_snapshot is null then
      return result;
    end if;
    select items into prior
      from private.memory_context_snapshots
     where id = s.memory_snapshot
       and owner_id = p_owner
       and relationship_id = p_relationship
       and scene = 'personal_chat'
       and expires_at > clock_timestamp()
       for update;
    if not found then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  personal_enabled := exists (
    select from private.memory_consents c
     where c.owner_id = p_owner
       and c.relationship_id is null
       and c.purpose = 'source_memory'
       and c.enabled
  );
  shared_enabled := p_relationship is not null and (
    select count(*) = 2
      from private.memory_consents c
      join private.membership_epochs e on e.relationship_id = c.relationship_id and e.epoch = c.membership_epoch
      join public.relationship_members rm on rm.relationship_id = c.relationship_id and rm.user_id = c.owner_id
     where c.relationship_id = p_relationship
       and c.purpose = 'space_memory'
       and c.enabled
       and not exists (select from public.deletion_requests d where d.user_id = c.owner_id)
  );

  if p_request is not null then
    personal_enabled := personal_enabled and s.allow_personal_recall;
    chat_enabled := s.allow_personal_recall and s.chat_memory_version is not null and exists(
      select from private.chat_memory_settings
       where owner_id = p_owner and enabled and version = s.chat_memory_version
    );
    shared_enabled := shared_enabled and s.allow_shared_recall;
  end if;

  for m in
    with hints as materialized (
      select (x->>'id')::uuid as id, (x->>'version')::bigint as ver, min(ord) as pos
        from jsonb_array_elements(p_candidates) with ordinality h(x, ord)
       group by 1, 2
    )
    select u.*
      from hints h
      join private.memory_units u on u.id = h.id and u.version = h.ver
     where u.confirmation_state = 'confirmed'
       and u.lifecycle_state = 'active'
       and u.content is not null
       and (p_request is null or (u.created_at <= s.created_at and u.updated_at <= s.created_at))
       and (
         (u.scope_type = 'personal'
          and (personal_enabled or (chat_enabled and u.context_tag = 'chat'))
          and u.owner_id = p_owner
          and (
            u.relationship_id is null
            or (p_relationship is not null and u.relationship_id = p_relationship)
            or (chat_enabled and u.context_tag = 'chat' and private.is_companion_space_member(p_owner, u.relationship_id))
          ))
         or (u.scope_type = 'shared' and shared_enabled and p_relationship is not null and u.relationship_id = p_relationship)
       )
     order by h.pos
  loop
    if m.scope_type = 'personal' then
      seen_personal := seen_personal + 1;
      continue when seen_personal > 12 or kept_personal >= 6;
    else
      seen_shared := seen_shared + 1;
      continue when seen_shared > 12 or kept_shared >= 6;
    end if;
    ref := jsonb_build_object('id', m.id, 'version', m.version);
    if p_request is not null and not prior @> jsonb_build_array(ref)
       and jsonb_array_length(prior) + jsonb_array_length(additions) >= (case when chat_enabled then 149 else 117 end) then
      continue;
    end if;

    continue when exists (select from private.memory_sources ms where ms.memory_id = m.id and ms.source_table = 'profile_entries');
    continue when private.memory_unit_valid(m.id) is not true;
    continue when m.valid_until is not null and m.valid_until <= clock_timestamp();
    if m.scope_type = 'personal' then
      if m.context_tag = 'chat' and exists(
        select from private.memory_sources where memory_id = m.id and source_table = 'agent_messages'
      ) then
        continue when chat_enabled is not true
          or private.chat_memory_allowed(m.id, p_owner, p_relationship) is not true;
      else
        continue when personal_enabled is not true
          or private.portrait_in_scope(m.id, p_owner, p_relationship, 'personal_chat') is not true;
      end if;
      body := m.content;
      kept_personal := kept_personal + 1;
    else
      body := private.format_validated_shared_memory(m);
      continue when body is null;
      kept_shared := kept_shared + 1;
    end if;
    if p_request is not null and not prior @> jsonb_build_array(ref) then
      additions := additions || jsonb_build_array(ref);
    end if;
    result := result || jsonb_build_array(private.with_chat_links(jsonb_build_object(
      'id', m.id,
      'version', m.version,
      'updated_at', m.updated_at,
      'event_at', m.event_at,
      'valid_from', m.valid_from,
      'valid_until', m.valid_until,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'summary_l0', m.summary_l0,
      'summary_l1', m.summary_l1,
      'scope_type', m.scope_type,
      'owner_id', m.owner_id,
      'relationship_id', m.relationship_id,
      'companion_global', (
        m.scope_type = 'personal'
        and m.context_tag = 'chat'
        and private.is_companion_space_member(p_owner, m.relationship_id)
      ),
      'content', body,
      'field', case when m.scope_type = 'shared' then 'shared'
          when chat_enabled and m.context_tag = 'chat'
            and private.chat_memory_allowed(m.id, p_owner, p_relationship) then 'chat'
          else 'inferred' end
    )));
  end loop;

  if p_request is not null and additions <> '[]'::jsonb then
    update private.memory_context_snapshots
       set items = prior || additions
     where id = s.memory_snapshot
       and owner_id = p_owner
       and relationship_id = p_relationship
       and items = prior
       and expires_at > clock_timestamp();
    if not found then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;
  return result;
end $$;

revoke all on function public.extend_chat_recall(uuid, uuid, uuid, uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.extend_chat_recall(uuid, uuid, uuid, uuid, jsonb)
  to service_role;

-- 11. 2A find_chat_memory: allow finding older companion-space chat memories from any space.
create or replace function public.find_chat_memory(
  p_owner uuid,
  p_relationship uuid,
  p_request uuid,
  p_token uuid,
  p_terms text[]
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  s private.chat_input_snapshots;
  prior jsonb;
  hints jsonb;
  chat_ok boolean := false;
  personal_ok boolean := false;
begin
  s := private.checked_chat_input(p_owner, p_request, p_token);
  if p_owner is distinct from s.owner_id or p_relationship is distinct from s.relationship_id then
    raise exception 'FORBIDDEN';
  end if;
  if p_terms is null
     or array_ndims(p_terms) is distinct from 1
     or cardinality(p_terms) not between 1 and 5
     or exists (
       select from unnest(p_terms) t
        where t is null or length(btrim(t)) not between 2 and 64 or t !~ '[^[:space:]]'
     )
  then
    raise exception 'INVALID_INPUT';
  end if;
  if not s.allow_personal_recall or s.memory_snapshot is null then
    return '[]'::jsonb;
  end if;
  if s.chat_memory_version is not null then
    if not exists (
      select from private.chat_memory_settings g
       where g.owner_id = p_owner
         and g.enabled
         and g.version = s.chat_memory_version
    ) then
      raise exception 'STALE_CONTEXT';
    end if;
    chat_ok := true;
  end if;
  personal_ok := exists (
    select from private.memory_consents c
     where c.owner_id = p_owner
       and c.relationship_id is null
       and c.purpose = 'source_memory'
       and c.enabled
  );
  if not chat_ok and not personal_ok then
    return '[]'::jsonb;
  end if;
  select items into prior
    from private.memory_context_snapshots
   where id = s.memory_snapshot
     and owner_id = p_owner
     and relationship_id = p_relationship
     and scene = 'personal_chat'
     and expires_at > clock_timestamp();
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  with terms as materialized (
    select lower(btrim(term)) keyword,
           min(pos) pos,
           private.chat_fingerprint(p_owner, p_relationship, lower(btrim(term))) key
      from unnest(p_terms) with ordinality t(term, pos)
     group by 1
  ), seen as materialized (
    select (x->>'id')::uuid id
      from jsonb_array_elements(prior) x
  ), matches as (
    select m.id, m.version, m.updated_at, h.first_match, h.hits
      from private.memory_units m
      left join private.chat_memory_links l
        on l.memory_id = m.id
       and l.memory_version = m.version
     cross join lateral (
       select min(pos) first_match, count(*) hits
         from terms
        where strpos(lower(m.content), keyword) > 0
           or (
             m.context_tag = 'chat'
             and l.subject_key = terms.key
             and private.chat_link_valid(l, p_owner, p_relationship)
           )
     ) h
     where m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state = 'confirmed'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and m.created_at <= s.created_at
       and m.updated_at <= s.created_at
       and (
         (chat_ok and m.context_tag = 'chat' and (
           m.relationship_id = p_relationship
           or private.is_companion_space_member(p_owner, m.relationship_id)
         ))
         or (
           personal_ok
           and m.context_tag is distinct from 'chat'
           and (m.relationship_id is null or m.relationship_id = p_relationship)
           and not exists (
             select from private.memory_sources ms
              where ms.memory_id = m.id
                and ms.source_table in ('profile_entries', 'agent_messages')
           )
         )
       )
       and h.hits > 0
       and not exists (select from seen where seen.id = m.id)
     order by h.first_match, h.hits desc, m.updated_at desc, m.id
     limit 12
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object('id', id, 'version', version)
      order by first_match, hits desc, updated_at desc, id
    ),
    '[]'
  ) into hints
    from matches;

  if hints = '[]'::jsonb then
    return hints;
  end if;
  return public.extend_chat_recall(p_owner, p_relationship, p_request, p_token, hints);
end $$;

revoke all on function public.find_chat_memory(uuid, uuid, uuid, uuid, text[])
  from public, anon, authenticated;
grant execute on function public.find_chat_memory(uuid, uuid, uuid, uuid, text[])
  to service_role;

-- 12. 1A + 2A apply_chat_memory: allow forgetting own companion-space chat memory from any space
--     (keep `update` scoped to current space), and enqueue vector cleanup for forgotten chat memories.
create or replace function private.apply_chat_memory(
  s private.chat_input_snapshots,
  p_message text,
  p_action jsonb
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  op text := p_action->>'op';
  horizon text := 'long_term';
  raw_body jsonb;
  body text;
  target uuid;
  prior_version bigint;
  matching uuid;
  link private.chat_memory_links;
  raw_targets jsonb;
  elem jsonb;
  elem_id uuid;
  elem_ver bigint;
  forget_ids uuid[] := '{}';
  forget_versions bigint[] := '{}';
  ordered_target record;
  m private.memory_units;
  is_chat_source boolean;
begin
  if jsonb_typeof(p_action) is distinct from 'object'
     or op is null
     or op not in ('remember', 'update', 'forget', 'forget_batch')
     or p_action - array['op', 'content', 'quote', 'target', 'version', 'targets', 'grantVersion', 'subject', 'horizon'] <> '{}'::jsonb
  then
    raise exception 'INVALID_INPUT';
  end if;

  if p_action ? 'horizon' then
    if op <> 'remember' then
      raise exception 'INVALID_INPUT';
    end if;
    if jsonb_typeof(p_action->'horizon') <> 'null' then
      if jsonb_typeof(p_action->'horizon') is distinct from 'string'
         or p_action->>'horizon' not in ('long_term', 'recent')
      then
        raise exception 'INVALID_INPUT';
      end if;
      horizon := p_action->>'horizon';
    end if;
  end if;

  if not s.allow_personal_recall or s.result_user is null then
    raise exception 'STALE_CONTEXT';
  end if;

  if op in ('remember', 'update') then
    if s.chat_memory_version is null
       or not exists (
         select from private.chat_memory_settings g
          where g.owner_id = s.owner_id
            and g.enabled
            and g.version = s.chat_memory_version
       )
       or p_action->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
    then
      raise exception 'STALE_CONTEXT';
    end if;
  else
    if s.chat_memory_version is not null then
      if not exists (
           select from private.chat_memory_settings g
            where g.owner_id = s.owner_id
              and g.enabled
              and g.version = s.chat_memory_version
         )
         or p_action->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
      then
        raise exception 'STALE_CONTEXT';
      end if;
    elsif p_action ? 'grantVersion' and jsonb_typeof(p_action->'grantVersion') <> 'null' then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  if p_action ? 'content' and p_action ? 'quote' then
    raise exception 'INVALID_INPUT';
  end if;
  raw_body := case when p_action ? 'content' then p_action->'content' else p_action->'quote' end;

  if op in ('forget', 'forget_batch') then
    if raw_body is not null and jsonb_typeof(raw_body) <> 'null' then
      if jsonb_typeof(raw_body) is distinct from 'string' then
        raise exception 'INVALID_INPUT';
      end if;
      body := btrim(raw_body #>> '{}');
      if length(body) not between 1 and 300
         or body !~ '[^[:space:]]'
         or body ~ '[[:cntrl:]]'
      then
        raise exception 'INVALID_INPUT';
      end if;
    end if;
    if p_action ? 'subject' then
      raise exception 'INVALID_INPUT';
    end if;
  else
    if raw_body is null or jsonb_typeof(raw_body) is distinct from 'string' then
      raise exception 'INVALID_INPUT';
    end if;
    body := btrim(raw_body #>> '{}');
    if length(body) not between 2 and 300
       or body !~ '[^[:space:]]'
       or body ~ '[[:cntrl:]]'
    then
      raise exception 'INVALID_INPUT';
    end if;
  end if;

  if op = 'remember' then
    if p_action->>'target' is not null
       or p_action->>'version' is not null
       or (p_action ? 'targets' and jsonb_typeof(p_action->'targets') <> 'null')
       or p_action ? 'subject'
    then
      raise exception 'INVALID_INPUT';
    end if;
  elsif op = 'update' then
    if (p_action ? 'targets' and jsonb_typeof(p_action->'targets') <> 'null')
       or jsonb_typeof(p_action->'target') is distinct from 'string'
       or jsonb_typeof(p_action->'version') is distinct from 'number'
       or p_action->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       or p_action->>'version' !~ '^[1-9][0-9]{0,17}$'
    then
      raise exception 'INVALID_INPUT';
    end if;
    target := (p_action->>'target')::uuid;
    prior_version := (p_action->>'version')::bigint;
    if not exists (
         select from private.memory_context_snapshots snap
          where snap.id = s.memory_snapshot
            and snap.scene = 'personal_chat'
            and snap.owner_id = s.owner_id
            and snap.relationship_id = s.relationship_id
            and snap.expires_at > clock_timestamp()
            and snap.items @> jsonb_build_array(jsonb_build_object('id', target, 'version', prior_version))
       )
       or not exists (
         select from private.memory_units u
          where u.id = target
            and u.version = prior_version
            and u.context_tag = 'chat'
            and u.owner_id = s.owner_id
            and u.relationship_id = s.relationship_id
            and u.scope_type = 'personal'
            and u.lifecycle_state = 'active'
            and u.confirmation_state = 'confirmed'
            and private.chat_memory_allowed(u.id, s.owner_id, s.relationship_id)
            and private.memory_unit_valid(u.id)
       )
    then
      raise exception 'STALE_CONTEXT';
    end if;
    link := private.prepare_chat_link(s.owner_id, s.relationship_id, target, prior_version, p_action);
  elsif op = 'forget' then
    if (p_action ? 'targets' and jsonb_typeof(p_action->'targets') <> 'null')
       or jsonb_typeof(p_action->'target') is distinct from 'string'
       or jsonb_typeof(p_action->'version') is distinct from 'number'
       or p_action->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       or p_action->>'version' !~ '^[1-9][0-9]{0,17}$'
    then
      raise exception 'INVALID_INPUT';
    end if;
    target := (p_action->>'target')::uuid;
    prior_version := (p_action->>'version')::bigint;
    forget_ids := array[target];
    forget_versions := array[prior_version];
  else
    if p_action->>'target' is not null or p_action->>'version' is not null then
      raise exception 'INVALID_INPUT';
    end if;
    raw_targets := p_action->'targets';
    if raw_targets is null
       or jsonb_typeof(raw_targets) is distinct from 'array'
       or jsonb_array_length(raw_targets) not between 1 and 6
    then
      raise exception 'INVALID_INPUT';
    end if;
    for elem in select * from jsonb_array_elements(raw_targets) loop
      if jsonb_typeof(elem) is distinct from 'object'
         or elem - array['id', 'version'] <> '{}'::jsonb
         or jsonb_typeof(elem->'id') is distinct from 'string'
         or jsonb_typeof(elem->'version') is distinct from 'number'
         or elem->>'id' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
         or elem->>'version' !~ '^[1-9][0-9]{0,17}$'
      then
        raise exception 'INVALID_INPUT';
      end if;
      elem_id := (elem->>'id')::uuid;
      elem_ver := (elem->>'version')::bigint;
      if elem_id = any(forget_ids) then
        raise exception 'INVALID_INPUT';
      end if;
      forget_ids := array_append(forget_ids, elem_id);
      forget_versions := array_append(forget_versions, elem_ver);
    end loop;
  end if;

  if op in ('forget', 'forget_batch') then
    if s.memory_snapshot is null then
      raise exception 'STALE_CONTEXT';
    end if;

    for ordered_target in
      select t.id as tgt_id, t.ver as tgt_ver
        from unnest(forget_ids, forget_versions) as t(id, ver)
       order by t.id
    loop
      if not exists (
           select from private.memory_context_snapshots snap
            where snap.id = s.memory_snapshot
              and snap.scene = 'personal_chat'
              and snap.owner_id = s.owner_id
              and snap.relationship_id = s.relationship_id
              and snap.expires_at > clock_timestamp()
              and snap.items @> jsonb_build_array(
                jsonb_build_object('id', ordered_target.tgt_id, 'version', ordered_target.tgt_ver)
              )
         )
      then
        raise exception 'STALE_CONTEXT';
      end if;

      select * into m
        from private.memory_units u
       where u.id = ordered_target.tgt_id
         for update;

      if not found
         or m.version is distinct from ordered_target.tgt_ver
         or m.owner_id is distinct from s.owner_id
         or m.scope_type <> 'personal'
         or m.lifecycle_state <> 'active'
         or m.confirmation_state <> 'confirmed'
         or (
           m.relationship_id is not null
           and m.relationship_id is distinct from s.relationship_id
           and not (
             m.context_tag = 'chat'
             and private.is_companion_space_member(s.owner_id, m.relationship_id)
           )
         )
         or exists (
           select from private.memory_sources ms
            where ms.memory_id = m.id
              and ms.source_table = 'profile_entries'
         )
         or private.memory_unit_valid(m.id) is not true
      then
        raise exception 'STALE_CONTEXT';
      end if;

      is_chat_source := (m.context_tag = 'chat')
        or exists (
          select from private.memory_sources ms
           where ms.memory_id = m.id
             and ms.source_table = 'agent_messages'
        );

      if is_chat_source then
        if s.chat_memory_version is null
           or private.chat_memory_allowed(m.id, s.owner_id, s.relationship_id) is not true
        then
          raise exception 'STALE_CONTEXT';
        end if;
      else
        if private.portrait_in_scope(m.id, s.owner_id, s.relationship_id, 'personal_chat') is not true then
          raise exception 'STALE_CONTEXT';
        end if;
      end if;
    end loop;

    for ordered_target in
      select t.id as tgt_id
        from unnest(forget_ids) as t(id)
       order by t.id
    loop
      select * into strict m
        from private.memory_units u
       where u.id = ordered_target.tgt_id;

      is_chat_source := (m.context_tag = 'chat')
        or exists (
          select from private.memory_sources ms
           where ms.memory_id = m.id
             and ms.source_table = 'agent_messages'
        );

      if is_chat_source then
        with recursive affected(kind, id) as (
          select 'agent_message'::text, ms.source_id
            from private.memory_sources ms
           where ms.memory_id = m.id
             and ms.source_table = 'agent_messages'
          union
          select d.artifact_kind, d.artifact_id
            from private.context_dependencies d
           where d.dependency_kind = 'memory'
             and d.dependency_table = 'memory_units'
             and d.dependency_id = m.id
          union
          select d.artifact_kind, d.artifact_id
            from affected a
            join private.context_dependencies d
              on d.dependency_kind = 'artifact'
             and d.dependency_table = a.kind
             and d.dependency_id = a.id
        )
        update private.context_artifacts c
           set context_allowed = false
          from affected a
         where c.artifact_kind = a.kind
           and c.artifact_id = a.id
           and c.owner_id = s.owner_id
           and c.context_allowed;
      end if;

      insert into private.memory_suppressions(owner_id, source_table, source_id)
      select s.owner_id, ms.source_table, ms.source_id
        from private.memory_sources ms
       where ms.memory_id = m.id
      on conflict do nothing;

      update private.source_revisions v
         set forget_epoch = v.forget_epoch + 1
        from private.memory_sources ms
       where ms.memory_id = m.id
         and ms.source_table = v.source_table
         and ms.source_id = v.source_id;

      update private.memory_units
         set lifecycle_state = 'archived',
             operation = 'FORGET',
             version = version + 1,
             updated_at = clock_timestamp()
       where id = m.id;

      perform private.invalidate_context('memory', 'memory_units', m.id);

      insert into private.memory_outbox(event_type, memory_id, generation_key)
      values ('purge', m.id, m.id::text)
      on conflict do nothing;

      insert into private.vector_changes(memory_id, route_id, available_at)
      values (m.id, s.owner_id, clock_timestamp())
      on conflict (memory_id) do update
         set ticket = gen_random_uuid(),
             available_at = clock_timestamp(),
             route_id = excluded.route_id;
    end loop;

    update private.context_artifacts
       set context_allowed = false
     where artifact_kind = 'agent_message'
       and owner_id = s.owner_id
       and artifact_id in (s.result_user, s.result_assistant);

    insert into private.memory_audit(
      actor_id, operation, memory_id, purpose, status,
      scope_type, relationship_id, layer, decision, reason_code, detail
    ) values (
      s.owner_id,
      op,
      case when op = 'forget' or array_length(forget_ids, 1) = 1 then forget_ids[1] end,
      'personal_chat',
      'done',
      'personal',
      s.relationship_id,
      'chat',
      'allow',
      case when op = 'forget_batch' then 'chat_forget_batch' else 'chat_forget' end,
      case when op = 'forget_batch' then
        jsonb_build_object(
          'op', op,
          'count', array_length(forget_ids, 1),
          'target_ids', to_jsonb(forget_ids)
        )
      else
        jsonb_build_object('op', op, 'count', 1)
      end
    );
    return;
  end if;

  -- op in ('remember', 'update')
  if private.chat_memory_duplicate(s.owner_id, s.relationship_id, body) then
    select u.id into matching
      from private.memory_units u
     where u.owner_id = s.owner_id
       and u.relationship_id = s.relationship_id
       and u.context_tag = 'chat'
       and u.scope_type = 'personal'
       and u.lifecycle_state = 'active'
       and u.confirmation_state = 'confirmed'
       and lower(btrim(u.content)) = lower(body)
       and private.chat_memory_allowed(u.id, s.owner_id, s.relationship_id)
       and private.memory_unit_valid(u.id)
     limit 1;
    if matching is null then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  if target is not null and target is distinct from matching then
    perform private.retire_chat_memory(s.owner_id, target, prior_version, false);
  end if;

  if matching is not null then
    insert into private.context_dependencies(
      artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
    )
    select 'agent_message', s.result_user, 'memory', 'memory_units', id, version
      from private.memory_units
     where id = matching;
  else
    matching := private.record_chat_memory(s.owner_id, s.relationship_id, s.result_user, body);
    if op = 'remember' and horizon = 'recent' then
      update private.memory_units
         set memory_tier = 'episodic',
             importance_category = 'transient',
             valid_until = clock_timestamp() + interval '21 days'
       where id = matching;
    elsif op = 'remember' then
      update private.memory_units
         set memory_tier = 'semantic',
             importance_category = 'default',
             valid_until = null
       where id = matching;
    elsif op = 'update' and target is not null and target is distinct from matching then
      update private.memory_units
         set supersedes_id = target
       where id = matching;
    end if;

    if matching is null
       or private.chat_memory_allowed(matching, s.owner_id, s.relationship_id) is not true
       or private.memory_unit_valid(matching) is not true
    then
      raise exception 'STALE_CONTEXT';
    end if;
    if link.subject_key is not null and private.chat_link_valid(link, s.owner_id, s.relationship_id) then
      insert into private.chat_memory_links(memory_id, memory_version, anchor_id, anchor_version, subject_key)
      select id, version, link.anchor_id, link.anchor_version, link.subject_key
        from private.memory_units
       where id = matching;
    end if;
  end if;

  insert into private.memory_audit(
    actor_id, operation, memory_id, purpose, status,
    scope_type, relationship_id, layer, decision, reason_code, detail
  ) values (
    s.owner_id,
    op,
    matching,
    'personal_chat',
    'done',
    'personal',
    s.relationship_id,
    'chat',
    'allow',
    case when op = 'update' then 'chat_update' else 'chat_remember' end,
    jsonb_strip_nulls(
      jsonb_build_object(
        'op', op,
        'horizon', case when op = 'remember' then horizon end,
        'superseded_id', case when target is distinct from matching then target end
      )
    )
  );
end $$;

revoke all on function private.apply_chat_memory(private.chat_input_snapshots, text, jsonb)
  from public, anon, authenticated, service_role;

-- 13. Backfill-enqueue all currently valid confirmed chat memories into vector_changes
--     so the running vector worker embeds them immediately after commit.
insert into private.vector_changes(memory_id, route_id, available_at)
select m.id, m.owner_id, clock_timestamp()
  from private.memory_units m
 where m.scope_type = 'personal'
   and m.context_tag = 'chat'
   and m.confirmation_state = 'confirmed'
   and m.lifecycle_state = 'active'
   and m.content is not null
   and (m.valid_until is null or m.valid_until > clock_timestamp())
   and private.memory_unit_valid(m.id) is true
   and not exists (select 1 from public.deletion_requests d where d.user_id = m.owner_id)
on conflict (memory_id) do update
   set ticket = gen_random_uuid(),
       available_at = clock_timestamp(),
       route_id = excluded.route_id;

commit;
