-- Replace unconfirmed chat todo writes with confirmable draft cards that support
-- structured due dates on create and optimistic-locked in-place updates.
begin;
set local lock_timeout='4s';

drop function if exists public.finish_chat_todo(uuid,uuid,uuid,text,text,jsonb,jsonb);

create or replace function public.resolve_agent_draft(
  p_message uuid, p_index int, p_action text, p_card jsonb default null
) returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uid uuid := auth.uid();
  msg public.agent_messages;
  draft jsonb;
  previous text;
  result_id uuid;
  result jsonb;
  body text;
  detail text;
  due_raw text;
  due date;
  prev_title text;
  prev_due_raw text;
  prev_due date;
  prev_created_raw text;
  prev_created timestamptz;
  item public.personal_items;
  next_state text;
begin
  if uid is null or p_index is null or p_index<0 or p_action is null
     or p_action not in ('todo','todo_update','wish_card','invitation','dismiss') then
    raise exception 'INVALID_INPUT';
  end if;
  perform private.lock_ai_state();
  select * into msg from public.agent_messages
    where id=p_message and owner_id=uid and role='assistant' for update;
  if not found or not private.is_member(msg.relationship_id)
     or exists(select from public.deletion_requests where user_id=uid)
  then raise exception 'FORBIDDEN'; end if;
  draft:=msg.metadata->'draftActions'->p_index;
  if draft is null or (draft->'requires_confirmation') is distinct from 'true'::jsonb
     or (p_action <> 'dismiss' and draft->>'kind' is distinct from p_action)
  then raise exception 'INVALID_INPUT'; end if;
  next_state:=case when p_action='dismiss' then 'dismissed' else 'saved' end;
  previous:=msg.metadata->'draftStates'->>p_index::text;
  if previous is not null then
    if previous<>next_state then raise exception 'CONFLICT'; end if;
    return jsonb_build_object('state',previous,'id',msg.metadata->'draftResultIds'->p_index::text,'existing',true);
  end if;

  if p_action<>'dismiss' and private.chat_history_valid(array[msg.id],uid,msg.relationship_id) is not true
    then raise exception 'STALE_CONTEXT'; end if;

  if p_action in ('todo','todo_update') then
    body:=btrim(coalesce(draft->>'title',''));
    detail:=btrim(coalesce(draft->>'detail',''));
    if detail<>'' then body:=concat_ws(E'\n',nullif(body,''),detail); end if;
    if body='' or length(body)>520 then raise exception 'INVALID_INPUT'; end if;
    due_raw:=nullif(btrim(coalesce(draft->>'dueDate','')),'');
    if due_raw is not null then
      if due_raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then raise exception 'INVALID_INPUT'; end if;
      begin
        due:=due_raw::date;
      exception when datetime_field_overflow or invalid_datetime_format then
        raise exception 'INVALID_INPUT';
      end;
    end if;

    if p_action='todo' then
      insert into public.personal_items(owner_id,kind,content,due_at)
        values(uid,'todo',body,due) returning id into result_id;
    else
      prev_title:=draft->>'previousTitle';
      prev_created_raw:=nullif(btrim(coalesce(draft->>'previousCreatedAt','')),'');
      prev_due_raw:=nullif(btrim(coalesce(draft->>'previousDueDate','')),'');
      if prev_title is null or btrim(prev_title)='' or prev_created_raw is null then
        raise exception 'INVALID_INPUT';
      end if;
      begin
        prev_created:=prev_created_raw::timestamptz;
      exception when datetime_field_overflow or invalid_datetime_format then
        raise exception 'INVALID_INPUT';
      end;
      if prev_due_raw is not null then
        if prev_due_raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then raise exception 'INVALID_INPUT'; end if;
        begin
          prev_due:=prev_due_raw::date;
        exception when datetime_field_overflow or invalid_datetime_format then
          raise exception 'INVALID_INPUT';
        end;
      end if;
      -- Match only an open todo read on this turn at its exact verified revision.
      begin
        select i.* into strict item from public.personal_items i
         where i.owner_id=uid and i.kind='todo' and i.completed_at is null
           and i.content=prev_title
           and i.due_at is not distinct from prev_due
           and date_trunc('second',i.created_at)=prev_created
           and exists(
             select from private.context_dependencies d
              where d.artifact_kind='agent_message' and d.artifact_id=msg.id
                and d.dependency_kind='source' and d.dependency_table='personal_items'
                and d.dependency_id=i.id and d.dependency_version=i.revision
           )
         for update;
      exception when no_data_found or too_many_rows then
        raise exception 'STALE_CONTEXT';
      end;
      delete from private.context_dependencies
       where artifact_kind='agent_message' and artifact_id=msg.id
         and dependency_kind='source' and dependency_table='personal_items'
         and dependency_id=item.id;
      update public.personal_items set content=body,due_at=due
       where id=item.id and owner_id=uid
       returning * into item;
      insert into private.context_dependencies
        (artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
      values ('agent_message',msg.id,'source','personal_items',item.id,item.revision);
      result_id:=item.id;
    end if;
  elsif p_action in ('wish_card','invitation') then
    if p_card->>'kind' is distinct from (case p_action when 'invitation' then 'invitation' else 'message' end)
    then raise exception 'INVALID_INPUT'; end if;
    if (p_card->>'relationshipId')::uuid is distinct from msg.relationship_id
       or p_card->'confirm' is distinct from 'true'::jsonb
       or (p_card->>'requestId') is null or length(btrim(coalesce(p_card->>'content',''))) not between 1 and 600
    then raise exception 'INVALID_INPUT'; end if;
    result:=public.wish_card_action('send',p_card);
    result_id:=(result->>'id')::uuid;
    if result_id is null then raise exception 'CONFLICT'; end if;
  end if;

  update public.agent_messages set metadata=msg.metadata || jsonb_build_object(
    'draftStates',coalesce(msg.metadata->'draftStates','{}') || jsonb_build_object(p_index::text,next_state),
    'draftResultIds',coalesce(msg.metadata->'draftResultIds','{}') || jsonb_build_object(p_index::text,result_id)
  ) where id=msg.id;
  return coalesce(result,'{}'::jsonb) || jsonb_build_object('state',next_state,'id',result_id,'existing',false);
end $$;
revoke all on function public.resolve_agent_draft(uuid,int,text,jsonb) from public,anon,service_role;
grant execute on function public.resolve_agent_draft(uuid,int,text,jsonb) to authenticated;
notify pgrst, 'reload schema';
commit;
