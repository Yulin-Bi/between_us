-- The service has a leased conversation, never a general-purpose item editor.
-- A separate signature also prevents an older database from accepting a
-- receipt as an ordinary chat message without executing the change.
begin;
set local lock_timeout='4s';

create function public.finish_chat_todo(
  p_owner uuid, p_request uuid, p_token uuid, p_message text, p_answer text,
  p_metadata jsonb, p_todo jsonb
) returns jsonb language plpgsql security definer set search_path='' as $$
declare
  req private.chat_requests;
  result jsonb;
  prior jsonb:=p_todo->'target';
  body text:=btrim(p_todo->>'content');
  due date:=(p_todo->>'due')::date;
  item public.personal_items;
  receipt_id uuid;
begin
  -- Source triggers take the exclusive gate. Acquire it before any shared
  -- chat gate, for the commit only (never during a model request).
  perform private.lock_ai_state();
  select * into req from private.chat_requests
    where owner_id=p_owner and request_id=p_request for update;
  if not found or req.token is distinct from p_token then raise exception 'FORBIDDEN'; end if;
  if req.status='completed' then return private.chat_request_result(p_owner,p_request); end if;
  if jsonb_typeof(p_todo) is distinct from 'object'
     or jsonb_typeof(p_todo->'content') is distinct from 'string'
     or length(body) not between 1 and 520
     or not (p_todo ? 'due')
     or (p_todo->>'due' is not null and p_todo->>'due' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
     or p_answer is distinct from (
       case p_todo->>'op' when 'create' then '已添加待办' when 'update' then '已更新待办' end
       || '「' || body || '」' || coalesce('，截止日期为 ' || to_char(due,'YYYY-MM-DD'),'') || '。')
     or p_metadata ?| array['memoryAction','todoAction']
     or coalesce(p_metadata->'draftActions','[]') <> '[]'::jsonb
    then raise exception 'INVALID_INPUT'; end if;

  -- Reuse all membership, expiry, request-hash and input revision checks.
  -- Any failed mutation below rolls back both chat messages and the claim.
  result:=public.finish_chat_request(p_owner,p_request,p_token,p_message,p_answer,p_metadata);
  receipt_id:=(result->>'assistantMessageId')::uuid;
  -- Only this exact receipt is independent of earlier generated answers and
  -- pre-write totals. Detach before source triggers invalidate the old version.
  -- Keep the current user instruction, memory grants and other direct sources.
  update private.context_artifacts set stat_sources=array_remove(stat_sources,'personal_items')
    where artifact_kind='agent_message' and artifact_id=receipt_id and owner_id=p_owner
      and 'personal_items'=any(stat_sources);
  delete from private.context_dependencies
    where artifact_kind='agent_message' and artifact_id=receipt_id
      and dependency_kind='artifact' and dependency_table='agent_message'
      and dependency_id<>(result->>'userMessageId')::uuid;
  if p_todo->>'op'='create' and prior is null then
    insert into public.personal_items(owner_id,kind,content,due_at)
      values(p_owner,'todo',body,due) returning * into item;
  elsif p_todo->>'op'='update' and jsonb_typeof(prior)='object' then
    -- Only a complete open item in the authorized read set. The RPC presents
    -- creation times rounded to a second. Reject indistinguishable matches.
    begin
      select i.* into strict item from public.personal_items i
       where i.owner_id=p_owner and i.kind='todo' and i.completed_at is null
         and i.content=prior->>'text' and i.due_at is not distinct from (prior->>'due')::date
         and date_trunc('second',i.created_at)=(prior->>'created')::timestamptz
         and exists(select from private.chat_input_snapshots s,
                     jsonb_array_elements(s.tool_sources) x
                   where s.id=req.snapshot_id and s.owner_id=p_owner
                     and x->>'table'='personal_items' and (x->>'id')::uuid=i.id
                     and (x->>'revision')::bigint=i.revision)
       for update;
    exception when no_data_found or too_many_rows then raise exception 'STALE_CONTEXT';
    end;
    delete from private.context_dependencies where artifact_kind='agent_message'
      and artifact_id=receipt_id and dependency_kind='source'
      and dependency_table='personal_items' and dependency_id=item.id;
    update public.personal_items set content=body,due_at=due
      where id=item.id and owner_id=p_owner returning * into item;
  else
    raise exception 'INVALID_INPUT';
  end if;
  -- The receipt describes the new value only. Link it to that revision,
  -- never refresh dependencies of historical messages.
  insert into private.context_dependencies
    (artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
    values ('agent_message',receipt_id,'source','personal_items',item.id,item.revision);
  return result;
end $$;
revoke all on function public.finish_chat_todo(uuid,uuid,uuid,text,text,jsonb,jsonb)
 from public,anon,authenticated;
grant execute on function public.finish_chat_todo(uuid,uuid,uuid,text,text,jsonb,jsonb) to service_role;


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
  next_state text;
begin
  if uid is null or p_index is null or p_index<0 or p_action is null
     or p_action not in ('todo','wish_card','invitation','dismiss') then raise exception 'INVALID_INPUT'; end if;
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
  if p_action='todo' then
    body:=btrim(coalesce(draft->>'title',''));
    detail:=btrim(coalesce(draft->>'detail',''));
    if detail<>'' then body:=concat_ws(E'\n',nullif(body,''),detail); end if;
    if body='' then raise exception 'INVALID_INPUT'; end if;
    insert into public.personal_items(owner_id,kind,content)
      values(uid,'todo',left(body,520)) returning id into result_id;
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
