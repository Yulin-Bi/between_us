-- Record only version references for live tool reads. The same owner fence
-- protects the read, the snapshot update and final revision checks.
begin;
set local lock_timeout = '5s';
alter table private.chat_input_snapshots
  add column tool_sources jsonb not null default '[]';

create function public.chat_read_sources(
  p_request uuid, p_token uuid, p_tool text, p_limit int
) returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uid uuid := auth.uid();
  r private.chat_requests;
  selected jsonb;
  records jsonb;
  refs jsonb;
  lim int := greatest(1, least(coalesce(p_limit, 8), 15));
begin
  if uid is null or p_request is null or p_token is null then raise exception 'FORBIDDEN'; end if;
  -- Includes lease, processing, deletion, membership, history and memory checks.
  perform public.chat_request_context(uid,p_request,p_token);
  select * into strict r from private.chat_requests
   where owner_id=uid and request_id=p_request and token=p_token and status='running';

  if p_tool = 'personal_items' then
    select jsonb_agg(to_jsonb(i) order by i.created_at desc,i.id desc) into selected
    from (select id,revision,kind,content,due_at,completed_at,created_at
          from public.personal_items where owner_id=uid
          order by created_at desc,id desc limit lim) i;
  elsif p_tool = 'private_notes' then
    select jsonb_agg(to_jsonb(n) order by n.created_at desc,n.id desc) into selected
    from (select id,revision,content,mood,created_at from public.private_notes
          where owner_id=uid and relationship_id=r.relationship_id
          order by created_at desc,id desc limit least(lim,12)) n;
  elsif p_tool = 'lightweight_agreements' then
    select jsonb_agg(to_jsonb(a) order by a.created_at desc,a.id desc) into selected
    from (select id,revision,title,created_at,
                 case when sender_done and recipient_done then 'done' else 'open' end as status
          from public.lightweight_agreements where relationship_id=r.relationship_id
          order by created_at desc,id desc limit lim) a;
  else
    raise exception 'INVALID_INPUT';
  end if;

  if selected is null then return '[]'; end if;
  select jsonb_agg(x - 'id' - 'revision' order by pos),
         jsonb_agg(jsonb_build_object('table',p_tool,'id',x->'id','revision',x->'revision'))
    into records,refs from jsonb_array_elements(selected) with ordinality t(x,pos);
  -- Keep both versions if a tool reads a changed row twice. The first one
  -- must still prevent commit. Bound the working set even on repeated calls.
  update private.chat_input_snapshots set tool_sources=tool_sources || refs
    where id=r.snapshot_id and jsonb_array_length(tool_sources)+jsonb_array_length(refs)<=240;
  if not found then raise exception 'RATE_LIMITED'; end if;
  update private.chat_requests set mode='buffered' where owner_id=uid and request_id=p_request;
  return records;
end $$;
revoke all on function public.chat_read_sources(uuid,uuid,text,int) from public,anon,service_role;
grant execute on function public.chat_read_sources(uuid,uuid,text,int) to authenticated;

-- Insert metadata together with the answer. This avoids upgrading a shared
-- advisory lock through the separate agent_messages UPDATE trigger.
create function private.save_chat_turn(p_snapshot uuid,p_user_text text,p_assistant_text text,p_metadata jsonb) returns uuid
language plpgsql security definer set search_path='' as $$
declare s private.chat_input_snapshots; tid uuid; u uuid:=gen_random_uuid(); a uuid:=gen_random_uuid(); t timestamptz:=clock_timestamp();
begin
 perform private.lock_chat_owner((select owner_id from private.chat_input_snapshots where id=p_snapshot));
 select * into s from private.chat_input_snapshots where id=p_snapshot for update;
 if not found then raise exception 'FORBIDDEN'; end if;
 if s.result_thread is not null then return s.result_thread; end if;
 if p_user_text is null or length(btrim(p_user_text)) not between 1 and 2000
  or p_assistant_text is null or length(btrim(p_assistant_text)) not between 1 and 8000 then raise exception 'INVALID_INPUT'; end if;
 if s.expires_at<=clock_timestamp() or exists(select 1 from public.deletion_requests where user_id=s.owner_id)
  or private.memory_context_valid(s.memory_snapshot,s.owner_id) is not true
  or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=s.owner_id),0)
  or not exists(select 1 from private.membership_epochs where relationship_id=s.relationship_id and epoch=s.membership_epoch)
  or not exists(select 1 from public.relationships r join public.relationship_members m on m.relationship_id=r.id
    where r.id=s.relationship_id and r.status='active' and m.user_id=s.owner_id)
  or private.chat_history_valid(s.history_ids,s.owner_id,s.relationship_id) is not true
  or exists(select from jsonb_array_elements(s.tool_sources) x where not exists(
    select from private.source_revisions v where v.source_table=x->>'table'
      and v.source_id=(x->>'id')::uuid and v.revision=(x->>'revision')::bigint and not v.deleted))
 then raise exception 'STALE_CONTEXT'; end if;
 tid:=s.thread_id;
 if tid is null then insert into public.agent_threads(relationship_id,owner_id) values(s.relationship_id,s.owner_id) returning id into tid;
 elsif not exists(select 1 from public.agent_threads where id=tid and owner_id=s.owner_id and relationship_id=s.relationship_id) then raise exception 'FORBIDDEN'; end if;
 insert into public.agent_messages(id,thread_id,relationship_id,owner_id,role,content,created_at,metadata) values
  (u,tid,s.relationship_id,s.owner_id,'user',p_user_text,t,null),(a,tid,s.relationship_id,s.owner_id,'assistant',p_assistant_text,t+interval '1 microsecond',p_metadata);
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id,legacy_scene)
 select 'agent_message',id,s.owner_id,s.relationship_id,'personal_chat' from public.agent_messages where id=any(s.history_ids) on conflict do nothing;
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id)
 values ('agent_message',u,s.owner_id,s.relationship_id),('agent_message',a,s.owner_id,s.relationship_id)
 on conflict do nothing;
 insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
 select 'agent_message',a,'artifact','agent_message',parent from unnest(s.history_ids||array[u]) parent;
 insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
 select distinct 'agent_message',a,'source',x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint
 from jsonb_array_elements(s.tool_sources) x;
 if s.memory_snapshot is not null then
   perform private.attach_memory_context('agent_message',a,s.memory_snapshot);
 end if;
 update private.chat_input_snapshots set result_thread=tid,result_user=u,result_assistant=a where id=s.id;
 return tid;
end $$;

revoke all on function private.save_chat_turn(uuid,text,text,jsonb)
  from public,anon,authenticated,service_role;
create or replace function public.save_chat_with_context(p_snapshot uuid,p_user_text text,p_assistant_text text)
returns uuid language sql security definer set search_path='' as $$
  select private.save_chat_turn(p_snapshot,p_user_text,p_assistant_text,null);
$$;

-- Old five-argument calls still resolve to the same checked implementation.
drop function public.finish_chat_request(uuid,uuid,uuid,text,text);
create or replace function public.finish_chat_request(p_owner uuid,p_request uuid,p_token uuid,p_message text,p_answer text,p_metadata jsonb default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; tid uuid;
begin
 perform private.lock_chat_owner(p_owner);
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request for update;
 if not found or r.token is distinct from p_token then raise exception 'FORBIDDEN'; end if;
 if r.status='completed' then return private.chat_request_result(p_owner,p_request); end if;
 if r.status<>'running' or r.lease_until<=clock_timestamp() or r.input_hash<>private.chat_input_hash(r.relationship_id,r.input_thread,p_message) then raise exception 'STALE_CONTEXT'; end if;
 if p_metadata is not null and (jsonb_typeof(p_metadata)<>'object' or p_metadata ?| array['draftStates','draftResultIds'])
    then raise exception 'INVALID_INPUT'; end if;
 tid:=private.save_chat_turn(r.snapshot_id,p_message,p_answer,p_metadata);
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 update private.chat_requests set status='completed',result_thread=tid,result_user=s.result_user,result_assistant=s.result_assistant where owner_id=p_owner and request_id=p_request;
 return private.chat_request_result(p_owner,p_request);
end $$;

revoke all on function public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb)
  from public,anon,authenticated;
grant execute on function public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb) to service_role;
alter function public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb) set plan_cache_mode=force_generic_plan;

-- A second write could overwrite a confirmed draft. Retire both old setters.
revoke all on function public.save_agent_message_metadata(uuid,uuid,jsonb),
  public.update_agent_message_draft_state(uuid,int,text) from public,anon,authenticated,service_role;

-- Legacy answers with an explicit nonempty live read but no source versions
-- cannot be revalidated. Keep the transcript and original user turns intact.
insert into private.context_artifacts as a
  (artifact_kind,artifact_id,owner_id,relationship_id,context_allowed)
select 'agent_message',m.id,m.owner_id,m.relationship_id,false
from public.agent_messages m
where m.role='assistant' and jsonb_typeof(m.metadata->'toolCalls')='array'
  and jsonb_path_exists(m.metadata,'$.toolCalls[*] ? (
    (@.tool == "read_my_memos" || @.tool == "read_my_emotions" || @.tool == "read_shared_agreements")
    && @.count.type() == "number" && @.count > 0)')
  and not exists(select from private.context_dependencies d where d.artifact_kind='agent_message'
    and d.artifact_id=m.id and d.dependency_kind='source')
on conflict (artifact_kind,artifact_id) do update set context_allowed=false where a.context_allowed;

-- Serializing the assistant row makes (owner, message, index) a durable,
-- single-use key. Both actions and the final state are in this transaction.
create function public.resolve_agent_draft(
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
     or p_action not in ('todo','wish_card','dismiss') then raise exception 'INVALID_INPUT'; end if;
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
  elsif p_action='wish_card' then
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
