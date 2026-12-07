-- Persist assistant thinking trace (recalled dynamic memories, consulted tools)
-- and draft action cards + user confirmation states across thread reloads.
begin;

alter table public.agent_messages
  add column if not exists metadata jsonb;

create function public.save_agent_message_metadata(
  p_owner uuid,
  p_message uuid,
  p_metadata jsonb
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  updated integer;
begin
  if p_owner is null or p_message is null or p_metadata is null then
    return false;
  end if;
  update public.agent_messages
  set metadata = p_metadata
  where id = p_message
    and owner_id = p_owner
    and role = 'assistant';
  get diagnostics updated = row_count;
  return updated > 0;
end;
$$;

create function public.update_agent_message_draft_state(
  p_message uuid,
  p_index integer,
  p_state text
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  updated integer;
begin
  if uid is null or p_message is null or p_index is null or p_index < 0
     or p_state not in ('saved', 'dismissed') then
    raise exception 'INVALID_INPUT';
  end if;

  update public.agent_messages
  set metadata = jsonb_set(
    coalesce(metadata, '{}'::jsonb),
    '{draftStates}',
    coalesce(metadata->'draftStates', '{}'::jsonb) || jsonb_build_object(p_index::text, p_state),
    true
  )
  where id = p_message
    and owner_id = uid
    and role = 'assistant'
    and metadata is not null;

  get diagnostics updated = row_count;
  return updated > 0;
end;
$$;

revoke all on function public.save_agent_message_metadata(uuid, uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.save_agent_message_metadata(uuid, uuid, jsonb)
  to service_role;

revoke all on function public.update_agent_message_draft_state(uuid, integer, text)
  from public, anon, service_role;
grant execute on function public.update_agent_message_draft_state(uuid, integer, text)
  to authenticated;

commit;
