-- 170. Restrict a turn before materializing model context. Preserve legacy
-- request IDs, membership and lifecycle validation, and existing clients.
begin;
set local lock_timeout='5s';
select private.lock_ai_state();
alter table private.chat_input_snapshots
  add column allow_personal_recall boolean not null default true,
  add column allow_shared_recall boolean not null default true;

-- Same grants as the ledger projection in 114. Only project authorized references.
create or replace function private.scoped_chat_refs(p_owner uuid,p_relationship uuid,p_context jsonb) returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare result jsonb;
begin
  if p_owner is null or exists(select from public.deletion_requests where user_id=p_owner)
    or not exists(select from public.relationships r join public.relationship_members rm on rm.relationship_id=r.id
      where r.id=p_relationship and r.status='active' and rm.user_id=p_owner)
    then raise exception 'FORBIDDEN';end if;
  with chosen as (
    (select m.id,e.field from private.memory_units m
      join private.memory_sources s on s.memory_id=m.id and s.source_table='profile_entries'
      join private.profile_entries e on e.id=s.source_id and e.owner_id=p_owner
      where p_context->'profile'='true'::jsonb and m.owner_id=p_owner and m.scope_type='personal' and m.relationship_id is null
        and m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
        and not exists(select from private.memory_sources other where other.memory_id=m.id and other.source_table<>'profile_entries')
        and exists(select from private.memory_consents where owner_id=p_owner and relationship_id is null and purpose='profile_memory'
          and enabled and 'profile_entries'=any(source_tables))
      order by e.field,m.id limit 5)
    union all
    -- Keep expensive checks on the current index candidate. OFFSET 0
    -- prevents flattening them into a scan followed by a full sort.
    -- Limit only the authorized result, including when newer rows expired.
    (select m.id,'inferred' from private.memory_units m
      cross join lateral (
        select 1 where private.memory_unit_valid(m.id)
          and private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat')
        offset 0
      ) authorized
      where p_context->'personal'='true'::jsonb and m.owner_id=p_owner and m.scope_type='personal'
      and m.content is not null and m.confirmation_state='confirmed' and m.lifecycle_state='active'
      and not exists(select from private.memory_sources where memory_id=m.id and source_table='profile_entries')
      and exists(select from private.memory_consents where owner_id=p_owner and relationship_id is null
        and purpose='source_memory' and enabled)
      order by m.updated_at desc,m.id limit 32)
    union all
    (select m.id,'shared' from private.memory_units m where p_context->'shared'='true'::jsonb and m.relationship_id=p_relationship and m.scope_type='shared'
      and m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
      and (select count(*) from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id
        where c.relationship_id=p_relationship and purpose='space_memory' and enabled and c.membership_epoch=e.epoch)=2
      order by m.updated_at desc,m.id limit 32)
  )
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)
    order by m.updated_at desc,m.id),'[]') into result from chosen c join private.memory_units m on m.id=c.id;
  return result;
end $$;
revoke all on function private.scoped_chat_refs(uuid,uuid,jsonb) from public,anon,authenticated,service_role;

create or replace function public.begin_chat_request(p_request uuid,p_relationship uuid,p_thread uuid,p_message text,p_context jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); r private.chat_requests; memory jsonb; refs jsonb; scope_id uuid; sid uuid; until_at timestamptz:=clock_timestamp()+interval '2 minutes';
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
 update private.chat_input_snapshots set memory_snapshot=(memory->>'snapshot_id')::uuid,expires_at=until_at,
   allow_personal_recall=p_context is null or coalesce(p_context->'personal'='true'::jsonb,false),
   allow_shared_recall=p_context is null or coalesce(p_context->'shared'='true'::jsonb,false)
 where id=sid;
 -- Chat has bounded admission and leaves other features' AI allowance intact.
 insert into private.chat_requests(owner_id,request_id,relationship_id,input_thread,input_hash,mode,token,lease_until,snapshot_id)
 values(uid,p_request,p_relationship,p_thread,private.chat_input_hash(p_relationship,p_thread,p_message),
  case when jsonb_array_length(memory->'memories')>0 then 'buffered' else 'stream' end,gen_random_uuid(),until_at,sid) returning * into r;
 return jsonb_build_object('status','running','claimed',true,'mode',r.mode,'token',r.token);
end $$;
revoke all on function public.begin_chat_request(uuid,uuid,uuid,text,jsonb) from public,anon,service_role;
grant execute on function public.begin_chat_request(uuid,uuid,uuid,text,jsonb) to authenticated;
alter function public.begin_chat_request(uuid,uuid,uuid,text,jsonb) set plan_cache_mode=force_generic_plan;

create or replace function public.begin_chat_request(p_request uuid,p_relationship uuid,p_thread uuid,p_message text)
returns jsonb language sql security definer set search_path='' as $$
  select public.begin_chat_request(p_request,p_relationship,p_thread,p_message,null::jsonb)
$$;

-- Neither a private cause nor the act of sharing a manuscript opts out of
-- contextual help. Only a refusal to use sources makes this flag false.
alter table public.contribution_versions add column reference_context boolean not null default true;
create or replace function private.negotiation_action(action text,payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
  result := private.negotiation_action_168(action,payload-'referenceOriginal'-'referenceContext');
  if action='approve' and payload->'referenceOriginal'='true'::jsonb then
    update public.contribution_versions h set reference_original=true
      where h.negotiation_id=(payload->>'negotiationId')::uuid and h.user_id=auth.uid()
        and h.version=(payload->>'version')::integer and h.brief=payload->>'brief'
        and h.original_brief=payload->>'originalBrief' and payload->'consent'='true'::jsonb;
    if not found then raise exception 'CONFLICT'; end if;
  elsif action='vote' and payload->>'decision'='revise' then
    -- 167 explicitly carries only the other member's still-approved pair.
    update public.contribution_versions h set reference_original=true
      from public.contribution_versions prev
      where h.negotiation_id=(payload->>'negotiationId')::uuid and h.user_id<>auth.uid()
        and h.version=(payload->>'version')::integer+1
        and prev.negotiation_id=h.negotiation_id and prev.user_id=h.user_id and prev.version=h.version-1
        and prev.brief=h.brief and prev.original_brief=h.original_brief and prev.reference_original;
  end if;
  if action='approve' then
    update public.contribution_versions h set reference_context=
      coalesce(payload->'referenceContext'='true'::jsonb,true) and
      concat_ws(' ',h.original_brief,h.brief) !~ '(别|不要|不许|不想|不用|无需|禁止)(再|去|给我)?(用|看|查|翻|参考|结合|读取).{0,12}(画像|记忆|记录|近况|偏好|备忘|随记|情绪|历史)'
    where h.negotiation_id=(payload->>'negotiationId')::uuid and h.user_id=auth.uid()
      and h.version=(payload->>'version')::integer and h.brief=payload->>'brief';
  elsif action='vote' and payload->>'decision'='revise' then
    update public.contribution_versions h set reference_context=false
      from public.contribution_versions prev
      where h.negotiation_id=(payload->>'negotiationId')::uuid and h.user_id<>auth.uid()
        and h.version=(payload->>'version')::integer+1 and prev.negotiation_id=h.negotiation_id
        and prev.user_id=h.user_id and prev.version=h.version-1 and prev.brief=h.brief
        and not prev.reference_context;
  end if;
  return result;
end $$;

create or replace function private.generation_action_168(action text,actor uuid,nid uuid,version integer,request_id uuid,result jsonb default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare use_context boolean; n public.negotiations;s private.negotiation_memory_snapshots;data jsonb;u uuid;m record;signal text;signals jsonb;briefs jsonb:='[]';refs jsonb:='[]';epochs jsonb:='{}';brief_refs jsonb:='[]';shared jsonb:='[]';pid uuid;x jsonb;
begin
 perform private.lock_ai_state();select * into n from public.negotiations where id=nid;
 if not found or not exists(select 1 from public.relationship_members where relationship_id=n.relationship_id and user_id=actor)
  or exists(select 1 from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id where r.relationship_id=n.relationship_id) then raise exception 'FORBIDDEN';end if;
 select * into s from private.negotiation_memory_snapshots where negotiation_memory_snapshots.request_id=$5;
 if found and (s.owner_id<>actor or s.negotiation_id<>nid or s.version<>version) then raise exception 'CONFLICT';end if;
 if action='claim' and found and n.status='GENERATING' and n.generation_id=request_id and s.owner_id=actor and s.negotiation_id=nid and s.version=version and s.expires_at>clock_timestamp() then return jsonb_build_object('existing',true);end if;
 if action='finish' then
  if n.current_version<>version or n.status<>'GENERATING' or n.generation_id<>request_id then raise exception 'CONFLICT';end if;
  if s.request_id is null or s.negotiation_id<>nid or s.owner_id<>actor or s.version<>version or s.expires_at<=clock_timestamp()
   or s.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id=n.relationship_id)
   or exists(select 1 from jsonb_each_text(s.processing_epochs) p where p.value::bigint<>coalesce((select epoch from private.processing_epochs where user_id=p.key::uuid),0))
   or exists(select 1 from jsonb_array_elements(s.briefs) b where not exists(select 1 from public.negotiation_contributions c where c.negotiation_id=nid and c.user_id=(b->>'user_id')::uuid and c.consent_version=version and c.approved_at is not null and c.revoked_at is null and encode(sha256(convert_to(c.approved_brief,'UTF8')),'hex')=b->>'hash'))
   or exists(select 1 from jsonb_array_elements(s.memories) r where not exists(select 1 from private.memory_units mem where id=(r->>'id')::uuid and mem.version=(r->>'version')::bigint and confirmation_state='confirmed' and private.memory_unit_valid(mem.id))) then raise exception 'STALE_CONTEXT';end if;
 end if;
 data:=private.generation_action_p2(action,actor,nid,version,request_id,result);
 if action='claim' and coalesce((data->>'existing')::boolean,false) is not true then
  -- A partner can see the combined proposal. A refusal by either member
  -- closes this optional projection for both, without revealing who refused.
  use_context:=coalesce(result->'reference_context'='true'::jsonb,true) and not exists(
    select from public.contribution_versions h join public.negotiation_contributions c
      using (negotiation_id,user_id)
    where h.negotiation_id=$3 and h.version=$4 and c.consent_version=$4
      and c.approved_at is not null and c.revoked_at is null and h.brief=c.approved_brief
      and not h.reference_context
  );
  for u in select user_id from public.relationship_members where relationship_id=n.relationship_id order by user_id loop
   signals:='[]';
   -- A separate metadata branch prevents reading preference bodies when off.
   if use_context and exists(select 1 from private.memory_consents where owner_id=u and relationship_id is null and purpose='profile_memory' and enabled and 'profile_entries'=any(source_tables)) then
    for m in select mem.id,mem.version,e.field,e.value from private.memory_units mem join private.memory_sources src on src.memory_id=mem.id and src.source_table='profile_entries' join private.profile_entries e on e.id=src.source_id
     where mem.owner_id=u and e.owner_id=u and mem.confirmation_state='confirmed' and private.memory_unit_valid(mem.id) loop
     signal:=private.communication_signal(m.field,m.value);
     if signal is not null then signals:=signals||jsonb_build_array(signal);refs:=refs||jsonb_build_array(jsonb_build_object('id',m.id,'version',m.version));end if;
    end loop;
   end if;
   select briefs||jsonb_build_array(jsonb_build_object('approved_brief',approved_brief)||case when use_context then '{}'::jsonb else jsonb_build_object('reference_context',false) end||case when jsonb_array_length(signals)>0 then jsonb_build_object('communication_signals',signals) else '{}'::jsonb end),
    brief_refs||jsonb_build_array(jsonb_build_object('user_id',u,'hash',encode(sha256(convert_to(approved_brief,'UTF8')),'hex'))) into briefs,brief_refs
    from public.negotiation_contributions where negotiation_id=nid and user_id=u and consent_version=version and approved_at is not null and revoked_at is null;
   epochs:=epochs||jsonb_build_object(u::text,coalesce((select epoch from private.processing_epochs where user_id=u),0));
  end loop;
  if use_context and (select count(*) from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id where c.relationship_id=n.relationship_id and purpose='space_memory' and enabled and c.membership_epoch=e.epoch)=2 then
   for m in select mem.id,mem.version,private.shared_memory_text(mem.id) content from private.memory_units mem where mem.scope_type='shared' and mem.relationship_id=n.relationship_id and mem.confirmation_state='confirmed' and private.memory_unit_valid(mem.id) order by mem.updated_at desc,mem.id limit 3 loop
    shared:=shared||jsonb_build_array(jsonb_build_object('content',m.content));refs:=refs||jsonb_build_array(jsonb_build_object('id',m.id,'version',m.version));
   end loop;
  end if;
  insert into private.negotiation_memory_snapshots(request_id,negotiation_id,owner_id,version,membership_epoch,processing_epochs,briefs,memories,expires_at,created_at) values(request_id,nid,actor,version,(select epoch from private.membership_epochs where relationship_id=n.relationship_id),epochs,brief_refs,refs,clock_timestamp()+interval '2 minutes',clock_timestamp())
   on conflict on constraint negotiation_memory_snapshots_pkey do update set negotiation_id=excluded.negotiation_id,owner_id=excluded.owner_id,version=excluded.version,membership_epoch=excluded.membership_epoch,processing_epochs=excluded.processing_epochs,briefs=excluded.briefs,memories=excluded.memories,expires_at=excluded.expires_at;
  return data||jsonb_build_object('briefs',briefs,'shared_facts',shared);
 elsif action='finish' then
  pid:=(data->>'proposalId')::uuid;
  update private.negotiation_memory_snapshots set result_id=pid where negotiation_memory_snapshots.request_id=$5;
  perform private.record_context('proposal',pid,actor,n.relationship_id,'[]');
  for x in select * from jsonb_array_elements(s.memories) loop
   insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version) values('proposal',pid,'memory','memory_units',(x->>'id')::uuid,(x->>'version')::bigint);
  end loop;
 end if;
 return data;
end $$;

create or replace function public.start_negotiation_generation(
  actor uuid, nid uuid, version int, request_id uuid, expected_attempts int, reference_context boolean
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  n public.negotiations;
  data jsonb;
  usage private.ai_usage;
  charge private.negotiation_charges;
  is_recovery boolean;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id = nid;
  if actor is null or request_id is null or not found
    or not exists (select from public.relationship_members where relationship_id=n.relationship_id and user_id=actor)
    or exists (select from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id
               where r.relationship_id=n.relationship_id) then raise exception 'FORBIDDEN'; end if;
  select * into charge from private.negotiation_charges q where q.owner_id=actor and q.request_id=$4;
  if found then
    if charge.negotiation_id<>nid or charge.version<>version then raise exception 'CONFLICT'; end if;
    return jsonb_build_object('existing',true);
  end if;
  if n.current_version is distinct from version or n.expires_at <= clock_timestamp() then raise exception 'CONFLICT'; end if;
  if expected_attempts is distinct from (select count(*)::int from private.negotiation_charges q
      where q.negotiation_id=nid and q.version=$3) then raise exception 'CONFLICT'; end if;
  perform private.reconcile_negotiation(nid);
  -- Rebuild all consent and memory snapshots under a fresh fencing token.
  data := private.generation_action('claim',actor,nid,version,request_id,
    jsonb_build_object('reference_context',reference_context is true));
  if coalesce((data->>'existing')::boolean,false) then return data; end if;
  update private.negotiation_charges q set recoverable=false
    where q.negotiation_id=nid and q.version=$3 and q.recoverable;
  is_recovery := found;
  if not is_recovery then
    insert into private.ai_usage(user_id,calls,last_call) values(actor,0,now()-interval '1 minute') on conflict do nothing;
    select * into usage from private.ai_usage u where u.user_id=actor and u.day=current_date for update;
    if usage.calls>=30 or usage.last_call>now()-interval '5 seconds' then raise exception 'RATE_LIMITED'; end if;
    update private.ai_usage u set calls=u.calls+1,last_call=now() where u.user_id=actor and u.day=current_date;
  end if;
  insert into private.negotiation_charges(owner_id,request_id,negotiation_id,version,recovery)
    values(actor,request_id,nid,version,is_recovery);
  if exists(select from jsonb_array_elements(data->'briefs') b where b->'reference_context'='false'::jsonb) then
    return data || jsonb_build_object('topic',n.topic);
  end if;
  -- Only the public proposal immediately preceding a revision in this same
  -- negotiation can guide it. No old contribution, draft, or vote identity.
  return data || jsonb_strip_nulls(jsonb_build_object(
    'topic', n.topic,
    'previous_proposal', (
      select jsonb_build_object('title', p.title, 'description', left(p.description,400))
      from public.proposals p
      where p.relationship_id=n.relationship_id and p.negotiation_id=n.id
        and p.version=n.current_version-1 and p.status='invalidated'
        and exists (select from public.proposal_votes v where v.proposal_id=p.id and v.decision='revise')
      order by p.created_at desc,p.id limit 1
    )
  ));
end $$;

revoke all on function public.start_negotiation_generation(uuid,uuid,int,uuid,int,boolean)
  from public,anon,authenticated;
grant execute on function public.start_negotiation_generation(uuid,uuid,int,uuid,int,boolean) to service_role;

create or replace function public.start_negotiation_generation(
  actor uuid, nid uuid, version int, request_id uuid, expected_attempts int default 0
) returns jsonb language sql security definer set search_path='' as $$
  select public.start_negotiation_generation(actor,nid,version,request_id,expected_attempts,true)
$$;

-- Apply the same restrictions to late vector hits, even on forged candidate lists.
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
      and ((u.scope_type = 'personal' and personal_enabled and u.owner_id = p_owner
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
       and jsonb_array_length(prior) + jsonb_array_length(additions) >= 117 then continue; end if;

    -- Match chat_recall_ledger, including indirect source scopes. Explicit
    -- profile answers are carried separately and cannot enter via a vector.
    continue when exists (select from private.memory_sources ms where ms.memory_id = m.id and ms.source_table = 'profile_entries');
    continue when private.memory_unit_valid(m.id) is not true;
    if m.scope_type = 'personal' then
      continue when private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat') is not true;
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
      'field',case when m.scope_type = 'shared' then 'shared' else 'inferred' end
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

commit;
