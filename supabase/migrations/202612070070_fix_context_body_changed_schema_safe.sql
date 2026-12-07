-- Make `private.context_body_changed()` schema-safe across all tables it triggers on
-- (`public.agent_messages` and `public.personal_reviews`, which has no `content` column).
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
  if TG_OP = 'UPDATE' and TG_TABLE_NAME = 'agent_messages' then
    if (to_jsonb(new) - 'metadata') = (to_jsonb(old) - 'metadata') then
      return null;
    end if;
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

commit;
