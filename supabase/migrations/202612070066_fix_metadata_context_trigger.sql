-- Do not invalidate multi-turn chat context when only UI observability metadata
-- (`agent_messages.metadata`) is attached or updated on an assistant message.
begin;

create or replace function private.context_body_changed()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  kind text;
  scene text;
begin
  if TG_OP = 'UPDATE'
     and TG_TABLE_NAME = 'agent_messages'
     and new.content is not distinct from old.content
     and new.role is not distinct from old.role
     and new.owner_id is not distinct from old.owner_id
     and new.relationship_id is not distinct from old.relationship_id
     and new.thread_id is not distinct from old.thread_id then
    return null;
  end if;

  kind := case when TG_TABLE_NAME = 'agent_messages' then 'agent_message' else 'personal_review' end;
  scene := case when TG_TABLE_NAME = 'agent_messages' then 'personal_chat' else (to_jsonb(old)->>'scope') || '_review' end;
  update private.context_artifacts
     set context_allowed = false
   where artifact_kind = kind
     and artifact_id = old.id;
  perform private.invalidate_context('artifact', kind, old.id);
  insert into private.legacy_context_blocks values (old.owner_id, scene) on conflict do nothing;
  return null;
end $$;

-- Re-enable existing assistant messages whose context_allowed was falsely cleared
-- when metadata was written right after finish_chat_request.
update private.context_artifacts c
   set context_allowed = true
  from public.agent_messages m
 where c.artifact_kind = 'agent_message'
   and c.artifact_id = m.id
   and m.role = 'assistant'
   and m.metadata is not null
   and c.context_allowed = false;

commit;
