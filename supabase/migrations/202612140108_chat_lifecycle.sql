-- Serialize claim and deletion under the same fence as finish. User cancellation
-- can reserve an unclaimed key. Recovery must not cancel an already running key.
begin;
set local lock_timeout='5s';
create function public.recover_chat_request(p_request uuid,p_relationship uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare state jsonb;
begin
  state:=public.chat_request_status(p_request,p_relationship);
  if state->>'status'='missing' then
    -- Keep the owner lock held across the missing check and tombstone insert.
    -- Calling cancel_chat_request would try to upgrade the shared global fence.
    insert into private.chat_requests(owner_id,request_id,relationship_id,status,mode,lease_until,error_code)
    values(auth.uid(),p_request,p_relationship,'cancelled','stream',clock_timestamp(),'CANCELLED');
    return private.chat_request_result(auth.uid(),p_request);
  end if;
  return state;
end $$;
revoke all on function public.recover_chat_request(uuid,uuid) from public,anon,service_role;
grant execute on function public.recover_chat_request(uuid,uuid) to authenticated;

create or replace function public.delete_all_chat_threads(p_relationship uuid)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  perform private.lock_ai_state();
  if not exists (
    select 1
    from public.relationship_members rm
    where rm.user_id = auth.uid()
      and rm.relationship_id = p_relationship
  ) then
    raise exception 'FORBIDDEN';
  end if;
  -- A pending first turn has no thread row to cascade through.
  update private.chat_requests
    set status='cancelled',token=null,error_code='STALE_CONTEXT'
    where owner_id=auth.uid() and relationship_id=p_relationship and status='running';
  delete from public.agent_threads
  where relationship_id = p_relationship
    and owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed;
end;
$$;

create or replace function private.chat_history_valid(p_ids uuid[],p_owner uuid,p_rel uuid) returns boolean
language plpgsql stable security definer set search_path='' as $$
begin
 if coalesce(cardinality(p_ids),0)=0 then return true; end if;
 return (
 with recursive roots as (
   select x.id,m.id as found,c.artifact_id,c.context_allowed,c.legacy_scene
   from unnest(p_ids) x(id)
   left join public.agent_messages m on m.id=x.id and m.owner_id=p_owner and m.relationship_id=p_rel
   left join private.context_artifacts c on c.artifact_kind='agent_message' and c.artifact_id=x.id
 ), edges(kind,tbl,id,ver) as (
   -- Root assistant messages can be ancestors of other roots. Seed the
   -- union with distinct existing roots, so each parent is expanded once.
   select 'artifact'::text,'agent_message'::text,r.artifact_id,null::bigint
   from roots r where r.artifact_id is not null
   union
   select d.dependency_kind,d.dependency_table,d.dependency_id,d.dependency_version
   from edges e cross join lateral (
     -- Keep the indexed lookup correlated without a PL/pgSQL call per node.
     select dependency_kind,dependency_table,dependency_id,dependency_version
     from private.context_dependencies d
     where d.artifact_kind=e.tbl and d.artifact_id=e.id offset 0
   ) d where e.kind='artifact'
 )
 select not exists(select from roots r where r.found is null or context_allowed is false
  or exists(select from private.legacy_context_blocks b where b.owner_id=p_owner
   and b.scene=case when r.artifact_id is null then 'personal_chat' else r.legacy_scene end))
 and not exists(select from edges e where
  (e.kind='source' and not exists(select from private.source_revisions v where v.source_table=e.tbl and v.source_id=e.id and v.revision=e.ver and not v.deleted offset 0))
  or (e.kind='memory' and not exists(select from private.memory_units m where m.id=e.id and m.version=e.ver and private.memory_unit_valid(m.id) offset 0))
  or (e.kind='artifact' and not exists(select from private.context_artifacts c where c.artifact_kind=e.tbl and c.artifact_id=e.id and c.context_allowed
   and not exists(select from private.legacy_context_blocks b where b.owner_id=c.owner_id and b.scene=c.legacy_scene) offset 0))));
end $$;

create function private.checked_chat_input(p_owner uuid,p_request uuid,p_token uuid) returns private.chat_input_snapshots
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots;
begin
 perform private.lock_chat_owner(p_owner);
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request and token=p_token and status='running' and lease_until>clock_timestamp();
 if not found then raise exception 'FORBIDDEN'; end if;
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 if not found or s.expires_at<=clock_timestamp() or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=p_owner),0)
  or not exists(select 1 from private.membership_epochs where relationship_id=r.relationship_id and epoch=s.membership_epoch)
  or exists(select 1 from public.deletion_requests where user_id=p_owner)
  or not exists(select 1 from public.relationships rel join public.relationship_members m on m.relationship_id=rel.id where rel.id=r.relationship_id and rel.status='active' and m.user_id=p_owner)
  or private.memory_context_valid(s.memory_snapshot,p_owner) is not true
  or exists(select from jsonb_array_elements(s.tool_sources) x where not exists(
      select from private.source_revisions v where v.source_table=x->>'table'
        and v.source_id=(x->>'id')::uuid and v.revision=(x->>'revision')::bigint and not v.deleted))
  or private.chat_history_valid(s.history_ids,p_owner,r.relationship_id) is not true then raise exception 'STALE_CONTEXT'; end if;
 return s;
end $$;
revoke all on function private.checked_chat_input(uuid,uuid,uuid) from public,anon,authenticated,service_role;


create or replace function public.begin_chat_request(p_request uuid,p_relationship uuid,p_thread uuid,p_message text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); r private.chat_requests; memory jsonb; sid uuid; until_at timestamptz:=clock_timestamp()+interval '2 minutes';
begin
 perform private.lock_chat_owner(uid);
 if uid is null or p_request is null or p_message is null or length(btrim(p_message)) not between 1 and 2000
  or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 select * into r from private.chat_requests where owner_id=uid and request_id=p_request;
 if found then
  if r.relationship_id<>p_relationship or (r.input_hash is not null and
   (r.input_thread is distinct from p_thread or r.input_hash<>private.chat_input_hash(p_relationship,p_thread,p_message))) then raise exception 'REQUEST_MISMATCH'; end if;
  return public.chat_request_status(p_request,p_relationship)||jsonb_build_object('claimed',false);
 end if;
 -- Do not start another turn from the same tail, even on a second device.
 -- Expired or revoked inputs cannot commit, so release them on contention.
 if p_thread is not null then
   for r in select * from private.chat_requests where owner_id=uid and relationship_id=p_relationship
    and input_thread=p_thread and status='running' and lease_until>clock_timestamp()
   loop
     begin
       perform private.checked_chat_input(uid,r.request_id,r.token);
     exception when raise_exception then
       if sqlerrm not in ('STALE_CONTEXT','FORBIDDEN') then raise; end if;
       update private.chat_requests set status='cancelled',token=null,error_code='STALE_CONTEXT'
         where owner_id=uid and request_id=r.request_id and status='running';
       continue;
     end;
     insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,
       status,mode,lease_until,error_code)
     values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
       'failed','stream',clock_timestamp(),'THREAD_BUSY');
     return private.chat_request_result(uid,p_request)||jsonb_build_object('claimed',false);
   end loop;
 end if;
 sid:=private.snapshot_chat_history(uid,p_relationship,p_thread);
 -- An empty ledger cannot contribute any context. Check indexed metadata
 -- before running the profile, source and shared-consent projections.
 if exists(select from private.memory_units m where m.owner_id=uid and m.scope_type='personal'
    and m.confirmation_state='confirmed' and m.lifecycle_state='active')
    or exists(select from private.memory_units m where m.relationship_id=p_relationship and m.scope_type='shared'
    and m.confirmation_state='confirmed' and m.lifecycle_state='active') then
   memory:=private.capture_personal_memory(uid,p_relationship,'personal_chat',until_at);
 else
   memory:=jsonb_build_object('snapshot_id',null,'memories','[]'::jsonb);
 end if;
 update private.chat_input_snapshots set memory_snapshot=(memory->>'snapshot_id')::uuid,expires_at=until_at where id=sid;
 -- Charge exactly once in the same transaction as the first claim. Replays never charge.
 perform private.charge_ai();
 insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,mode,token,lease_until,snapshot_id)
 values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
  case when jsonb_array_length(memory->'memories')>0 then 'buffered' else 'stream' end,gen_random_uuid(),until_at,sid) returning * into r;
 return jsonb_build_object('status','running','claimed',true,'mode',r.mode,'token',r.token);
end $$;

create or replace function public.chat_request_context(p_owner uuid,p_request uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; history jsonb; memories jsonb;
begin
 s:=private.checked_chat_input(p_owner,p_request,p_token);
 select * into strict r from private.chat_requests where owner_id=p_owner and request_id=p_request;
 select coalesce(jsonb_agg(jsonb_build_object('role',role,'content',content) order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner;
 memories:='[]';
 if s.memory_snapshot is not null then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'updated_at',m.updated_at,'scope_type',m.scope_type,'owner_id',m.owner_id,'relationship_id',m.relationship_id,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared' else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where snap.id=s.memory_snapshot and snap.owner_id=p_owner;
 end if;
 return jsonb_build_object('history',history,'confirmed_memories',memories,'mode',r.mode);
end $$;

create or replace function public.chat_read_sources(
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
  perform private.checked_chat_input(uid,p_request,p_token);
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
  -- Keep the working set bounded even on repeated calls.
  update private.chat_input_snapshots set tool_sources=tool_sources || refs
    where id=r.snapshot_id and jsonb_array_length(tool_sources)+jsonb_array_length(refs)<=240;
  if not found then raise exception 'RATE_LIMITED'; end if;
  update private.chat_requests set mode='buffered' where owner_id=uid and request_id=p_request;
  return records;
end $$;

create or replace function private.save_chat_turn(p_snapshot uuid,p_user_text text,p_assistant_text text,p_metadata jsonb) returns uuid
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
 -- Baseline preferences are injected into the prompt. Other candidates
 -- become dependencies only if the recall tool returned them to the model.
 -- The server supplies the union of all hits, and the snapshot owns versions.
 if exists(select from jsonb_array_elements(p_metadata->'recalledMemories') hit
    where not exists(select from private.memory_context_snapshots snap
      cross join jsonb_array_elements(snap.items) item
      where snap.id=s.memory_snapshot and snap.owner_id=s.owner_id
        and item->>'id'=hit->>'id')) then
   raise exception 'STALE_CONTEXT';
 end if;
 if s.memory_snapshot is not null then
   insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
   select 'agent_message',a,'memory','memory_units',(x->>'id')::uuid,(x->>'version')::bigint
   from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x
   where snap.id=s.memory_snapshot and snap.owner_id=s.owner_id and (
     exists(select from private.memory_sources ms where ms.memory_id=(x->>'id')::uuid
       and ms.source_table='profile_entries')
     or exists(select from jsonb_array_elements(p_metadata->'recalledMemories') hit where hit->>'id'=x->>'id'));
 end if;
 update private.chat_input_snapshots set result_thread=tid,result_user=u,result_assistant=a where id=s.id;
 return tid;
end $$;

drop function private.chat_edges(text,uuid);
alter function public.begin_chat_request(uuid,uuid,uuid,text) set plan_cache_mode=force_generic_plan;
alter function public.chat_request_context(uuid,uuid,uuid) set plan_cache_mode=force_generic_plan;
commit;
