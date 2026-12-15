begin;
set local lock_timeout='4s';


-- Only used when some candidates have lost permission. Walk the union of
-- their ancestors once, then propagate failures back to the affected roots.
create or replace function private.filter_chat_history(p_ids uuid[],p_owner uuid,p_rel uuid)
returns uuid[] language sql stable security definer set search_path='' as $$
 with recursive roots as materialized (
  select m.id,x.pos,a.artifact_id from unnest(p_ids) with ordinality x(id,pos)
  join public.agent_messages m on m.id=x.id and m.owner_id=p_owner and m.relationship_id=p_rel
  left join private.context_artifacts a on a.artifact_kind='agent_message' and a.artifact_id=m.id
  where not exists(select from private.legacy_context_blocks b where b.owner_id=p_owner
    and b.scene=case when a.artifact_id is null then 'personal_chat' else a.legacy_scene end)
 ), nodes(kind,id) as (
  select 'agent_message'::text,artifact_id from roots where artifact_id is not null
  union
  select d.dependency_table,d.dependency_id from nodes n cross join lateral (
    select dependency_table,dependency_id from private.context_dependencies
    where artifact_kind=n.kind and artifact_id=n.id and dependency_kind='artifact' offset 0
  ) d
 ), failed(kind,id) as (
  select kind,id from nodes n
  where not exists(select from private.context_artifacts a
    where a.artifact_kind=n.kind and a.artifact_id=n.id and a.context_allowed
      and not exists(select from private.legacy_context_blocks b where b.owner_id=a.owner_id and b.scene=a.legacy_scene) offset 0)
  or exists(select from private.context_dependencies d where d.artifact_kind=n.kind and d.artifact_id=n.id and (
       (d.dependency_kind='source' and not exists(select from private.source_revisions v
        where v.source_table=d.dependency_table and v.source_id=d.dependency_id and v.revision=d.dependency_version and not v.deleted))
    or (d.dependency_kind='memory' and not exists(select from private.memory_units m
        where m.id=d.dependency_id and m.version=d.dependency_version and private.memory_unit_valid(m.id)))
  ) offset 0)
  union
  select d.artifact_kind,d.artifact_id from failed f cross join lateral (
    select artifact_kind,artifact_id from private.context_dependencies
    where dependency_kind='artifact' and dependency_table=f.kind and dependency_id=f.id offset 0
  ) d where ((d.artifact_kind,d.artifact_id) in (select n.kind,n.id from nodes n)) is true
 )
 select array(select r.id from roots r where not exists(select from failed f where f.kind='agent_message' and f.id=r.artifact_id) order by r.pos)
$$;
revoke all on function private.filter_chat_history(uuid[],uuid,uuid) from public,anon,authenticated,service_role;


-- The snapshot persists references only. Reconstruct the digest from live,
-- authorization-checked messages so editing or removing a source always wins.
alter table private.chat_input_snapshots add column if not exists digest_ids uuid[] not null default '{}',
 add column if not exists expanded_history boolean not null default false;

create or replace function private.snapshot_chat_history(p_owner uuid,p_relationship uuid,p_thread uuid,p_expanded boolean)
returns uuid language plpgsql security definer set search_path='' as $$
declare
 ids uuid[] := '{}'; anchors uuid[] := '{}'; sid uuid;
 boundary_at timestamptz; boundary_id uuid;
 byte_budget int := case when p_expanded then 524288 else 147456 end;
 row_budget int := case when p_expanded then 3072 else 1024 end;
begin
 if p_thread is not null then
  if not exists(select from public.agent_threads where id=p_thread and relationship_id=p_relationship and owner_id=p_owner)
  then raise exception 'FORBIDDEN'; end if;
  -- Bound the DB-to-Agent payload separately from the final tokenizer budget.
  with tail as materialized (
    select id,created_at,octet_length(content)+12 as bytes
    from public.agent_messages where thread_id=p_thread and owner_id=p_owner and relationship_id=p_relationship
    order by created_at desc,id desc limit row_budget+1
  ), ranked as (
    select *,sum(bytes) over w as used,row_number() over w as pos
    from tail window w as (order by created_at desc,id desc)
  )
  select array_agg(id order by pos) filter(where used<=byte_budget and pos<=row_budget),
         max(created_at) filter(where used>byte_budget or pos>row_budget),
         (array_agg(id order by pos) filter(where used>byte_budget or pos>row_budget))[1]
  into ids,boundary_at,boundary_id from ranked;
  ids:=coalesce(ids,'{}');
  if boundary_id is not null then
    -- Cover the opening, decisions/corrections and the rest of the older
    -- conversation evenly, even if a single topic generated many messages.
    with older as (
      select id,created_at,role,content,
             ntile(64) over w as bucket,row_number() over w as pos
      from public.agent_messages where thread_id=p_thread and owner_id=p_owner and relationship_id=p_relationship
        and (created_at,id)<=(boundary_at,boundary_id)
      window w as (order by created_at,id)
    ), picked as (
      select distinct on(bucket) id,created_at from older
      order by bucket, (pos=1) desc,(role='user') desc,
               (left(content,240) ~ '决定|约好|改成|更正|不再|取消|别忘|记住|计划|担心|希望|因为') desc,
               least(octet_length(content),256) desc, created_at,id
    )
    select coalesce(array_agg(id order by created_at desc,id desc),'{}') into anchors from picked;
  end if;
  ids:=ids||anchors;
  if private.chat_history_valid(ids,p_owner,p_relationship) is not true then
    ids:=private.filter_chat_history(ids,p_owner,p_relationship);
    anchors:=array(select x from unnest(anchors) x where x=any(ids));
  end if;
 end if;
 insert into private.chat_input_snapshots(owner_id,relationship_id,thread_id,history_ids,digest_ids,expanded_history,membership_epoch,processing_epoch)
 values(p_owner,p_relationship,p_thread,ids,anchors,p_expanded,(select epoch from private.membership_epochs where relationship_id=p_relationship),
 coalesce((select epoch from private.processing_epochs where user_id=p_owner),0)) returning id into sid;
 return sid;
end $$;
revoke all on function private.snapshot_chat_history(uuid,uuid,uuid,boolean) from public,anon,authenticated,service_role;


create or replace function private.snapshot_chat_history(p_owner uuid,p_relationship uuid,p_thread uuid) returns uuid
language sql security definer set search_path='' as $$
 select private.snapshot_chat_history(p_owner,p_relationship,p_thread,false)
$$;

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
 -- A larger transport window is reserved for explicit requests to review the full thread.
 sid:=private.snapshot_chat_history(uid,p_relationship,p_thread,
   p_message ~* '((整个|全部|所有|完整|整段|所有的|全部的)(聊天|对话|记录|历史|谈话|过程|会话)|从头(到尾|回顾|总结|梳理|说起)|最开始|最早|最初|一直以来|(entire|whole) (thread|conversation|chat|history)|from the (start|beginning))');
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
 select coalesce(jsonb_agg(case when id=any(s.digest_ids)
     then jsonb_build_object('role',role,'content',left(content,320),'earlier',true)
     else jsonb_build_object('role',role,'content',content) end order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner and relationship_id=r.relationship_id and thread_id=s.thread_id;
 memories:='[]';
 if s.memory_snapshot is not null then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'updated_at',m.updated_at,'scope_type',m.scope_type,'owner_id',m.owner_id,'relationship_id',m.relationship_id,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared' else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where snap.id=s.memory_snapshot and snap.owner_id=p_owner;
 end if;
 return jsonb_build_object('history',history,'expanded_history',s.expanded_history,'confirmed_memories',memories,'mode',r.mode);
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
 -- Legacy messages have no node yet. Do not try to insert every prior
 -- message on every turn when only two new nodes are needed.
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id,legacy_scene)
 select 'agent_message',x.id,s.owner_id,s.relationship_id,'personal_chat'
 from unnest(s.history_ids) x(id)
 where not exists(select from private.context_artifacts c where c.artifact_kind='agent_message' and c.artifact_id=x.id)
 on conflict do nothing;
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id)
 values ('agent_message',u,s.owner_id,s.relationship_id),('agent_message',a,s.owner_id,s.relationship_id)
 on conflict do nothing;

 -- Newest first. Omit only edges already covered through a strictly newer
 -- selected parent. Reachability (including invalidation) stays identical,
 -- even for a legacy cycle. Always link the current user message directly.
 with inputs as materialized (
   select id,pos from unnest(s.history_ids) with ordinality x(id,pos)
 ), covered as (
   select distinct older.id from inputs newer
   join private.context_dependencies d on d.artifact_kind='agent_message' and d.artifact_id=newer.id
      and d.dependency_kind='artifact' and d.dependency_table='agent_message'
   join inputs older on older.id=d.dependency_id and older.pos>newer.pos
 )
 insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
 select 'agent_message',a,'artifact','agent_message',i.id from inputs i
 where not exists(select from covered c where c.id=i.id)
 union all select 'agent_message',a,'artifact','agent_message',u;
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

alter function public.begin_chat_request(uuid,uuid,uuid,text) set plan_cache_mode=force_generic_plan;
alter function public.chat_request_context(uuid,uuid,uuid) set plan_cache_mode=force_generic_plan;
commit;
