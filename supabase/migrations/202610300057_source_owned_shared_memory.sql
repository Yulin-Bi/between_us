-- F01-F04: source-owned shared memories and an inference-only product surface.
-- Source edits/deletions already invalidate derived units and enqueue survivors
-- under the AI write gate. Keep that pipeline and its revision/consent checks.
begin;
create or replace function private.extraction_record(p_table text,p_id uuid) returns jsonb language plpgsql security definer set search_path='' stable as $$
declare data jsonb;
begin
 -- Call only after metadata authorization and source revision validation.
 if p_table='personal_items' then select jsonb_build_object('content',content,'kind',kind,'at',created_at) into data from public.personal_items where id=p_id and kind='memo';
 elsif p_table='private_notes' then select jsonb_build_object('content',content,'mood',mood,'at',created_at) into data from public.private_notes where id=p_id;
 elsif p_table='relationship_wish_cards' then select jsonb_build_object('content',public_content,'kind',kind,'status',status,'at',created_at) into data from public.relationship_wish_cards where id=p_id;
 elsif p_table='lightweight_agreements' then select jsonb_build_object('content',title,'sender_done',sender_done,'recipient_done',recipient_done,'at',created_at) into data from public.lightweight_agreements where id=p_id;
 elsif p_table='proposals' then select jsonb_build_object('content',title,'status',status,'at',created_at) into data from public.proposals where id=p_id;end if;
 return data;
end $$;
create or replace function public.finish_extraction_job(p_event uuid,p_token uuid,p_plan jsonb) returns uuid language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;s private.extraction_snapshots;x jsonb;c jsonb;mid uuid;related private.memory_units;kind text;body text;tag text;op text;basis jsonb;refs jsonb;shared boolean;
begin
 perform private.lock_ai_state();
 select * into e from private.memory_outbox where id=p_event and lease_token=p_token for update;
 if not found then raise exception 'FORBIDDEN';end if;
 if e.status='done' then return e.result_id;end if;
 if e.status<>'running' or e.lease_until<=clock_timestamp() then raise exception 'STALE_CONTEXT';end if;
 select * into s from private.extraction_snapshots where event_id=p_event and token=p_token;
 if not found or private.p3_source_enrolled(e.source_table,e.source_id) is not true or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot then raise exception 'STALE_CONTEXT';end if;
 for x in select * from jsonb_array_elements(s.sources) loop
  if not exists(select 1 from private.source_revisions where source_table=x->>'table' and source_id=(x->>'id')::uuid and revision=(x->>'revision')::bigint and not deleted)
   or private.memory_source_authorization(x->>'table',(x->>'id')::uuid) is distinct from e.authorization_snapshot then raise exception 'STALE_CONTEXT';end if;
 end loop;
 if exists(select 1 from jsonb_array_elements(s.comparisons) cmp where not exists(select 1 from private.memory_units m where id=(cmp->>'id')::uuid and version=(cmp->>'version')::bigint and private.memory_unit_valid(id))) then raise exception 'STALE_CONTEXT';end if;
 op:=p_plan->>'operation';shared:=e.authorization_snapshot->>'scope_type'='shared';
 if op='NO_OP' then update private.memory_outbox set status='done' where id=p_event;insert into private.memory_audit(operation,status) values('NO_OP','done');return null;end if;
 if (e.source_table='private_notes' or e.p3_kind='shared_pattern') and (jsonb_array_length(s.sources)<3 or
  (select count(distinct (v.origin_at at time zone 'Asia/Shanghai')::date) from jsonb_array_elements(s.sources) r join private.source_revisions v on v.source_table=r->>'table' and v.source_id=(r->>'id')::uuid)<2) then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 kind:=p_plan->>'type';body:=btrim(p_plan->>'concise_content');tag:=p_plan->>'context_tag';basis:=p_plan->'factual_basis';
 if op is null or op not in ('ADD','MERGE','SUPERSEDE','REVIEW_REQUIRED') or kind is null or kind not in ('preference','goal','episode','pattern','shared_fact')
  or body is null or length(body) not between 1 and (case when shared and e.p3_kind='extract' then 1200 else 300 end) or tag is null or tag not in ('care','communication','tone','avoid','goal','event','emotion_pattern','joint_fact')
  or jsonb_typeof(basis) is distinct from 'array' or jsonb_array_length(basis) not between 1 and 6
  or (p_plan->>'confidence') is null or (p_plan->>'confidence')::numeric not between 0 and 1 or (p_plan->>'potential_validity_days') is null or (p_plan->>'potential_validity_days')::int not between 1 and 180 then raise exception 'INVALID_MEMORY';end if;
 -- Every evidence quote must occur literally in an actual authorised input.
 for x in select * from jsonb_array_elements(basis) loop
  if length(btrim(x->>'quote')) not between (case when shared and e.p3_kind='extract' then 1 else 2 end) and 160 or not exists(select 1 from jsonb_array_elements(s.sources) r
   where r->>'id'=x->>'source_id' and position(x->>'quote' in private.extraction_record(r->>'table',(r->>'id')::uuid)->>'content')>0) then raise exception 'INVALID_EVIDENCE';end if;
 end loop;
 if e.source_table='private_notes' and (kind<>'pattern' or tag<>'emotion_pattern' or jsonb_array_length(s.sources)<3
   or (select count(distinct ((private.extraction_record(e.source_table,(ev->>'source_id')::uuid)->>'at')::timestamptz at time zone 'Asia/Shanghai')::date) from jsonb_array_elements(basis) ev)<2) then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 if (e.source_table='private_notes' or e.p3_kind='shared_pattern') and (select count(distinct b->>'source_id') from jsonb_array_elements(basis) b)<3 then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 if shared and e.p3_kind='extract' and kind<>'shared_fact' then raise exception 'INVALID_MEMORY';end if;
 if shared and e.p3_kind='shared_pattern' and (kind<>'pattern' or jsonb_array_length(s.sources)<3
  or (select count(distinct ((private.extraction_record(e.source_table,(ev->>'source_id')::uuid)->>'at')::timestamptz at time zone 'Asia/Shanghai')::date) from jsonb_array_elements(basis) ev)<2) then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 if not (shared and e.p3_kind='extract') and body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then raise exception 'INVALID_MEMORY';end if;
 -- Shared index is deterministic, never a private/model summary of an agreement.
 if shared and e.p3_kind='extract' and body is distinct from (private.extraction_record(e.source_table,e.source_id)->>'content') then raise exception 'INVALID_MEMORY';end if;
 -- Deterministic facts use only their root. For model outputs, retain every
 -- input dependency (including uncited context) so withdrawal/deletion cannot
 -- leave a model inference that was informed by a now-unavailable record.
 if shared and e.p3_kind='extract' and (jsonb_array_length(basis)<>1 or basis->0->>'source_id' is distinct from e.source_id::text) then raise exception 'INVALID_EVIDENCE';end if;
 if shared and e.p3_kind='extract' then
  select jsonb_agg(r) into refs from jsonb_array_elements(s.sources) r where r->>'id'=e.source_id::text;
 else refs:=s.sources;end if;
 select * into related from private.memory_units m where m.authorization_snapshot=e.authorization_snapshot and m.memory_type=kind and m.context_tag=tag and private.memory_unit_valid(m.id)
  and (not (shared and e.p3_kind='extract') or exists(select 1 from private.memory_sources ms where ms.memory_id=m.id and ms.source_table=e.source_table and ms.source_id=e.source_id))
  order by (m.content=body) desc,m.confirmation_state desc,m.updated_at desc limit 1;
 if related.id is not null and related.content=body and (related.confirmation_state='confirmed' or (select count(*) from private.memory_sources where memory_id=related.id)<=14) then
  if related.confirmation_state='confirmed' then op:='NO_OP';mid:=related.id;
  else
   -- Exact duplicate candidates merge source evidence in the same checked scope.
   for x in select * from jsonb_array_elements(refs) loop insert into private.memory_sources values(related.id,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint) on conflict do nothing;end loop;
   update private.memory_units set factual_basis=(select jsonb_agg(distinct b) from jsonb_array_elements(factual_basis||basis) b),version=version+1,operation='MERGE',updated_at=clock_timestamp(),valid_until=greatest(valid_until,clock_timestamp()+make_interval(days=>(p_plan->>'potential_validity_days')::int)) where id=related.id;
   op:='MERGE';mid:=related.id;
  end if;
 else
  op:=case when related.id is not null or (kind='preference' and exists(select 1 from private.profile_entries where owner_id=(e.authorization_snapshot->>'owner_id')::uuid)) then 'REVIEW_REQUIRED' else 'ADD' end;
  insert into private.memory_units(scope_type,owner_id,relationship_id,memory_type,content,authorization_snapshot,factual_basis,context_tag,confidence,valid_until,operation,related_memory,confirmation_state)
  values(e.authorization_snapshot->>'scope_type',(e.authorization_snapshot->>'owner_id')::uuid,(e.authorization_snapshot->>'relationship_id')::uuid,kind,body,e.authorization_snapshot,basis,tag,
   case when shared and e.p3_kind='extract' then null else (p_plan->>'confidence')::numeric end,case when shared and e.p3_kind='extract' and e.source_table in ('lightweight_agreements','proposals') then null else clock_timestamp()+make_interval(days=>(p_plan->>'potential_validity_days')::int) end,op,related.id,case when shared and e.p3_kind='extract' then 'confirmed' else 'candidate' end) returning id into mid;
  for x in select * from jsonb_array_elements(refs) loop insert into private.memory_sources values(mid,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint);end loop;
  for c in select * from jsonb_array_elements(e.authorization_snapshot->'consents') loop insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);end loop;
 end if;
 update private.memory_outbox set status='done',result_id=mid where id=p_event;
 if shared and e.p3_kind='extract' and jsonb_array_length(s.sources)>=3 then
  insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot,p3_kind)
   values('upsert',e.source_table,e.source_id,e.source_version,'joint-pattern:'||e.source_table||':'||(e.authorization_snapshot->>'relationship_id')||':'||md5((select jsonb_agg(ref order by ref->>'id') from jsonb_array_elements(s.sources) ref)::text||e.authorization_snapshot::text),e.authorization_snapshot,'shared_pattern') on conflict do nothing;
 end if;
 insert into private.memory_audit(operation,memory_id,status) values(op,mid,'done');return mid;
end $$;
create or replace function private.shared_memory_text(p_id uuid) returns text language plpgsql security definer set search_path='' stable as $$
declare m private.memory_units;s private.memory_sources;a public.lightweight_agreements;status text;card_kind text;
begin
 select * into m from private.memory_units where id=p_id;
 if not found or private.memory_unit_valid(p_id) is not true then return null;end if;
 if m.memory_type<>'shared_fact' then return m.content;end if;
 select * into s from private.memory_sources where memory_id=p_id and source_id=(m.factual_basis->0->>'source_id')::uuid limit 1;
 if s.source_table='lightweight_agreements' then
  select * into a from public.lightweight_agreements where id=s.source_id;
  return '共同约定（'||case when a.sender_done and a.recipient_done then '双方已完成' when a.sender_done or a.recipient_done then '一方已完成' else '待完成' end||'）：'||a.title;
 elsif s.source_table='proposals' then return '已达成的协商：'||m.content;
 elsif s.source_table='relationship_wish_cards' then
  select c.status,c.kind into status,card_kind from public.relationship_wish_cards c where id=s.source_id;
  if card_kind='message' then return '心里话：'||m.content;end if;
  return '小邀请（'||case status when 'accepted' then '已接受' when 'revise' then '待调整' else '待回应' end||'）：'||m.content;
 end if;
 return m.content;
end $$;

-- The product surface contains inferred patterns only. Business facts stay in
-- their original space pages; their indices remain available to authorised AI.
create or replace function public.shared_memory_state(p_relationship uuid) returns jsonb
language plpgsql security definer set search_path='' stable as $$
declare uid uuid:=auth.uid();enabled boolean;peer_enabled boolean;members integer;items jsonb:='[]';
begin
 if uid is null or not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 select count(*) into members from public.relationship_members where relationship_id=p_relationship;
 select coalesce(bool_or(c.enabled and c.membership_epoch=e.epoch) filter(where c.owner_id=uid),false),
  coalesce(bool_or(c.enabled and c.membership_epoch=e.epoch) filter(where c.owner_id<>uid),false)
 into enabled,peer_enabled from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id
 join public.relationship_members r on r.relationship_id=c.relationship_id and r.user_id=c.owner_id
 where c.relationship_id=p_relationship and c.purpose='space_memory';
 if members=2 and enabled and peer_enabled and not exists(select 1 from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id where r.relationship_id=p_relationship) then
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'content',m.content,'type',m.memory_type,'version',m.version,
   'confirmation_state',m.confirmation_state,'updated_at',m.updated_at,'factual_basis',m.factual_basis,
   'confirmed_by_me',m.confirmation_state='confirmed' or exists(select 1 from private.memory_confirmations where memory_id=m.id and user_id=uid and version=m.version),
   'source_refs',(select jsonb_agg(jsonb_build_object('table',source_table,'id',source_id,'version',source_version)) from private.memory_sources where memory_id=m.id)) order by m.updated_at desc,m.id),'[]') into items
  from private.memory_units m where m.scope_type='shared' and m.relationship_id=p_relationship and m.memory_type='pattern' and private.memory_unit_valid(m.id);
 end if;
 return jsonb_build_object('enabled',enabled,'peer_enabled',peer_enabled,'member_count',members,'items',items);
end $$;

create function public.shared_memory_overview() returns jsonb
language sql security definer set search_path='' stable as $$
 select coalesce(jsonb_agg((s.data-'items')||jsonb_build_object('relationship_id',r.id,
  'pattern_count',jsonb_array_length(s.data->'items'),
  'pending_count',(select count(*) from jsonb_array_elements(s.data->'items') m where m->>'confirmation_state'<>'confirmed'),
  'updated_at',(select max(m->>'updated_at') from jsonb_array_elements(s.data->'items') m)) order by r.created_at,r.id),'[]')
 from public.relationships r join public.relationship_members me on me.relationship_id=r.id and me.user_id=auth.uid()
 cross join lateral (select public.shared_memory_state(r.id) data) s where r.status='active';
$$;

-- Stale browser clients must not be able to archive/forget shared source records.
-- The only independent action on a derived shared pattern is confirmation.
create or replace function public.manage_shared_memory(p_relationship uuid,p_id uuid,p_action text,p_version bigint) returns void
language plpgsql security definer set search_path='' as $$
declare m private.memory_units;uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();
 if uid is null or not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 if p_action is distinct from 'confirm' then raise exception 'INVALID_ACTION';end if;
 select * into m from private.memory_units where id=p_id and relationship_id=p_relationship and scope_type='shared' and memory_type='pattern' for update;
 if not found or m.version<>p_version or private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 if m.confirmation_state='confirmed' then return;end if;
 insert into private.memory_confirmations values(p_id,uid,p_version) on conflict(memory_id,user_id) do update set version=excluded.version;
 if (select count(*) from private.memory_confirmations c join public.relationship_members r on r.user_id=c.user_id and r.relationship_id=p_relationship where c.memory_id=p_id and c.version=p_version)=2 then
  update private.memory_units set confirmation_state='confirmed',version=version+1,updated_at=clock_timestamp() where id=p_id;
 end if;
 insert into private.memory_audit(actor_id,operation,memory_id,status) values(uid,'confirm',p_id,'done');
end $$;

-- Repair accidental neighbour dependencies of historical factual indices only.
-- Preserve existing explicit opt-outs; this migration does not re-enrol sources,
-- replay historical bodies, restore archived memories or change consent scopes.
delete from private.memory_sources s using private.memory_units m
 where s.memory_id=m.id and m.scope_type='shared' and m.memory_type='shared_fact' and jsonb_array_length(m.factual_basis)>0
 and not exists(select 1 from jsonb_array_elements(m.factual_basis) b where b->>'source_id'=s.source_id::text);

revoke all on function public.shared_memory_state(uuid),public.shared_memory_overview(),public.manage_shared_memory(uuid,uuid,text,bigint) from public,anon,service_role;
grant execute on function public.shared_memory_state(uuid),public.shared_memory_overview(),public.manage_shared_memory(uuid,uuid,text,bigint) to authenticated;
revoke all on function private.extraction_record(text,uuid),private.shared_memory_text(uuid) from public,anon,authenticated,service_role;
revoke all on function public.finish_extraction_job(uuid,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.finish_extraction_job(uuid,uuid,jsonb) to service_role;
commit;
