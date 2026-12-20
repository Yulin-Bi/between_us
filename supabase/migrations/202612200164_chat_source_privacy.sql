-- Keep IDs in the private dependency graph, never in new public reply metadata.
begin;
set local lock_timeout='4s';
select private.lock_ai_state();
CREATE OR REPLACE FUNCTION private.save_chat_turn(p_snapshot uuid, p_user_text text, p_assistant_text text, p_metadata jsonb)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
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
  (u,tid,s.relationship_id,s.owner_id,'user',p_user_text,t,null),(a,tid,s.relationship_id,s.owner_id,'assistant',p_assistant_text,t+interval '1 microsecond',case when p_metadata ? 'recalledMemories' then
     jsonb_set(p_metadata,'{recalledMemories}','[]'::jsonb) else p_metadata end);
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
end $function$
;

revoke all on function private.save_chat_turn(uuid,text,text,jsonb) from public,anon,authenticated,service_role;
commit;
