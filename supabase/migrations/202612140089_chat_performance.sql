-- 089. Same global fence as lock_ai_state. Unrelated chat owners may now
-- share the fence. Revocation, source edits and all destructive writes remain exclusive.
begin;
create index if not exists context_dependencies_artifact on private.context_dependencies(artifact_kind,artifact_id);
create index if not exists chat_requests_snapshot on private.chat_requests(snapshot_id) where snapshot_id is not null;
create index if not exists chat_requests_assistant on private.chat_requests(result_assistant) where result_assistant is not null;
create index if not exists chat_requests_user_message on private.chat_requests(result_user) where result_user is not null;
create index if not exists chat_requests_thread on private.chat_requests(result_thread) where result_thread is not null;
create index if not exists chat_requests_relationship on private.chat_requests(relationship_id);
create index if not exists chat_input_expiry on private.chat_input_snapshots(expires_at);
create index if not exists memory_context_expiry on private.memory_context_snapshots(expires_at);
create index if not exists plaza_hidden_post_fk on public.plaza_hidden_posts(post_id);
create index if not exists ai_permissions_due on public.ai_permissions(next_run_at,owner_id,scope) where enabled and auto_enabled;
create index if not exists source_origin_cursor on private.source_revisions(owner_id,origin_at,source_table,source_id) where not deleted;
do $$ begin
 if to_regclass('private.openjiuwen_memory_vectors') is not null then
  execute 'create index if not exists memory_vectors_doc_id on private.openjiuwen_memory_vectors(doc_id)';
 end if;
end $$;
-- Remove only exact duplicates verified against another valid, compatible index.
do $$ declare idx regclass; begin
 for idx in
 select i.indexrelid from pg_catalog.pg_index i
 join pg_catalog.pg_class c on c.oid=i.indexrelid
 where c.relnamespace in ('private'::regnamespace,'public'::regnamespace) and c.relname in (
 'idx_agent_threads_owner_rel_created',
 'idx_drift_bottles_sender',
 'idx_memory_comp_deps_input_id',
 'idx_memory_suppressions_owner_source',
 'idx_openjiuwen_vec_collection_doc',
 'idx_plaza_comments_post_created',
 'idx_plaza_hidden_user_post',
 'idx_plaza_likes_user',
 'idx_private_notes_owner_rel_created',
 'idx_proposal_votes_proposal',
 'idx_wish_cards_rel_created',
 'idx_wish_replies_card_created')
 and not (i.indisunique or i.indisprimary or i.indisreplident or i.indisclustered)
 and not exists(select from pg_catalog.pg_constraint where conindid=i.indexrelid)
 and exists(select from pg_catalog.pg_index x join pg_catalog.pg_class k on k.oid=x.indexrelid
 where x.indrelid=i.indrelid and x.indexrelid<>i.indexrelid and k.relam=c.relam and x.indisvalid and x.indisready
 and x.indkey=i.indkey and x.indclass=i.indclass and x.indcollation=i.indcollation and x.indoption=i.indoption
 and x.indnkeyatts=i.indnkeyatts and x.indexprs is null and i.indexprs is null and x.indpred is null and i.indpred is null)
 loop execute format('drop index %s',idx); end loop;
end $$;

create function private.lock_chat_owner(p_owner uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 if p_owner is null then raise exception 'FORBIDDEN'; end if;
 perform pg_catalog.pg_advisory_xact_lock_shared(1429627981,0);
 perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_owner::text,314159));
end $$;
create function private.chat_insert_gate() returns trigger language plpgsql security definer set search_path='' as $$
begin perform pg_catalog.pg_advisory_xact_lock_shared(1429627981,0);return null;end $$;
do $$ declare t text; begin
 foreach t in array array['agent_messages','agent_threads'] loop
   execute format('drop trigger context_write_gate on public.%I',t);
   execute format('create trigger context_write_gate before update or delete on public.%I for each statement execute function private.ai_write_gate()',t);
   execute format('create trigger chat_insert_gate before insert on public.%I for each statement execute function private.chat_insert_gate()',t);
 end loop;
end $$;

-- Validate the union of all ancestors once per snapshot. Missing legacy roots
-- have the same fallback as context_allowed; missing parent artifacts always fail.
-- Each saved answer references at most ten previous messages plus its facts.
-- A function boundary prevents PostgreSQL multiplying the average fanout of
-- unrelated (large) artifacts across every recursive step.
create function private.chat_edges(k text, aid uuid)
returns setof private.context_dependencies rows 12
language sql stable security definer set search_path='' as $$
 select * from private.context_dependencies where artifact_kind=k and artifact_id=aid;
$$;
revoke all on function private.chat_edges(text,uuid) from public,anon,authenticated,service_role;
create function private.chat_history_valid(p_ids uuid[],p_owner uuid,p_rel uuid) returns boolean
language sql stable security definer set search_path='' as $$
 with recursive roots as (
   select x.id,m.id as found,c.artifact_id,c.context_allowed,c.legacy_scene
   from unnest(p_ids) x(id)
   left join public.agent_messages m on m.id=x.id and m.owner_id=p_owner and m.relationship_id=p_rel
   left join private.context_artifacts c on c.artifact_kind='agent_message' and c.artifact_id=x.id
 ), edges(kind,tbl,id,ver) as (
   select d.dependency_kind,d.dependency_table,d.dependency_id,d.dependency_version
   from roots r cross join lateral private.chat_edges('agent_message',r.artifact_id) d
   union
   select d.dependency_kind,d.dependency_table,d.dependency_id,d.dependency_version
   from edges e cross join lateral private.chat_edges(e.tbl,e.id) d where e.kind='artifact'
 )
 select not exists(select from roots r where found is null or context_allowed is false
  or exists(select from private.legacy_context_blocks b where b.owner_id=p_owner
   and b.scene=case when r.artifact_id is null then 'personal_chat' else r.legacy_scene end))
 and not exists(select from edges e where
  (e.kind='source' and not exists(select from private.source_revisions v where v.source_table=e.tbl and v.source_id=e.id and v.revision=e.ver and not v.deleted offset 0))
  or (e.kind='memory' and not exists(select from private.memory_units m where m.id=e.id and m.version=e.ver and private.memory_unit_valid(m.id) offset 0))
  or (e.kind='artifact' and not exists(select from private.context_artifacts c where c.artifact_kind=e.tbl and c.artifact_id=e.id and c.context_allowed
   and not exists(select from private.legacy_context_blocks b where b.owner_id=c.owner_id and b.scene=c.legacy_scene) offset 0)));
$$;
create function private.snapshot_chat_history(p_owner uuid,p_relationship uuid,p_thread uuid) returns uuid
language plpgsql security definer set search_path='' as $$
declare ids uuid[]; sid uuid;
begin
 -- Caller has the owner lock and checked active membership and deletion.
 if p_thread is not null and not exists(select from public.agent_threads where id=p_thread and relationship_id=p_relationship and owner_id=p_owner)
 then raise exception 'FORBIDDEN'; end if;
 ids:=array(select id from public.agent_messages where owner_id=p_owner and relationship_id=p_relationship and thread_id=p_thread
             order by created_at desc,id desc limit 10);
 if private.chat_history_valid(ids,p_owner,p_relationship) is not true then
   ids:=array(select id from public.agent_messages where owner_id=p_owner and relationship_id=p_relationship and thread_id=p_thread
       and private.context_allowed('agent_message',id,p_owner,'personal_chat') order by created_at desc,id desc limit 10);
 end if;
 insert into private.chat_input_snapshots(owner_id,relationship_id,thread_id,history_ids,membership_epoch,processing_epoch)
 values(p_owner,p_relationship,p_thread,ids,(select epoch from private.membership_epochs where relationship_id=p_relationship),
 coalesce((select epoch from private.processing_epochs where user_id=p_owner),0)) returning id into sid;
 return sid;
end $$;
revoke all on function private.snapshot_chat_history(uuid,uuid,uuid),private.chat_history_valid(uuid[],uuid,uuid),
 private.lock_chat_owner(uuid),private.chat_insert_gate() from public,anon,authenticated,service_role;

create or replace function public.chat_request_status(p_request uuid,p_relationship uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();
begin
 perform private.lock_chat_owner(uid);
 if uid is null or not private.is_member(p_relationship) or exists(select 1 from public.deletion_requests where user_id=uid)
  or exists(select 1 from private.chat_requests where owner_id=uid and request_id=p_request and relationship_id<>p_relationship) then raise exception 'FORBIDDEN'; end if;
 update private.chat_requests set status='failed',token=null,error_code='REQUEST_EXPIRED'
 where owner_id=uid and request_id=p_request and status='running' and lease_until<=clock_timestamp();
 return private.chat_request_result(uid,p_request);
end $$;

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
 sid:=private.snapshot_chat_history(uid,p_relationship,p_thread);
 memory:=private.capture_personal_memory(uid,p_relationship,'personal_chat',until_at);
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
 perform private.lock_chat_owner(p_owner);
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request and token=p_token and status='running' and lease_until>clock_timestamp();
 if not found then raise exception 'FORBIDDEN'; end if;
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 if not found or s.expires_at<=clock_timestamp() or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=p_owner),0)
  or not exists(select 1 from private.membership_epochs where relationship_id=r.relationship_id and epoch=s.membership_epoch)
  or exists(select 1 from public.deletion_requests where user_id=p_owner)
  or not exists(select 1 from public.relationships rel join public.relationship_members m on m.relationship_id=rel.id where rel.id=r.relationship_id and rel.status='active' and m.user_id=p_owner)
  or private.memory_context_valid(s.memory_snapshot,p_owner) is not true
  or private.chat_history_valid(s.history_ids,p_owner,r.relationship_id) is not true then raise exception 'STALE_CONTEXT'; end if;
 select coalesce(jsonb_agg(jsonb_build_object('role',role,'content',content) order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner;
 memories:='[]';
 if s.memory_snapshot is not null then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared' else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where snap.id=s.memory_snapshot and snap.owner_id=p_owner;
 end if;
 return jsonb_build_object('history',history,'confirmed_memories',memories,'mode',r.mode);
end $$;

create or replace function public.finish_chat_request(p_owner uuid,p_request uuid,p_token uuid,p_message text,p_answer text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; tid uuid;
begin
 perform private.lock_chat_owner(p_owner);
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request for update;
 if not found or r.token is distinct from p_token then raise exception 'FORBIDDEN'; end if;
 if r.status='completed' then return private.chat_request_result(p_owner,p_request); end if;
 if r.status<>'running' or r.lease_until<=clock_timestamp() or r.input_hash<>private.chat_input_hash(r.relationship_id,r.input_thread,p_message) then raise exception 'STALE_CONTEXT'; end if;
 tid:=public.save_chat_with_context(r.snapshot_id,p_message,p_answer);
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 update private.chat_requests set status='completed',result_thread=tid,result_user=s.result_user,result_assistant=s.result_assistant where owner_id=p_owner and request_id=p_request;
 return private.chat_request_result(p_owner,p_request);
end $$;

create or replace function public.save_chat_with_context(p_snapshot uuid,p_user_text text,p_assistant_text text) returns uuid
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
 then raise exception 'STALE_CONTEXT'; end if;
 tid:=s.thread_id;
 if tid is null then insert into public.agent_threads(relationship_id,owner_id) values(s.relationship_id,s.owner_id) returning id into tid;
 elsif not exists(select 1 from public.agent_threads where id=tid and owner_id=s.owner_id and relationship_id=s.relationship_id) then raise exception 'FORBIDDEN'; end if;
 insert into public.agent_messages(id,thread_id,relationship_id,owner_id,role,content,created_at) values
  (u,tid,s.relationship_id,s.owner_id,'user',p_user_text,t),(a,tid,s.relationship_id,s.owner_id,'assistant',p_assistant_text,t+interval '1 microsecond');
 insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id,legacy_scene)
 select 'agent_message',id,s.owner_id,s.relationship_id,'personal_chat' from public.agent_messages where id=any(s.history_ids) on conflict do nothing;
 perform private.record_context('agent_message',u,s.owner_id,s.relationship_id,'[]');
 perform private.record_context('agent_message',a,s.owner_id,s.relationship_id,'[]',s.history_ids||array[u]);
 perform private.attach_memory_context('agent_message',a,s.memory_snapshot);
 update private.chat_input_snapshots set result_thread=tid,result_user=u,result_assistant=a where id=s.id;
 return tid;
end $$;

create or replace function public.chat_threads_overview(p_relationship uuid)
returns table(
  thread_id uuid,
  created_at timestamptz,
  message_count bigint,
  title text,
  last_message text
)
language sql
stable
security definer
set search_path = ''
as $$
 with threads as materialized (
  select * from public.agent_threads t where t.owner_id=(select auth.uid()) and t.relationship_id=p_relationship
   and (select private.is_member(p_relationship))
  order by created_at desc,id desc limit 30
 )
 select t.id,t.created_at,
 (select count(*) from public.agent_messages m where m.thread_id=t.id and m.owner_id=t.owner_id and m.relationship_id=t.relationship_id),
 (select left(m.content,80) from public.agent_messages m where m.thread_id=t.id and m.owner_id=t.owner_id and m.relationship_id=t.relationship_id
   and m.role='user' order by m.created_at,m.id limit 1),
 (select left(m.content,80) from public.agent_messages m where m.thread_id=t.id and m.owner_id=t.owner_id and m.relationship_id=t.relationship_id
   order by m.created_at desc,m.id desc limit 1)
 from threads t order by t.created_at desc,t.id desc;
$$;
notify pgrst,'reload schema';
commit;
