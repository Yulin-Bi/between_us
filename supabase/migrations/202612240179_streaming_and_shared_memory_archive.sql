-- 1. Restore live streaming for ordinary chat turns (memory/grant revocations
--    remain enforced atomically by checked_chat_input + finish_chat_request
--    STALE_CONTEXT, and tool turns dynamically buffer on status events).
-- 2. Allow either space member to archive a derived shared pattern without
--    suppressing or altering underlying shared source records (`shared_fact`
--    and `forget` remain rejected with INVALID_ACTION).
-- 3. Drop 9 orphaned private.* legacy wrapper functions superseded by
--    migrations 0052/0054/0083/0089.
begin;
set local lock_timeout = '4s';
select private.lock_ai_state();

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
  -- Do not start another turn from the same tail, even on a second device.
  -- Expired or revoked inputs cannot commit, so release them on contention.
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
  -- A larger transport window is reserved for explicit requests to review the full thread.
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
    -- An empty ledger cannot contribute any context. Check indexed metadata
    -- before running the profile, source and shared-consent projections.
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
  -- Snapshot the version even on an empty ledger. A later opt-in must not
  -- retroactively permit a write on an older or explicitly limited turn.
  if p_context is null or p_context->'personal' = 'true'::jsonb then
    select version into grant_version from private.chat_memory_settings where owner_id = uid and enabled;
  end if;
  if grant_version is not null then
    -- A separate page avoids displacing any of the 32 original portrait slots.
    select jsonb_agg(jsonb_build_object('id', c.id, 'version', c.version) order by c.updated_at desc, c.id)
    into chat_refs from (
      select m.id, m.version, m.updated_at from private.memory_units m
      cross join lateral (
        select 1 where private.chat_memory_allowed(m.id, uid, p_relationship)
          and private.memory_unit_valid(m.id) offset 0
      ) allowed
      where m.owner_id = uid and m.relationship_id = p_relationship and m.scope_type = 'personal'
        and m.context_tag = 'chat' and m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active'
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
  -- Chat defaults to live streaming; tool turns switch dynamically to buffered,
  -- and mid-turn revocations remain rejected atomically on finish_chat_request.
  insert into private.chat_requests(owner_id, request_id, relationship_id, input_thread, input_hash, mode, token, lease_until, snapshot_id)
  values(uid, p_request, p_relationship, p_thread, private.chat_input_hash(p_relationship, p_thread, p_message),
    'stream', gen_random_uuid(), until_at, sid)
  returning * into r;
  return jsonb_build_object('status', 'running', 'claimed', true, 'mode', r.mode, 'token', r.token);
end $$;

revoke all on function public.begin_chat_request(uuid, uuid, uuid, text, jsonb) from public, anon, service_role;
grant execute on function public.begin_chat_request(uuid, uuid, uuid, text, jsonb) to authenticated;
alter function public.begin_chat_request(uuid, uuid, uuid, text, jsonb) set plan_cache_mode = force_generic_plan;

-- Derived shared patterns may be confirmed (by both members) or archived (by
-- either member) without suppressing or mutating underlying shared sources.
-- `shared_fact` entries and `forget` remain rejected with INVALID_ACTION.
create or replace function public.manage_shared_memory(
  p_relationship uuid,
  p_id uuid,
  p_action text,
  p_version bigint
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  m private.memory_units;
  uid uuid := auth.uid();
begin
  perform private.lock_ai_state();
  if uid is null or not private.is_member(p_relationship) then
    raise exception 'FORBIDDEN';
  end if;
  if p_action is distinct from 'confirm' and p_action is distinct from 'archive' then
    raise exception 'INVALID_ACTION';
  end if;
  select * into m from private.memory_units
    where id = p_id and relationship_id = p_relationship and scope_type = 'shared'
    for update;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;
  if m.memory_type <> 'pattern' then
    raise exception 'INVALID_ACTION';
  end if;
  if m.version <> p_version or private.memory_unit_valid(p_id) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  if p_action = 'archive' then
    update private.memory_units
      set lifecycle_state = 'archived',
          version = version + 1,
          updated_at = clock_timestamp()
      where id = p_id;
    perform private.invalidate_context('memory', 'memory_units', p_id);
    insert into private.memory_audit(actor_id, operation, memory_id, status)
      values(uid, 'archive', p_id, 'done');
    return;
  end if;
  if m.confirmation_state = 'confirmed' then
    return;
  end if;
  insert into private.memory_confirmations values(p_id, uid, p_version)
    on conflict(memory_id, user_id) do update set version = excluded.version;
  if (select count(*) from private.memory_confirmations c
        join public.relationship_members r on r.user_id = c.user_id and r.relationship_id = p_relationship
      where c.memory_id = p_id and c.version = p_version) = 2
  then
    update private.memory_units
      set confirmation_state = 'confirmed',
          version = version + 1,
          updated_at = clock_timestamp()
      where id = p_id;
  end if;
  insert into private.memory_audit(actor_id, operation, memory_id, status)
    values(uid, 'confirm', p_id, 'done');
end $$;

revoke all on function public.manage_shared_memory(uuid, uuid, text, bigint) from public, anon, service_role;
grant execute on function public.manage_shared_memory(uuid, uuid, text, bigint) to authenticated;

-- Drop 9 orphaned private.* legacy wrappers with zero remaining callers.
drop function if exists private.advice_job_context_before_p4(uuid, uuid);
drop function if exists private.advice_template_baseline(text, text);
drop function if exists private.chat_request_context_p2(uuid, uuid, uuid);
drop function if exists private.get_personal_memory_before_learning();
drop function if exists private.get_personal_memory_p2();
drop function if exists private.list_memory_consents_before_p4();
drop function if exists private.memory_unit_valid_pre_p3(uuid);
drop function if exists private.publish_relationship_advice_before_p4(uuid, uuid, text, text);
drop function if exists private.publish_relationship_advice_p0a(uuid, uuid, text, text);

commit;
