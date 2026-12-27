-- Decouple private chat memory content from verbatim single-turn substring
-- enforcement: allow the assistant to store a concise, self-contained memory
-- statement distilled from multi-turn context while keeping provenance bound
-- to the verified triggering user message and preserving all consent, scope,
-- revocation, and forget-suppression invariants.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

create or replace function private.record_chat_memory(
  p_owner uuid,
  p_relationship uuid,
  p_user_message uuid,
  p_content text
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  a jsonb;
  mid uuid;
  memory_text text := btrim(p_content);
  source_excerpt text;
begin
  if memory_text is null
     or length(memory_text) not between 2 and 300
     or memory_text !~ '[^[:space:]]'
     or memory_text ~ '[[:cntrl:]]'
  then
    raise exception 'FORBIDDEN';
  end if;

  select left(btrim(m.content), 300) into source_excerpt
  from public.agent_messages m
  join private.context_artifacts c
    on c.artifact_kind = 'agent_message'
   and c.artifact_id = m.id
   and c.owner_id = m.owner_id
   and c.context_allowed
  where m.id = p_user_message
    and m.owner_id = p_owner
    and m.relationship_id = p_relationship
    and m.role = 'user';
  if not found or source_excerpt is null or source_excerpt = '' then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.source_revisions(
    source_table, source_id, owner_id, relationship_id, revision, origin_at
  )
  select 'agent_messages', m.id, m.owner_id, m.relationship_id, 1, m.created_at
  from public.agent_messages m
  where m.id = p_user_message
    and m.owner_id = p_owner
    and m.relationship_id = p_relationship
    and m.role = 'user'
  on conflict do nothing;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  a := private.chat_source_authorization(p_user_message);
  if a is null then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.chat_memory_keys
  values (
    p_owner,
    p_relationship,
    private.chat_fingerprint(p_owner, p_relationship, memory_text)
  )
  on conflict do nothing;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.memory_units(
    scope_type, owner_id, relationship_id, memory_type, context_tag, content,
    confirmation_state, authorization_snapshot, operation, factual_basis
  ) values (
    'personal', p_owner, p_relationship, 'episode', 'chat', memory_text,
    'confirmed', a, 'ADD',
    jsonb_build_array(jsonb_build_object('source_id', p_user_message, 'quote', source_excerpt))
  ) returning id into mid;

  insert into private.memory_sources(
    memory_id, source_table, source_id, source_version, source_authorization
  ) values (
    mid, 'agent_messages', p_user_message, 1, a
  );
  return mid;
end $$;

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
  raw_body jsonb;
  body text;
  target uuid;
  prior_version bigint;
  matching uuid;
  link private.chat_memory_links;
begin
  if not s.allow_personal_recall
     or s.chat_memory_version is null
     or s.result_user is null
     or not exists(
       select from private.chat_memory_settings g
       where g.owner_id = s.owner_id
         and g.enabled
         and g.version = s.chat_memory_version
     )
     or p_action->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
  then
    raise exception 'STALE_CONTEXT';
  end if;

  if jsonb_typeof(p_action) is distinct from 'object'
     or op is null
     or op not in ('remember', 'update', 'forget')
     or p_action - array['op', 'content', 'quote', 'target', 'version', 'grantVersion', 'subject'] <> '{}'::jsonb
  then
    raise exception 'INVALID_INPUT';
  end if;

  if p_action ? 'content' and p_action ? 'quote' then
    raise exception 'INVALID_INPUT';
  end if;
  raw_body := case when p_action ? 'content' then p_action->'content' else p_action->'quote' end;

  if op = 'forget' then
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
    if p_action->>'target' is not null or p_action->>'version' is not null then
      raise exception 'INVALID_INPUT';
    end if;
  else
    if jsonb_typeof(p_action->'target') is distinct from 'string'
       or jsonb_typeof(p_action->'version') is distinct from 'number'
       or p_action->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       or p_action->>'version' !~ '^[1-9][0-9]{0,17}$'
    then
      raise exception 'INVALID_INPUT';
    end if;
    target := (p_action->>'target')::uuid;
    prior_version := (p_action->>'version')::bigint;
    if not exists(
         select from private.memory_context_snapshots snap
         where snap.id = s.memory_snapshot
           and snap.scene = 'personal_chat'
           and snap.owner_id = s.owner_id
           and snap.relationship_id = s.relationship_id
           and snap.expires_at > clock_timestamp()
           and snap.items @> jsonb_build_array(jsonb_build_object('id', target, 'version', prior_version))
       )
       or not exists(
         select from private.memory_units m
         where m.id = target
           and m.version = prior_version
           and m.context_tag = 'chat'
           and m.owner_id = s.owner_id
           and m.relationship_id = s.relationship_id
           and m.scope_type = 'personal'
           and m.lifecycle_state = 'active'
           and m.confirmation_state = 'confirmed'
           and private.chat_memory_allowed(m.id, s.owner_id, s.relationship_id)
           and private.memory_unit_valid(m.id)
       )
    then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  if op = 'update' then
    link := private.prepare_chat_link(s.owner_id, s.relationship_id, target, prior_version, p_action);
  elsif p_action ? 'subject' then
    raise exception 'INVALID_INPUT';
  end if;

  if op <> 'forget' and private.chat_memory_duplicate(s.owner_id, s.relationship_id, body) then
    select m.id into matching
    from private.memory_units m
    where m.owner_id = s.owner_id
      and m.relationship_id = s.relationship_id
      and m.context_tag = 'chat'
      and m.scope_type = 'personal'
      and m.lifecycle_state = 'active'
      and m.confirmation_state = 'confirmed'
      and lower(btrim(m.content)) = lower(body)
      and private.chat_memory_allowed(m.id, s.owner_id, s.relationship_id)
      and private.memory_unit_valid(m.id)
    limit 1;
    if matching is null then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  if target is not null and target is distinct from matching then
    perform private.retire_chat_memory(s.owner_id, target, prior_version, op = 'forget');
  end if;

  if op = 'forget' then
    update private.context_artifacts
       set context_allowed = false
     where artifact_kind = 'agent_message'
       and owner_id = s.owner_id
       and artifact_id in (s.result_user, s.result_assistant);
  elsif matching is not null then
    insert into private.context_dependencies(
      artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
    )
    select 'agent_message', s.result_user, 'memory', 'memory_units', id, version
    from private.memory_units
    where id = matching;
  else
    matching := private.record_chat_memory(s.owner_id, s.relationship_id, s.result_user, body);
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
end $$;

revoke all on function
  private.record_chat_memory(uuid, uuid, uuid, text),
  private.apply_chat_memory(private.chat_input_snapshots, text, jsonb)
from public, anon, authenticated, service_role;

commit;
