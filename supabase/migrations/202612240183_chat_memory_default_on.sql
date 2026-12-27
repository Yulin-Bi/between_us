-- Enable personal chat long-term memory by default for new and existing active
-- accounts that have not explicitly turned it off, while preserving the manual
-- opt-out switch (`set_chat_memory_access`), erase-private-data reset, and
-- post-enable provenance timestamp fence (`v.origin_at >= g.enabled_at`).
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

alter table private.chat_memory_settings
  alter column enabled set default true,
  alter column version set default 1,
  alter column enabled_at set default clock_timestamp();

-- Backfill active accounts that have never opted out (no row yet, or untouched
-- legacy version 0 row). Users who already opted out (version >= 1, enabled=false)
-- keep their explicit choice.
insert into private.chat_memory_settings(owner_id, enabled, version, enabled_at)
select u.id, true, 1, clock_timestamp()
from auth.users u
where not exists (select 1 from public.deletion_requests d where d.user_id = u.id)
  and not exists (select 1 from private.chat_memory_settings g where g.owner_id = u.id)
on conflict (owner_id) do nothing;

update private.chat_memory_settings
   set enabled = true,
       version = 1,
       enabled_at = clock_timestamp()
 where version = 0
   and not enabled
   and not exists (select 1 from public.deletion_requests d where d.user_id = owner_id);

create or replace function public.chat_memory_access() returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  g private.chat_memory_settings;
begin
  if uid is null or exists(select from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  select * into g from private.chat_memory_settings where owner_id = uid;
  if not found then
    return jsonb_build_object('enabled', true, 'version', 1);
  end if;
  return jsonb_build_object('enabled', g.enabled, 'version', g.version);
end $$;

create or replace function public.set_chat_memory_access(p_owner uuid, p_enabled boolean, p_version bigint)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  g private.chat_memory_settings;
begin
  if p_owner is null or p_owner is distinct from auth.uid() or p_enabled is null then
    raise exception 'FORBIDDEN';
  end if;
  perform private.lock_ai_state();
  if exists(select from public.deletion_requests where user_id = p_owner) then
    raise exception 'FORBIDDEN';
  end if;
  insert into private.chat_memory_settings(owner_id, enabled, version, enabled_at)
  values (p_owner, true, 1, clock_timestamp())
  on conflict (owner_id) do nothing;
  select * into g from private.chat_memory_settings where owner_id = p_owner for update;
  if g.version is distinct from p_version then
    raise exception 'STALE_CONTEXT';
  end if;
  if g.enabled <> p_enabled then
    update private.chat_memory_settings
       set enabled = p_enabled,
           version = version + 1,
           enabled_at = case when p_enabled then clock_timestamp() end
     where owner_id = p_owner;
    if not p_enabled then
      perform private.clear_chat_memories(p_owner);
    end if;
  end if;
  return public.chat_memory_access();
end $$;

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
  insert into private.chat_requests(owner_id, request_id, relationship_id, input_thread, input_hash, mode, token, lease_until, snapshot_id)
  values(uid, p_request, p_relationship, p_thread, private.chat_input_hash(p_relationship, p_thread, p_message),
    'stream', gen_random_uuid(), until_at, sid)
  returning * into r;
  return jsonb_build_object('status', 'running', 'claimed', true, 'mode', r.mode, 'token', r.token);
end $$;

create or replace function private.erase_private_data()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  n public.negotiations;
begin
  perform private.lock_ai_state();
  if uid is null then
    raise exception 'UNAUTHENTICATED';
  end if;

  update private.chat_requests
  set result_thread = null, result_user = null, result_assistant = null
  where owner_id = uid and result_thread is not null;

  -- Explicitly record opt-out on erase even if the user never chatted yet.
  insert into private.chat_memory_settings(owner_id, enabled, version, enabled_at)
  values (uid, false, 2, null)
  on conflict (owner_id) do update
    set enabled = false,
        enabled_at = null,
        version = private.chat_memory_settings.version + 1;

  perform private.clear_chat_memories(uid);

  insert into private.processing_epochs(user_id, epoch)
  values (uid, 1)
  on conflict(user_id) do update set epoch = private.processing_epochs.epoch + 1;

  update public.ai_permissions
  set enabled = false, version = version + 1, updated_at = now()
  where owner_id = uid;

  for n in
    select * from public.negotiations
    where id in (select negotiation_id from public.negotiation_contributions where user_id = uid)
    order by id
    for update
  loop
    if n.status <> 'AGREED' then
      update public.negotiations
      set status = 'CANCELLED', current_version = current_version + 1, generation_id = null
      where id = n.id;
      update public.proposals set status = 'invalidated' where negotiation_id = n.id;
      update public.negotiation_contributions
      set approved_brief = null, approved_at = null, revoked_at = now()
      where negotiation_id = n.id;
    end if;
  end loop;

  delete from public.negotiation_contributions where user_id = uid;
  delete from public.private_notes where owner_id = uid;
  delete from public.agent_threads where owner_id = uid;
  delete from public.personal_items where owner_id = uid;
  delete from public.review_jobs where owner_id = uid;

  delete from public.contribution_versions where user_id = uid;
  delete from private.advice_jobs where owner_id = uid or target_id = uid;
  delete from private.advice_source_events where owner_id = uid;

  update private.memory_consents set enabled = false where owner_id = uid;
  delete from private.memory_units where owner_id = uid;
  delete from private.context_artifacts where owner_id = uid;
  delete from public.relationship_advice where source_user_id = uid or target_user_id = uid;

  delete from private.profile_entries where owner_id = uid;
  update private.preference_state
  set onboarding_status = 'skipped', version = version + 1
  where owner_id = uid;
end;
$$;

revoke all on function public.chat_memory_access() from public, anon, service_role;
grant execute on function public.chat_memory_access() to authenticated;
revoke all on function public.set_chat_memory_access(uuid, boolean, bigint) from public, anon, service_role;
grant execute on function public.set_chat_memory_access(uuid, boolean, bigint) to authenticated;
revoke all on function public.begin_chat_request(uuid, uuid, uuid, text, jsonb) from public, anon, service_role;
grant execute on function public.begin_chat_request(uuid, uuid, uuid, text, jsonb) to authenticated;
alter function public.begin_chat_request(uuid, uuid, uuid, text, jsonb) set plan_cache_mode = force_generic_plan;
revoke all on function private.erase_private_data() from public, anon, service_role;
grant execute on function private.erase_private_data() to authenticated;

commit;
