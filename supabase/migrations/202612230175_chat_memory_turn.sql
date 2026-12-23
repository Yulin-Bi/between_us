-- Manual chat memory is opt-in and scoped to this account and relationship.
-- Keep standalone recall, review, mediation and the existing extraction
-- sources separate. Only the trusted finish RPC can commit a requested write.
begin;
set local lock_timeout='4s';
select private.lock_ai_state();
alter table private.chat_input_snapshots add column chat_memory_version bigint;


create or replace function public.begin_chat_request(p_request uuid,p_relationship uuid,p_thread uuid,p_message text,p_context jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); r private.chat_requests; memory jsonb; refs jsonb; scope_id uuid; sid uuid; grant_version bigint; chat_refs jsonb; until_at timestamptz:=clock_timestamp()+interval '2 minutes';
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
 if p_context is not null and (p_context->'history') is distinct from 'true'::jsonb then
   if p_thread is not null and not exists(select from public.agent_threads where id=p_thread
      and owner_id=uid and relationship_id=p_relationship) then raise exception 'FORBIDDEN'; end if;
   sid:=private.snapshot_chat_history(uid,p_relationship,null,false);
   update private.chat_input_snapshots set thread_id=p_thread where id=sid;
 else
 sid:=private.snapshot_chat_history(uid,p_relationship,p_thread,
   p_message ~* '((整个|全部|所有|完整|整段|所有的|全部的)(聊天|对话|记录|历史|谈话|过程|会话)|从头(到尾|回顾|总结|梳理|说起)|最开始|最早|最初|一直以来|(entire|whole) (thread|conversation|chat|history)|from the (start|beginning))');
 end if;
 if p_context is not null then
   refs:=private.scoped_chat_refs(uid,p_relationship,p_context);
   if jsonb_array_length(refs)>0 then
     insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at)
       values(uid,p_relationship,'personal_chat',refs,until_at) returning id into scope_id;
   end if;
   memory:=jsonb_build_object('snapshot_id',scope_id,'memories',refs);
 else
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
 end if;
 -- Snapshot the version even on an empty ledger. A later opt-in must not
 -- retroactively permit a write on an older or explicitly limited turn.
 if p_context is null or p_context->'personal'='true'::jsonb then
   select version into grant_version from private.chat_memory_settings where owner_id=uid and enabled;
 end if;
 if grant_version is not null then
   -- A separate page avoids displacing any of the 32 original portrait slots.
   select jsonb_agg(jsonb_build_object('id',c.id,'version',c.version) order by c.updated_at desc,c.id)
   into chat_refs from (
     select m.id,m.version,m.updated_at from private.memory_units m
     cross join lateral (
       select 1 where private.chat_memory_allowed(m.id,uid,p_relationship)
         and private.memory_unit_valid(m.id) offset 0
     ) allowed
     where m.owner_id=uid and m.relationship_id=p_relationship and m.scope_type='personal'
       and m.context_tag='chat' and m.confirmation_state='confirmed' and m.lifecycle_state='active'
     order by m.updated_at desc,m.id limit 32
   ) c;
   if chat_refs is not null then
     scope_id:=(memory->>'snapshot_id')::uuid;
     if scope_id is null then
       insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at)
         values(uid,p_relationship,'personal_chat',chat_refs,until_at) returning id into scope_id;
       memory:=jsonb_build_object('snapshot_id',scope_id,'memories',chat_refs);
     else
       update private.memory_context_snapshots set items=items||chat_refs where id=scope_id;
     end if;
   end if;
 end if;
 update private.chat_input_snapshots set chat_memory_version=grant_version,memory_snapshot=(memory->>'snapshot_id')::uuid,expires_at=until_at,
   allow_personal_recall=p_context is null or coalesce(p_context->'personal'='true'::jsonb,false),
   allow_shared_recall=p_context is null or coalesce(p_context->'shared'='true'::jsonb,false)
 where id=sid;
 -- Chat has bounded admission and leaves other features' AI allowance intact.
 insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,mode,token,lease_until,snapshot_id)
 values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
  case when grant_version is not null or jsonb_array_length(memory->'memories')>0 then 'buffered' else 'stream' end,gen_random_uuid(),until_at,sid) returning * into r;
 return jsonb_build_object('status','running','claimed',true,'mode',r.mode,'token',r.token);
end $$;

create or replace function public.chat_request_context(p_owner uuid,p_request uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; history jsonb; memories jsonb;
begin
 s:=private.checked_chat_input(p_owner,p_request,p_token);
 if s.chat_memory_version is not null and not exists(
    select from private.chat_memory_settings where owner_id=p_owner and enabled and version=s.chat_memory_version
 ) then raise exception 'STALE_CONTEXT'; end if;
 select * into strict r from private.chat_requests where owner_id=p_owner and request_id=p_request;
 select coalesce(jsonb_agg(case when id=any(s.digest_ids)
     then jsonb_build_object('role',role,'content',private.chat_history_excerpt(content),'earlier',true)
     else jsonb_build_object('role',role,'content',content) end order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner and relationship_id=r.relationship_id and thread_id=s.thread_id;
 memories:='[]';
 if s.memory_snapshot is not null then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'updated_at',m.updated_at,'scope_type',m.scope_type,'owner_id',m.owner_id,'relationship_id',m.relationship_id,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared'
       when m.context_tag='chat' and s.chat_memory_version is not null
         and private.chat_memory_allowed(m.id,p_owner,s.relationship_id) then 'chat'
       else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where snap.id=s.memory_snapshot and snap.owner_id=p_owner;
 end if;
 return jsonb_build_object('history',history,'expanded_history',s.expanded_history,'chat_memory_version',s.chat_memory_version,'confirmed_memories',memories,'mode',r.mode);
end $$;

create or replace function public.extend_chat_recall(
  p_owner uuid, p_relationship uuid, p_request uuid, p_token uuid, p_candidates jsonb
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  s private.chat_input_snapshots;
  m private.memory_units;
  prior jsonb;
  additions jsonb := '[]';
  result jsonb := '[]';
  personal_enabled boolean;
  chat_enabled boolean:=false;
  shared_enabled boolean;
  seen_personal int := 0;
  seen_shared int := 0;
  kept_personal int := 0;
  kept_shared int := 0;
  body text;
  ref jsonb;
begin
  if p_owner is null or p_relationship is null or (p_request is null) <> (p_token is null)
    then raise exception 'FORBIDDEN'; end if;
  if jsonb_typeof(p_candidates) is distinct from 'array' or jsonb_array_length(p_candidates) > 24
    then raise exception 'INVALID_INPUT'; end if;

  if p_request is null then
    -- The standalone recall endpoint does not persist an assistant answer.
    perform private.lock_chat_owner(p_owner);
    if exists (select from public.deletion_requests where user_id = p_owner)
      or not exists (select from public.relationships r join public.relationship_members rm on rm.relationship_id = r.id
                     where r.id = p_relationship and r.status = 'active' and rm.user_id = p_owner)
      then raise exception 'FORBIDDEN'; end if;
  else
    -- Serializes parallel recalls and commits for this account. Recheck every
    -- existing source, epoch, history entry, lease and version before extending.
    s := private.checked_chat_input(p_owner, p_request, p_token);
    if s.relationship_id is distinct from p_relationship or s.owner_id is distinct from p_owner
      then raise exception 'FORBIDDEN'; end if;
    if s.memory_snapshot is null then return result; end if;
    select items into prior from private.memory_context_snapshots
      where id = s.memory_snapshot and owner_id = p_owner and relationship_id = p_relationship
        and scene = 'personal_chat' and expires_at > clock_timestamp()
      for update;
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;

  personal_enabled := exists (select from private.memory_consents
    where owner_id = p_owner and relationship_id is null and purpose = 'source_memory' and enabled);
  shared_enabled := (select count(*) = 2
    from private.memory_consents c
    join private.membership_epochs e on e.relationship_id = c.relationship_id and e.epoch = c.membership_epoch
    join public.relationship_members rm on rm.relationship_id = c.relationship_id and rm.user_id = c.owner_id
    where c.relationship_id = p_relationship and c.purpose = 'space_memory' and c.enabled
      and not exists (select from public.deletion_requests d where d.user_id = c.owner_id));

  if p_request is not null then
    personal_enabled := personal_enabled and s.allow_personal_recall;
    chat_enabled := s.allow_personal_recall and s.chat_memory_version is not null and exists(
      select from private.chat_memory_settings where owner_id=p_owner and enabled and version=s.chat_memory_version
    );
    shared_enabled := shared_enabled and s.allow_shared_recall;
  end if;

  for m in
    with hints as materialized (
      select (x->>'id')::uuid as id, (x->>'version')::bigint as ver, min(ord) as pos
      from jsonb_array_elements(p_candidates) with ordinality h(x, ord)
      group by 1, 2
    )
    select u.* from hints h join private.memory_units u on u.id = h.id and u.version = h.ver
    where u.confirmation_state = 'confirmed' and u.lifecycle_state = 'active' and u.content is not null
      and (p_request is null or (u.created_at <= s.created_at and u.updated_at <= s.created_at))
      and ((u.scope_type = 'personal' and (personal_enabled or (chat_enabled and u.context_tag='chat')) and u.owner_id = p_owner
            and (u.relationship_id is null or u.relationship_id = p_relationship))
        or (u.scope_type = 'shared' and shared_enabled and u.relationship_id = p_relationship))
    order by h.pos
  loop
    if m.scope_type = 'personal' then
      seen_personal := seen_personal + 1;
      continue when seen_personal > 12 or kept_personal >= 6;
    else
      seen_shared := seen_shared + 1;
      continue when seen_shared > 12 or kept_shared >= 6;
    end if;
    ref := jsonb_build_object('id',m.id,'version',m.version);
    if p_request is not null and not prior @> jsonb_build_array(ref)
       and jsonb_array_length(prior) + jsonb_array_length(additions) >= (case when chat_enabled then 149 else 117 end) then continue; end if;

    -- Match chat_recall_ledger, including indirect source scopes. Explicit
    -- profile answers are carried separately and cannot enter via a vector.
    continue when exists (select from private.memory_sources ms where ms.memory_id = m.id and ms.source_table = 'profile_entries');
    continue when private.memory_unit_valid(m.id) is not true;
    if m.scope_type = 'personal' then
      if m.context_tag='chat' and exists(
         select from private.memory_sources where memory_id=m.id and source_table='agent_messages'
      ) then
        continue when chat_enabled is not true
          or private.chat_memory_allowed(m.id,p_owner,p_relationship) is not true;
      else
        continue when personal_enabled is not true
          or private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat') is not true;
      end if;
      body := m.content;
      kept_personal := kept_personal + 1;
    else
      body := private.format_validated_shared_memory(m);
      continue when body is null;
      kept_shared := kept_shared + 1;
    end if;
    if p_request is not null and not prior @> jsonb_build_array(ref) then
      additions := additions || jsonb_build_array(ref);
    end if;
    result := result || jsonb_build_array(jsonb_build_object(
      'id',m.id, 'version',m.version, 'updated_at',m.updated_at, 'scope_type',m.scope_type,
      'owner_id',m.owner_id, 'relationship_id',m.relationship_id, 'content',body,
      'field',case when m.scope_type = 'shared' then 'shared'
          when chat_enabled and m.context_tag='chat'
            and private.chat_memory_allowed(m.id,p_owner,p_relationship) then 'chat'
          else 'inferred' end
    ));
  end loop;

  if p_request is not null and additions <> '[]'::jsonb then
    update private.memory_context_snapshots set items = prior || additions
      where id = s.memory_snapshot and owner_id = p_owner and relationship_id = p_relationship
        and items = prior and expires_at > clock_timestamp();
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;
  return result;
end $$;

-- Chat quotes are not uploaded to the embedding service. Search beyond the
-- first page only inside this live chat grant. The normal late-hit path
-- still owns version checks and attaches the selected IDs to this snapshot.
create function public.find_chat_memory(
 p_owner uuid,p_relationship uuid,p_request uuid,p_token uuid,p_terms text[]
) returns jsonb language plpgsql security definer set search_path='' as $$
declare s private.chat_input_snapshots; prior jsonb; hints jsonb;
begin
 s:=private.checked_chat_input(p_owner,p_request,p_token);
 if p_owner is distinct from s.owner_id or p_relationship is distinct from s.relationship_id
   then raise exception 'FORBIDDEN'; end if;
 if p_terms is null or array_ndims(p_terms) is distinct from 1 or cardinality(p_terms) not between 1 and 5
   or exists(select from unnest(p_terms) t where t is null or length(btrim(t)) not between 2 and 64
       or t !~ '[^[:space:]]') then raise exception 'INVALID_INPUT'; end if;
 if not s.allow_personal_recall or s.chat_memory_version is null or s.memory_snapshot is null then return '[]'::jsonb; end if;
 if not exists(select from private.chat_memory_settings g where g.owner_id=p_owner
      and g.enabled and g.version=s.chat_memory_version) then raise exception 'STALE_CONTEXT'; end if;
 select items into prior from private.memory_context_snapshots where id=s.memory_snapshot
   and owner_id=p_owner and relationship_id=p_relationship and scene='personal_chat' and expires_at>clock_timestamp();
 if not found then raise exception 'STALE_CONTEXT'; end if;

 with terms as materialized (
    select lower(btrim(term)) keyword,min(pos) pos from unnest(p_terms) with ordinality t(term,pos) group by 1
 ), seen as materialized (
    select (x->>'id')::uuid id from jsonb_array_elements(prior) x
 ), matches as (
    select m.id,m.version,m.updated_at,h.first_match,h.hits
    from private.memory_units m
    cross join lateral (
       select min(pos) first_match,count(*) hits from terms where strpos(lower(m.content),keyword)>0
    ) h
    where m.owner_id=p_owner and m.relationship_id=p_relationship and m.scope_type='personal'
      and m.context_tag='chat' and m.lifecycle_state='active' and m.confirmation_state='confirmed'
      and m.created_at<=s.created_at and m.updated_at<=s.created_at
      and h.hits>0 and not exists(select from seen where seen.id=m.id)
    order by h.first_match,h.hits desc,m.updated_at desc,m.id limit 12
 )
 select coalesce(jsonb_agg(jsonb_build_object('id',id,'version',version)
     order by first_match,hits desc,updated_at desc,id),'[]') into hints from matches;
 if hints='[]'::jsonb then return hints; end if;
 return public.extend_chat_recall(p_owner,p_relationship,p_request,p_token,hints);
end $$;
revoke all on function public.find_chat_memory(uuid,uuid,uuid,uuid,text[]) from public,anon,authenticated;
grant execute on function public.find_chat_memory(uuid,uuid,uuid,uuid,text[]) to service_role;

-- The service supplies a verified quote, never model-authored replacement
-- text. Apply only after save_chat_turn has revalidated every dependency.
-- Any error rolls back both messages, memory writes and request settlement.
create function private.apply_chat_memory(s private.chat_input_snapshots,p_message text,p_action jsonb)
returns void language plpgsql security definer set search_path='' as $$
declare
 op text:=p_action->>'op';
 body text:=btrim(p_action->>'quote');
 target uuid;
 prior_version bigint;
 matching uuid;
begin
 if not s.allow_personal_recall or s.chat_memory_version is null or s.result_user is null
   or not exists(select from private.chat_memory_settings g
     where g.owner_id=s.owner_id and g.enabled and g.version=s.chat_memory_version)
   or p_action->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
 then raise exception 'STALE_CONTEXT'; end if;
 if jsonb_typeof(p_action) is distinct from 'object'
   or op is null or op not in ('remember','update','forget')
   or jsonb_typeof(p_action->'quote') is distinct from 'string'
   or length(body) not between 1 and 300 or body !~ '[^[:space:]]'
   or strpos(p_message,body)=0
   or p_action-array['op','quote','target','version','grantVersion']<>'{}'::jsonb
 then raise exception 'INVALID_INPUT'; end if;

 if op='remember' then
   if p_action->>'target' is not null or p_action->>'version' is not null
   then raise exception 'INVALID_INPUT'; end if;
 else
   -- A client or model cannot target arbitrary items by ID, including an
   -- otherwise valid portrait, a shared fact, or an out-of-scope chat.
   if jsonb_typeof(p_action->'target') is distinct from 'string'
     or jsonb_typeof(p_action->'version') is distinct from 'number'
     or p_action->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
     or p_action->>'version' !~ '^[1-9][0-9]{0,17}$'
   then raise exception 'INVALID_INPUT'; end if;
   target:=(p_action->>'target')::uuid;
   prior_version:=(p_action->>'version')::bigint;
   if not exists(select from private.memory_context_snapshots snap
       where snap.id=s.memory_snapshot and snap.scene='personal_chat'
         and snap.owner_id=s.owner_id and snap.relationship_id=s.relationship_id
         and snap.expires_at>clock_timestamp()
         and snap.items @> jsonb_build_array(jsonb_build_object('id',target,'version',prior_version)))
     or not exists(select from private.memory_units m where m.id=target and m.version=prior_version
       and m.context_tag='chat' and m.owner_id=s.owner_id and m.relationship_id=s.relationship_id
       and m.scope_type='personal' and m.lifecycle_state='active' and m.confirmation_state='confirmed'
       and private.chat_memory_allowed(m.id,s.owner_id,s.relationship_id) and private.memory_unit_valid(m.id))
   then raise exception 'STALE_CONTEXT'; end if;
 end if;

 if op<>'forget' and private.chat_memory_duplicate(s.owner_id,s.relationship_id,body) then
   select m.id into matching from private.memory_units m
    where m.owner_id=s.owner_id and m.relationship_id=s.relationship_id and m.context_tag='chat'
      and m.scope_type='personal' and m.lifecycle_state='active' and m.confirmation_state='confirmed'
      and lower(btrim(m.content))=lower(body)
      and private.chat_memory_allowed(m.id,s.owner_id,s.relationship_id) and private.memory_unit_valid(m.id)
    limit 1;
   -- A prior suppression is not a successful save. Never report a dormant
   -- item as remembered or retire an update target when the new text is blocked.
   if matching is null then raise exception 'STALE_CONTEXT'; end if;
 end if;
 if target is not null and target is distinct from matching then
   perform private.retire_chat_memory(s.owner_id,target,prior_version,op='forget');
 end if;
 if op='forget' then
   -- The request itself can repeat the sensitive value. Keep both messages
   -- in the transcript, but never feed this turn back through thread history.
   update private.context_artifacts set context_allowed=false
     where artifact_kind='agent_message' and owner_id=s.owner_id
       and artifact_id in (s.result_user,s.result_assistant);
 elsif matching is not null then
   -- Duplicate saves have no new source row. Bind the new utterance to the
   -- existing version so retirement hides it as well as the original quote.
   insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,
     dependency_table,dependency_id,dependency_version)
   select 'agent_message',s.result_user,'memory','memory_units',id,version
     from private.memory_units where id=matching;
 else
   matching:=private.record_chat_memory(s.owner_id,s.relationship_id,s.result_user,body);
   if matching is null or private.chat_memory_allowed(matching,s.owner_id,s.relationship_id) is not true
      or private.memory_unit_valid(matching) is not true then raise exception 'STALE_CONTEXT'; end if;
 end if;
end $$;
revoke all on function private.apply_chat_memory(private.chat_input_snapshots,text,jsonb)
  from public,anon,authenticated,service_role;

create or replace function public.finish_chat_request(p_owner uuid,p_request uuid,p_token uuid,p_message text,p_answer text,p_metadata jsonb default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; tid uuid;
  action jsonb:=p_metadata->'memoryAction';
begin
 -- Only retirement can fire the exclusive comparison gate. Take it before
 -- the shared chat lock to prevent upgrades. Plain inserts remain per-owner.
 if action->>'op' in ('update','forget') then perform private.lock_ai_state(); end if;
 perform private.lock_chat_owner(p_owner);
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request for update;
 if not found or r.token is distinct from p_token then raise exception 'FORBIDDEN'; end if;
 if r.status='completed' then return private.chat_request_result(p_owner,p_request); end if;
 if r.status<>'running' or r.lease_until<=clock_timestamp() or r.input_hash<>private.chat_input_hash(r.relationship_id,r.input_thread,p_message) then raise exception 'STALE_CONTEXT'; end if;
 if p_metadata is not null and (jsonb_typeof(p_metadata)<>'object' or p_metadata ?| array['draftStates','draftResultIds'])
    then raise exception 'INVALID_INPUT'; end if;
 -- This is a private service instruction, never part of public metadata.
 if action is not null then
   p_metadata:=nullif(p_metadata-'memoryAction','{}'::jsonb);
 end if;
 tid:=private.save_chat_turn(r.snapshot_id,p_message,p_answer,p_metadata);
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 if action is not null then
   perform private.apply_chat_memory(s,p_message,action);
 end if;
 update private.chat_requests set status='completed',result_thread=tid,result_user=s.result_user,result_assistant=s.result_assistant where owner_id=p_owner and request_id=p_request;
 return private.chat_request_result(p_owner,p_request);
end $$;

-- Replacements retain existing service-only ACLs and generic plan hints.
revoke all on function public.chat_request_context(uuid,uuid,uuid),
  public.extend_chat_recall(uuid,uuid,uuid,uuid,jsonb),
  public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb) from public,anon,authenticated;
grant execute on function public.chat_request_context(uuid,uuid,uuid),
  public.extend_chat_recall(uuid,uuid,uuid,uuid,jsonb),
  public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb) to service_role;
alter function public.begin_chat_request(uuid,uuid,uuid,text,jsonb) set plan_cache_mode=force_generic_plan;
alter function public.chat_request_context(uuid,uuid,uuid) set plan_cache_mode=force_generic_plan;
alter function public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb) set plan_cache_mode=force_generic_plan;
commit;
