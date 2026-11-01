-- Bounded comparison prose with durable, private input dependencies.
-- No model or raw audit history is introduced by this migration.
begin;
alter table private.memory_units add column related_memory_version bigint;
create table private.memory_comparison_dependencies(
 memory_id uuid not null references private.memory_units on delete cascade,
 input_memory_id uuid not null references private.memory_units on delete cascade,
 input_version bigint not null, primary key(memory_id,input_memory_id),check(memory_id<>input_memory_id)
);
create index on private.memory_comparison_dependencies(input_memory_id);
alter table private.memory_comparison_dependencies enable row level security;
revoke all on private.memory_comparison_dependencies from public,anon,authenticated,service_role;
-- Serialize even maintenance/direct SQL changes before acquiring row locks.
-- A deletion cannot race a new comparison edge past the invalidation trigger.
create trigger memory_comparison_write_gate before update or delete on private.memory_units
 for each statement execute function private.ai_write_gate();

create function private.memory_depends_on(p_id uuid,p_ancestor uuid) returns boolean
language sql security definer set search_path='' stable as $$
 with recursive inputs(id) as (
  select input_memory_id from private.memory_comparison_dependencies where memory_id=p_id
  union select e.input_memory_id from private.memory_comparison_dependencies e join inputs i on e.memory_id=i.id
 ) select p_id=p_ancestor or exists(select 1 from inputs where id=p_ancestor);
$$;
alter function private.memory_unit_valid(uuid) rename to memory_unit_valid_before_comparisons;
create function private.memory_unit_valid(p_id uuid) returns boolean
language sql security definer set search_path='' stable as $$
 with recursive inputs(id,version) as (
  select input_memory_id,input_version from private.memory_comparison_dependencies where memory_id=p_id
  union select e.input_memory_id,e.input_version from private.memory_comparison_dependencies e join inputs i on e.memory_id=i.id
 ) select private.memory_unit_valid_before_comparisons(p_id) and not exists(
  select 1 from inputs i where i.id=p_id or not exists(select 1 from private.memory_units m
   where m.id=i.id and m.version=i.version and private.memory_unit_valid_before_comparisons(m.id)));
$$;

create function private.comparison_memory_changed() returns trigger
language plpgsql security definer set search_path='' as $$
declare child record;s record;a jsonb;generation text;
begin
 if TG_OP='UPDATE' then
  if new.version=old.version and new.content is not distinct from old.content and new.lifecycle_state=old.lifecycle_state then return null;end if;
  -- Confirmation and reversible deletion grace do not change the input prose.
  -- The normal source/consent gates continue to pause/resume all affected units.
  if new.content is not distinct from old.content and old.lifecycle_state in ('active','paused') and new.lifecycle_state in ('active','paused') then
   update private.memory_comparison_dependencies set input_version=new.version where input_memory_id=old.id;
   return null;
  end if;
 end if;
 generation:=old.id::text||':'||case when TG_OP='DELETE' then 'deleted' else new.version::text end;
 for child in select m.id from private.memory_comparison_dependencies d join private.memory_units m on m.id=d.memory_id
  where d.input_memory_id=old.id and m.lifecycle_state in ('active','paused') loop
  perform private.invalidate_memory(child.id);
  for s in select ms.*,v.revision from private.memory_sources ms join private.source_revisions v on v.source_table=ms.source_table and v.source_id=ms.source_id
   where ms.memory_id=child.id and not v.deleted loop
   a:=private.memory_source_authorization(s.source_table,s.source_id);
   if a is not null then
    insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot)
     values('upsert',s.source_table,s.source_id,s.revision,s.source_table||':'||s.source_id||':'||s.revision||':'||md5(a::text)||':comparison:'||generation,a) on conflict do nothing;
   end if;
  end loop;
 end loop;
 if TG_OP='DELETE' then return old;end if;return null;
end $$;
create trigger comparison_memory_updated after update on private.memory_units for each row execute function private.comparison_memory_changed();
create trigger comparison_memory_deleted before delete on private.memory_units for each row execute function private.comparison_memory_changed();

-- An explicit user replacement can stand independently of the retired model
-- interpretation, but must keep every original source/consent boundary.
create function private.materialize_memory_inputs(p_id uuid) returns void
language plpgsql security definer set search_path='' as $$
begin
 with recursive inputs(id) as (
  select input_memory_id from private.memory_comparison_dependencies where memory_id=p_id
  union select e.input_memory_id from private.memory_comparison_dependencies e join inputs i on e.memory_id=i.id
 ) insert into private.memory_sources(memory_id,source_table,source_id,source_version)
  select distinct p_id,s.source_table,s.source_id,s.source_version from inputs i join private.memory_sources s on s.memory_id=i.id
  on conflict do nothing;
 delete from private.memory_comparison_dependencies where memory_id=p_id;
end $$;
create or replace function public.extraction_job_context(p_event uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;s private.extraction_snapshots;refs jsonb;comparisons jsonb;records jsonb;uid uuid;total int;used int;can_extract boolean:=true;
begin
 perform private.lock_ai_state();
 select * into e from private.memory_outbox where id=p_event and lease_token=p_token and status='running' and lease_until>clock_timestamp();
 if not found or private.p3_source_enrolled(e.source_table,e.source_id) is not true or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot then raise exception 'STALE_CONTEXT';end if;
 select * into s from private.extraction_snapshots where event_id=p_event and token=p_token;
 if found then refs:=s.sources;comparisons:=s.comparisons;
 else
  -- Root first, then same-table, same-owner/space and exactly the same grant
  -- snapshot. At most six bodies; no cross-space comparisons or private drafts.
  select jsonb_agg(jsonb_build_object('table',v.source_table,'id',v.source_id,'revision',v.revision)) into refs from
   (select * from private.source_revisions v where source_table=e.source_table and not deleted
     and owner_id=(select owner_id from private.source_revisions where source_table=e.source_table and source_id=e.source_id)
     and relationship_id is not distinct from (e.authorization_snapshot->>'relationship_id')::uuid
     and origin_at>=now()-interval '30 days' and private.p3_source_enrolled(source_table,source_id)
     and private.memory_source_authorization(source_table,source_id)=e.authorization_snapshot
     and (source_table<>'personal_items' or exists(select 1 from public.personal_items where id=v.source_id and kind='memo'))
    order by (source_id=e.source_id) desc,origin_at desc,source_id limit 6) v;
  -- Include older explicitly authorised roots even when outside the neighbour window.
  if not coalesce(refs,'[]') @> jsonb_build_array(jsonb_build_object('table',e.source_table,'id',e.source_id,'revision',e.source_version)) then
   refs:=jsonb_build_array(jsonb_build_object('table',e.source_table,'id',e.source_id,'revision',e.source_version));end if;
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'type',m.memory_type,'tag',m.context_tag)),'[]') into comparisons from
   (select * from private.memory_units m where m.authorization_snapshot=e.authorization_snapshot and m.confirmation_state='candidate' and length(m.content)<=300 and private.memory_unit_valid(m.id)
     and not (e.authorization_snapshot->>'scope_type'='shared' and e.p3_kind='extract')
    order by (m.memory_type=case when e.source_table='private_notes' or e.p3_kind='shared_pattern' then 'pattern' else 'goal' end) desc,updated_at desc,id limit 5) m;
  insert into private.extraction_snapshots(event_id,token,sources,comparisons) values(p_event,p_token,refs,comparisons)
   on conflict(event_id) do update set token=excluded.token,sources=excluded.sources,comparisons=excluded.comparisons,charged=false;
 end if;
 if exists(select 1 from jsonb_array_elements(refs) x where not exists(select 1 from private.source_revisions where source_table=x->>'table' and source_id=(x->>'id')::uuid and revision=(x->>'revision')::bigint and not deleted)
   or private.memory_source_authorization(x->>'table',(x->>'id')::uuid) is distinct from e.authorization_snapshot) then raise exception 'STALE_CONTEXT';end if;
 if e.source_table='private_notes' or e.p3_kind='shared_pattern' then
  select count(*)>=3 and count(distinct (v.origin_at at time zone 'Asia/Shanghai')::date)>=2 into can_extract
   from jsonb_array_elements(refs) r join private.source_revisions v on v.source_table=r->>'table' and v.source_id=(r->>'id')::uuid;
 end if;
 records:='[]';
 if can_extract then
 select coalesce(jsonb_agg(jsonb_build_object('source_id',x->>'id','source_table',x->>'table')||private.extraction_record(x->>'table',(x->>'id')::uuid)),'[]') into records from jsonb_array_elements(refs) x;
 end if;
 if records::text is null or length(records::text)>10000 then raise exception 'CONTEXT_TOO_LARGE';end if;
 -- Persist only comparison IDs/versions in snapshots. Resolve prose after
 -- checking the frozen version and exact authorisation at every context read.
 if exists(select 1 from jsonb_array_elements(comparisons) c where not exists(
  select 1 from private.memory_units m where m.id=(c->>'id')::uuid and m.version=(c->>'version')::bigint
   and m.confirmation_state='candidate' and m.authorization_snapshot=e.authorization_snapshot and length(m.content)<=300 and private.memory_unit_valid(m.id))) then raise exception 'STALE_CONTEXT';end if;
 if can_extract then
  select coalesce(jsonb_agg(c||jsonb_build_object('content',m.content) order by ord),'[]') into comparisons
  from jsonb_array_elements(comparisons) with ordinality v(c,ord) join private.memory_units m on m.id=(c->>'id')::uuid;
 else comparisons:='[]';end if;
 if length(comparisons::text)>5000 then raise exception 'CONTEXT_TOO_LARGE';end if;

 -- Claim and validation happen without charging. Debit once just before returning
 -- an authorised model input; shared factual indices do not need a model.
 if can_extract and (e.authorization_snapshot->>'scope_type'='personal' or e.p3_kind='shared_pattern') and not exists(select 1 from private.extraction_snapshots where event_id=p_event and token=p_token and charged) then
  uid:=coalesce((e.authorization_snapshot->>'owner_id')::uuid,(select owner_id from private.source_revisions where source_table=e.source_table and source_id=e.source_id));
  select coalesce(sum(calls),0) into total from private.extraction_usage where day=current_date;
  insert into private.extraction_usage(owner_id) values(uid) on conflict do nothing;
  select calls into used from private.extraction_usage where owner_id=uid and day=current_date;
  if used>=4 or total>=40 then raise exception 'RATE_LIMITED';end if;
  update private.extraction_usage set calls=calls+1 where owner_id=uid and day=current_date;
  update private.extraction_snapshots set charged=true where event_id=p_event and token=p_token;
 end if;
 return jsonb_build_object('scope',e.authorization_snapshot->>'scope_type','can_extract',can_extract,'job_kind',e.p3_kind,'source_table',e.source_table,'root_id',e.source_id,'observation_date',(select to_char(origin_at at time zone 'Asia/Shanghai','YYYY-MM-DD') from private.source_revisions where source_table=e.source_table and source_id=e.source_id),'records',records,'comparisons',comparisons);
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
 if exists(select 1 from jsonb_array_elements(s.comparisons) cmp where not exists(select 1 from private.memory_units m where id=(cmp->>'id')::uuid and version=(cmp->>'version')::bigint and m.authorization_snapshot=e.authorization_snapshot and private.memory_unit_valid(id))) then raise exception 'STALE_CONTEXT';end if;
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
 -- A merge may otherwise add an edge back to a descendant. Use a fresh
 -- candidate rather than making an existing inference depend on itself.
 if related.id is not null and exists(select 1 from jsonb_array_elements(s.comparisons) cmp
  where (cmp->>'id')::uuid<>related.id and private.memory_depends_on((cmp->>'id')::uuid,related.id)) then related:=null;end if;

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
  insert into private.memory_units(scope_type,owner_id,relationship_id,memory_type,content,authorization_snapshot,factual_basis,context_tag,confidence,valid_until,operation,related_memory,related_memory_version,confirmation_state)
  values(e.authorization_snapshot->>'scope_type',(e.authorization_snapshot->>'owner_id')::uuid,(e.authorization_snapshot->>'relationship_id')::uuid,kind,body,e.authorization_snapshot,basis,tag,
   case when shared and e.p3_kind='extract' then null else (p_plan->>'confidence')::numeric end,case when shared and e.p3_kind='extract' and e.source_table in ('lightweight_agreements','proposals') then null else clock_timestamp()+make_interval(days=>(p_plan->>'potential_validity_days')::int) end,op,related.id,related.version,case when shared and e.p3_kind='extract' then 'confirmed' else 'candidate' end) returning id into mid;
  for x in select * from jsonb_array_elements(refs) loop insert into private.memory_sources values(mid,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint);end loop;
  for c in select * from jsonb_array_elements(e.authorization_snapshot->'consents') loop insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);end loop;
 end if;

 if not (shared and e.p3_kind='extract') and op<>'NO_OP' then
  insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
   select mid,(cmp->>'id')::uuid,(cmp->>'version')::bigint from jsonb_array_elements(s.comparisons) cmp where (cmp->>'id')::uuid<>mid
   on conflict(memory_id,input_memory_id) do update set input_version=excluded.input_version;
 end if;
 update private.memory_outbox set status='done',result_id=mid where id=p_event;
 if shared and e.p3_kind='extract' and jsonb_array_length(s.sources)>=3 then
  insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot,p3_kind)
   values('upsert',e.source_table,e.source_id,e.source_version,'joint-pattern:'||e.source_table||':'||(e.authorization_snapshot->>'relationship_id')||':'||md5((select jsonb_agg(ref order by ref->>'id') from jsonb_array_elements(s.sources) ref)::text||e.authorization_snapshot::text),e.authorization_snapshot,'shared_pattern') on conflict do nothing;
 end if;
 insert into private.memory_audit(operation,memory_id,status) values(op,mid,'done');return mid;
end $$;

revoke all on function private.memory_depends_on(uuid,uuid),private.memory_unit_valid_before_comparisons(uuid),private.memory_unit_valid(uuid),private.comparison_memory_changed(),private.materialize_memory_inputs(uuid) from public,anon,authenticated,service_role;
revoke all on function public.extraction_job_context(uuid,uuid),public.finish_extraction_job(uuid,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.extraction_job_context(uuid,uuid),public.finish_extraction_job(uuid,uuid,jsonb) to service_role;
commit;
