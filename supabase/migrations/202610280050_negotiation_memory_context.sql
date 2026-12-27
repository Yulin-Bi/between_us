begin;
create table private.negotiation_memory_snapshots(request_id uuid primary key,negotiation_id uuid not null references public.negotiations on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,version int not null,membership_epoch bigint not null,processing_epochs jsonb not null,
 briefs jsonb not null,memories jsonb not null,expires_at timestamptz not null,created_at timestamptz not null default clock_timestamp(),result_id uuid);
create table private.negotiation_charges(owner_id uuid references auth.users on delete cascade,request_id uuid,negotiation_id uuid references public.negotiations on delete cascade,version int,primary key(owner_id,request_id));
alter table private.negotiation_memory_snapshots enable row level security;
alter table private.negotiation_charges enable row level security;
revoke all on private.negotiation_memory_snapshots,private.negotiation_charges from public,anon,authenticated,service_role;
alter table private.context_artifacts drop constraint context_artifacts_artifact_kind_check;
alter table private.context_artifacts add check(artifact_kind in ('personal_review','agent_message','relationship_advice','cache','proposal'));
create function private.communication_signal(p_field text,p_value text) returns text language sql immutable set search_path='' as $$
 select case p_field||':'||p_value
  when 'care:先陪着我，不急着给建议' then 'company_first' when 'care:听我说完，再一起想办法' then 'listen_first' when 'care:给我一点独处的时间' then 'give_space'
  when 'conflict:先冷静一下，再回来聊' then 'pause_then_return' when 'conflict:尽量当面把话说清楚' then 'talk_in_person' when 'conflict:先写下来，整理好再交流' then 'write_first'
  when 'tone:温柔一点，给我鼓励' then 'gentle' when 'tone:直接清楚，帮我理顺' then 'direct' when 'tone:轻松自然，像朋友聊天' then 'casual'
  when 'avoid:反复催促' then 'no_repeated_urging' when 'avoid:替我下结论' then 'no_judgment' when 'avoid:拿我和别人比较' then 'no_comparison' end;
$$;
alter function private.generation_action(text,uuid,uuid,integer,uuid,jsonb) rename to generation_action_p2;
create function private.generation_action(action text,actor uuid,nid uuid,version integer,request_id uuid,result jsonb default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare n public.negotiations;s private.negotiation_memory_snapshots;data jsonb;u uuid;m record;signal text;signals jsonb;briefs jsonb:='[]';refs jsonb:='[]';epochs jsonb:='{}';brief_refs jsonb:='[]';shared jsonb:='[]';pid uuid;x jsonb;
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
  for u in select user_id from public.relationship_members where relationship_id=n.relationship_id order by user_id loop
   signals:='[]';
   -- A separate metadata branch prevents reading preference bodies when off.
   if exists(select 1 from private.memory_consents where owner_id=u and relationship_id is null and purpose='profile_memory' and enabled and 'profile_entries'=any(source_tables)) then
    for m in select mem.id,mem.version,e.field,e.value from private.memory_units mem join private.memory_sources src on src.memory_id=mem.id and src.source_table='profile_entries' join private.profile_entries e on e.id=src.source_id
     where mem.owner_id=u and e.owner_id=u and mem.confirmation_state='confirmed' and private.memory_unit_valid(mem.id) loop
     signal:=private.communication_signal(m.field,m.value);
     if signal is not null then signals:=signals||jsonb_build_array(signal);refs:=refs||jsonb_build_array(jsonb_build_object('id',m.id,'version',m.version));end if;
    end loop;
   end if;
   select briefs||jsonb_build_array(jsonb_build_object('approved_brief',approved_brief)||case when jsonb_array_length(signals)>0 then jsonb_build_object('communication_signals',signals) else '{}'::jsonb end),
    brief_refs||jsonb_build_array(jsonb_build_object('user_id',u,'hash',encode(sha256(convert_to(approved_brief,'UTF8')),'hex'))) into briefs,brief_refs
    from public.negotiation_contributions where negotiation_id=nid and user_id=u and consent_version=version and approved_at is not null and revoked_at is null;
   epochs:=epochs||jsonb_build_object(u::text,coalesce((select epoch from private.processing_epochs where user_id=u),0));
  end loop;
  if (select count(*) from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id where c.relationship_id=n.relationship_id and purpose='space_memory' and enabled and c.membership_epoch=e.epoch)=2 then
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
-- Claim, snapshot and quota debit share one transaction. Only a winning claim
-- spends quota. A paid request ID is terminal even after failure, so a retry
-- cannot call the provider repeatedly for the price of one attempt.
create function public.start_negotiation_generation(actor uuid,nid uuid,version int,request_id uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare n public.negotiations;data jsonb;usage private.ai_usage;charge private.negotiation_charges;
begin
 perform private.lock_ai_state();
 select * into n from public.negotiations where id=nid;
 if actor is null or request_id is null or not found
  or not exists(select 1 from public.relationship_members where relationship_id=n.relationship_id and user_id=actor)
  or exists(select 1 from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id where r.relationship_id=n.relationship_id) then raise exception 'FORBIDDEN';end if;
 select * into charge from private.negotiation_charges q where q.owner_id=actor and q.request_id=$4;
 if found then
  if charge.negotiation_id<>nid or charge.version<>version then raise exception 'CONFLICT';end if;
  return jsonb_build_object('existing',true);
 end if;
 data:=private.generation_action('claim',actor,nid,version,request_id);
 if coalesce((data->>'existing')::boolean,false) then return data;end if;
 insert into private.ai_usage(user_id,calls,last_call) values(actor,0,now()-interval '1 minute') on conflict do nothing;
 select * into usage from private.ai_usage u where u.user_id=actor and u.day=current_date for update;
 if usage.calls>=30 or usage.last_call>now()-interval '5 seconds' then raise exception 'RATE_LIMITED';end if;
 update private.ai_usage u set calls=u.calls+1,last_call=now() where u.user_id=actor and u.day=current_date;
 insert into private.negotiation_charges values(actor,request_id,nid,version);
 return data;
end $$;
-- An accepted proposal is not an AI source if its own generation dependencies
-- were withdrawn, even though its historical display remains a business decision.
create function private.proposal_snapshot_valid(p_id uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.negotiation_memory_snapshots s join public.negotiations n on n.id=s.negotiation_id where s.result_id=p_id
  and s.membership_epoch=(select epoch from private.membership_epochs where relationship_id=n.relationship_id)
  and not exists(select 1 from jsonb_each_text(s.processing_epochs) p where p.value::bigint<>coalesce((select epoch from private.processing_epochs where user_id=p.key::uuid),0))
  and not exists(select 1 from jsonb_array_elements(s.briefs) b where not exists(select 1 from public.negotiation_contributions c where c.negotiation_id=s.negotiation_id and c.user_id=(b->>'user_id')::uuid and c.consent_version=s.version and c.approved_at is not null and c.revoked_at is null)));
$$;
alter function private.memory_source_authorization(text,uuid) rename to memory_source_authorization_p3_sources;
create function private.memory_source_authorization(p_table text,p_source uuid) returns jsonb language plpgsql security definer set search_path='' stable as $$
begin
 if p_table='proposals' and exists(select 1 from private.context_artifacts where artifact_kind='proposal' and artifact_id=p_source)
  and (private.context_artifact_valid('proposal',p_source) is not true or private.proposal_snapshot_valid(p_source) is not true) then return null;end if;
 return private.memory_source_authorization_p3_sources(p_table,p_source);
end $$;
alter function public.execute_account_deletion(uuid) rename to execute_account_deletion_p2;
alter function public.execute_account_deletion_p2(uuid) set schema private;
create function public.execute_account_deletion(p_user uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();perform private.execute_account_deletion_p2(p_user);
 delete from private.negotiation_memory_snapshots where owner_id=p_user or processing_epochs ? p_user::text;
 delete from private.negotiation_charges where owner_id=p_user;
 delete from private.extraction_usage where owner_id=p_user;
end $$;
revoke all on function private.communication_signal(text,text),private.proposal_snapshot_valid(uuid),private.generation_action_p2(text,uuid,uuid,integer,uuid,jsonb),private.generation_action(text,uuid,uuid,integer,uuid,jsonb),private.memory_source_authorization_p3_sources(text,uuid),private.memory_source_authorization(text,uuid),private.execute_account_deletion_p2(uuid) from public,anon,authenticated,service_role;
grant execute on function private.generation_action(text,uuid,uuid,integer,uuid,jsonb) to service_role;
revoke all on function public.start_negotiation_generation(uuid,uuid,int,uuid) from public,anon,authenticated;
grant execute on function public.start_negotiation_generation(uuid,uuid,int,uuid) to service_role;
revoke all on function public.execute_account_deletion(uuid) from public,anon,authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;
commit;
