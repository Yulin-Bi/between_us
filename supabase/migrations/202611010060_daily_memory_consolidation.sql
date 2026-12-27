-- Daily inferred-memory consolidation. Deterministic facts keep their original path.
begin;
create function private.memory_daily_cutoff(p_at timestamptz default clock_timestamp()) returns timestamptz
language sql immutable set search_path='' as $$
 select (((p_at at time zone 'Asia/Shanghai')-interval '8 hours')::date+time '08:00') at time zone 'Asia/Shanghai';
$$;
create function private.memory_daily_scope(a jsonb) returns text
language sql immutable set search_path='' as $$
 select case when a->>'scope_type'='personal' then 'personal:'||(a->>'owner_id') else 'shared:'||(a->>'relationship_id') end;
$$;
create table private.memory_daily_batches(
 event_id uuid not null references private.memory_outbox on delete cascade, token uuid not null,
 scope_key text not null, window_end timestamptz not null, event_ids uuid[] not null,
 status text not null default 'running' check(status in ('running','done','failed')),
 lease_until timestamptz not null, result_ids uuid[] not null default '{}', created_at timestamptz not null default clock_timestamp(),
 primary key(event_id,token)
);
create unique index memory_daily_scope_lease on private.memory_daily_batches(scope_key) where status='running';
create index memory_daily_space_sources on private.source_revisions(relationship_id,source_table,changed_at) where not deleted;
alter table private.memory_daily_batches enable row level security;
revoke all on private.memory_daily_batches from public,anon,authenticated,service_role;


-- Facts are current source-owned indices, not a legacy inference API.
create or replace function public.claim_extraction_job() returns jsonb
language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;
begin
 perform private.lock_ai_state();
 update private.memory_outbox set status=case when attempts>=3 then 'failed' else 'pending' end,lease_token=null,lease_until=null
  where status='running' and event_type='upsert' and authorization_snapshot->>'scope_type'='shared' and p3_kind='extract' and lease_until<=clock_timestamp();
 loop
  select * into e from private.memory_outbox where event_type='upsert' and status='pending' and attempts<3 and retry_at<=now()
   and authorization_snapshot->>'scope_type'='shared' and p3_kind='extract'
   order by created_at,id for update skip locked limit 1;
  if not found then return null;end if;
  if private.p3_source_enrolled(e.source_table,e.source_id) is not true
   or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
   or not exists(select 1 from private.source_revisions where source_table=e.source_table and source_id=e.source_id and revision=e.source_version and not deleted) then
   update private.memory_outbox set status='cancelled' where id=e.id;continue;
  end if;
  if e.source_table='relationship_wish_cards' and exists(select 1 from public.relationship_wish_cards c join public.lightweight_agreements a on a.card_id=c.id where c.id=e.source_id and c.status='accepted') then
   update private.memory_outbox set status='done' where id=e.id;continue;
  end if;
  update private.memory_outbox set status='running',attempts=attempts+1,lease_token=gen_random_uuid(),lease_until=clock_timestamp()+interval '5 minutes' where id=e.id returning * into e;
  return jsonb_build_object('id',e.id,'token',e.lease_token);
 end loop;
end $$;

-- Materialise bodies only after current source, consent, membership and lease
-- validation. Usage is telemetry only; there is no per-person or site quota.
create or replace function public.extraction_job_context(p_event uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;s private.extraction_snapshots;b private.memory_daily_batches;daily boolean;records jsonb;comparisons jsonb;uid uuid;
begin
 perform private.lock_ai_state();
 select * into e from private.memory_outbox where id=p_event and lease_token=p_token and status='running' and lease_until>clock_timestamp();
 if not found or private.p3_source_enrolled(e.source_table,e.source_id) is not true
  or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot then raise exception 'STALE_CONTEXT';end if;
 select * into b from private.memory_daily_batches where event_id=p_event and token=p_token and status='running' and lease_until>clock_timestamp();
 daily:=found;
 if not daily and (e.authorization_snapshot->>'scope_type'<>'shared' or e.p3_kind<>'extract') then raise exception 'DAILY_JOB_REQUIRED';end if;
 select * into s from private.extraction_snapshots where event_id=p_event and token=p_token;
 if not found then
  if daily then raise exception 'STALE_CONTEXT';end if;
  insert into private.extraction_snapshots(event_id,token,sources,comparisons)
   values(p_event,p_token,jsonb_build_array(jsonb_build_object('table',e.source_table,'id',e.source_id,'revision',e.source_version)),'[]')
   on conflict(event_id) do update set token=excluded.token,sources=excluded.sources,comparisons='[]',charged=false returning * into s;
 end if;
 if exists(select 1 from jsonb_array_elements(s.sources) r where not exists(select 1 from private.source_revisions v
  where v.source_table=r->>'table' and v.source_id=(r->>'id')::uuid and v.revision=(r->>'revision')::bigint and not v.deleted)
  or private.memory_source_authorization(r->>'table',(r->>'id')::uuid) is distinct from e.authorization_snapshot) then raise exception 'STALE_CONTEXT';end if;
 if exists(select 1 from jsonb_array_elements(s.comparisons) c where not exists(select 1 from private.memory_units m
  where m.id=(c->>'id')::uuid and m.version=(c->>'version')::bigint and m.authorization_snapshot=e.authorization_snapshot
   and m.confirmation_state='candidate' and private.memory_unit_valid(m.id))) then raise exception 'STALE_CONTEXT';end if;
 select coalesce(jsonb_agg(jsonb_build_object('source_id',r->>'id','source_table',r->>'table','changed',
   case when daily then exists(select 1 from private.memory_outbox q where q.id=any(b.event_ids) and q.source_id::text=r->>'id') else true end)
   ||private.extraction_record(r->>'table',(r->>'id')::uuid) order by ord),'[]') into records
  from jsonb_array_elements(s.sources) with ordinality x(r,ord);
 select coalesce(jsonb_agg(c||jsonb_build_object('content',m.content) order by ord),'[]') into comparisons
  from jsonb_array_elements(s.comparisons) with ordinality x(c,ord) join private.memory_units m on m.id=(c->>'id')::uuid;
 if jsonb_array_length(records)=0 or octet_length(records::text)+octet_length(comparisons::text)>65536 then raise exception 'CONTEXT_TOO_LARGE';end if;
 if daily and not s.charged then
  uid:=coalesce((e.authorization_snapshot->>'owner_id')::uuid,(select owner_id from private.source_revisions where source_table=e.source_table and source_id=e.source_id));
  insert into private.extraction_usage(owner_id) values(uid) on conflict do nothing;
  update private.extraction_usage set calls=calls+1 where owner_id=uid and day=current_date;
  update private.extraction_snapshots set charged=true where event_id=p_event and token=p_token;
 end if;
 return jsonb_build_object('scope',e.authorization_snapshot->>'scope_type','can_extract',true,'job_kind',e.p3_kind,
  'source_table',e.source_table,'root_id',e.source_id,'records',records,'comparisons',comparisons);
end $$;

-- Only deterministic facts can use this entry point. Inferred candidates must
-- go through the complete daily batch transaction.
create or replace function public.finish_extraction_job(p_event uuid,p_token uuid,p_plan jsonb) returns uuid
language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;s private.extraction_snapshots;data jsonb;basis jsonb;c jsonb;mid uuid;body text;
begin
 perform private.lock_ai_state();
 select * into e from private.memory_outbox where id=p_event and lease_token=p_token for update;
 if not found then raise exception 'FORBIDDEN';end if;
 if e.authorization_snapshot->>'scope_type'<>'shared' or e.p3_kind<>'extract' then raise exception 'DAILY_JOB_REQUIRED';end if;
 if e.status='done' then return e.result_id;end if;
 if e.status<>'running' or e.lease_until<=clock_timestamp() or private.p3_source_enrolled(e.source_table,e.source_id) is not true
  or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
  or not exists(select 1 from private.source_revisions where source_table=e.source_table and source_id=e.source_id and revision=e.source_version and not deleted) then raise exception 'STALE_CONTEXT';end if;
 select * into s from private.extraction_snapshots where event_id=p_event and token=p_token;
 if not found then raise exception 'STALE_CONTEXT';end if;
 data:=private.extraction_record(e.source_table,e.source_id);body:=data->>'content';basis:=p_plan->'factual_basis';
 if p_plan->>'type' is distinct from 'shared_fact' or p_plan->>'concise_content' is distinct from body then raise exception 'INVALID_MEMORY';end if;
 if jsonb_typeof(basis) is distinct from 'array' or jsonb_array_length(basis)<>1 or basis->0->>'source_id' is distinct from e.source_id::text
  or length(btrim(basis->0->>'quote')) not between 1 and 160 or position(basis->0->>'quote' in body)=0 then raise exception 'INVALID_EVIDENCE';end if;
 select m.id into mid from private.memory_units m join private.memory_sources ms on ms.memory_id=m.id where m.memory_type='shared_fact'
  and m.authorization_snapshot=e.authorization_snapshot and ms.source_table=e.source_table and ms.source_id=e.source_id and m.content=body and private.memory_unit_valid(m.id) limit 1;
 if mid is null then
  insert into private.memory_units(scope_type,owner_id,relationship_id,memory_type,content,authorization_snapshot,factual_basis,context_tag,confidence,valid_until,operation,confirmation_state)
   values('shared',null,(e.authorization_snapshot->>'relationship_id')::uuid,'shared_fact',body,e.authorization_snapshot,basis,'joint_fact',null,
    case when e.source_table in ('lightweight_agreements','proposals') then null else clock_timestamp()+interval '180 days' end,'ADD','confirmed') returning id into mid;
  insert into private.memory_sources values(mid,e.source_table,e.source_id,e.source_version);
  for c in select * from jsonb_array_elements(e.authorization_snapshot->'consents') loop
   insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);
  end loop;
 end if;
 update private.memory_outbox set status='done',result_id=mid where id=p_event;
 -- Pattern eligibility is checked by the daily metadata gate, never by calling
 -- a model for an individual fact. Distinct changes coalesce into one batch.
 insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot,p3_kind)
  values('upsert',e.source_table,e.source_id,e.source_version,'daily-pattern:'||md5(e.generation_key),e.authorization_snapshot,'shared_pattern') on conflict do nothing;
 insert into private.memory_audit(operation,memory_id,status) values('fact_index',mid,'done');return mid;
end $$;

create or replace function public.fail_extraction_job(p_event uuid,p_token uuid,p_code text) returns void
language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 update private.memory_outbox set status=case when attempts>=3 then 'failed' else 'pending' end,
  retry_at=clock_timestamp()+interval '5 minutes',lease_token=null,lease_until=null
  where id=p_event and lease_token=p_token and status='running' and authorization_snapshot->>'scope_type'='shared' and p3_kind='extract';
 insert into private.memory_audit(operation,status) values('fact_index','failed');
end $$;

-- Read all eligible changes in this authorization domain. Select by serialized
-- UTF-8 byte cost, not record count; 56 KiB includes a per-record date-anchor
-- reserve, leaving 8 KiB for comparisons and the final 64 KiB model envelope.
-- All skipped changes stay pending for the next batch.
create function private.daily_memory_refs(e private.memory_outbox,p_cutoff timestamptz) returns jsonb
language plpgsql security definer set search_path='' stable as $$
declare r record;refs jsonb:='[]';used_bytes int:=0;cost int;
begin
 for r in
  with eligible as (
   select v.*,exists(select 1 from private.memory_outbox q where q.event_type='upsert' and q.status='pending'
    and q.source_table=v.source_table and q.source_id=v.source_id and q.source_version=v.revision
    and q.authorization_snapshot=e.authorization_snapshot and q.p3_kind=e.p3_kind and q.created_at<=p_cutoff and q.retry_at<=now()) dirty
   from private.source_revisions v where v.source_table=e.source_table and not v.deleted and v.changed_at<=p_cutoff
    and v.relationship_id is not distinct from (e.authorization_snapshot->>'relationship_id')::uuid
    and (e.authorization_snapshot->>'scope_type'='shared' or v.owner_id=(e.authorization_snapshot->>'owner_id')::uuid)
    and private.p3_source_enrolled(v.source_table,v.source_id) and private.memory_source_authorization(v.source_table,v.source_id)=e.authorization_snapshot
    and (v.source_table<>'personal_items' or exists(select 1 from public.personal_items where id=v.source_id and kind='memo'))
  ), support as (
   select source_id from eligible where (e.source_table='private_notes' or e.p3_kind='shared_pattern')
    and (origin_at at time zone 'Asia/Shanghai')::date<>(select (origin_at at time zone 'Asia/Shanghai')::date from eligible where source_id=e.source_id)
    and origin_at>=p_cutoff-interval '30 days' order by dirty desc,origin_at desc,source_id limit 1
  ) select * from eligible where dirty or origin_at>=p_cutoff-interval '30 days'
    order by (source_id=e.source_id) desc,(source_id in (select source_id from support)) desc,dirty desc,
     case when dirty then changed_at end asc,origin_at desc,source_id
 loop
  cost:=octet_length((jsonb_build_object('source_id',r.source_id,'source_table',r.source_table,'changed',r.dirty)||private.extraction_record(r.source_table,r.source_id))::text)+192;
  if cost>57344 and r.source_id=e.source_id then raise exception 'CONTEXT_TOO_LARGE' using errcode='22001';end if;
  if used_bytes+cost<=57344 then
   refs:=refs||jsonb_build_array(jsonb_build_object('table',r.source_table,'id',r.source_id,'revision',r.revision));used_bytes:=used_bytes+cost;
  end if;
  if used_bytes>57144 then exit;end if;
 end loop;
 return refs;
end $$;

create function private.store_daily_memory_plan(e private.memory_outbox,s private.extraction_snapshots,p_plan jsonb) returns uuid
language plpgsql security definer set search_path='' as $$
declare x jsonb;c jsonb;mid uuid;related private.memory_units;kind text;body text;tag text;op text;basis jsonb;refs jsonb;shared boolean;
begin
 op:=p_plan->>'operation';shared:=e.authorization_snapshot->>'scope_type'='shared';
 if (e.source_table='private_notes' or e.p3_kind='shared_pattern') and (jsonb_array_length(s.sources)<3 or
  (select count(distinct (v.origin_at at time zone 'Asia/Shanghai')::date) from jsonb_array_elements(s.sources) r join private.source_revisions v on v.source_table=r->>'table' and v.source_id=(r->>'id')::uuid)<2) then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 kind:=p_plan->>'type';body:=btrim(p_plan->>'concise_content');tag:=p_plan->>'context_tag';basis:=p_plan->'factual_basis';
 if op is null or op not in ('ADD','MERGE','REVIEW_REQUIRED') or kind is null or kind not in ('preference','goal','episode','pattern')
  or body is null or length(body) not between 1 and 300 or tag is null or tag not in ('care','communication','tone','avoid','goal','event','emotion_pattern')
  or jsonb_typeof(basis) is distinct from 'array' or jsonb_array_length(basis) not between 1 and 12
  or (p_plan->>'confidence') is null or (p_plan->>'confidence')::numeric not between 0 and 1 or (p_plan->>'potential_validity_days') is null or (p_plan->>'potential_validity_days')::int not between 1 and 180 then raise exception 'INVALID_MEMORY';end if;
 -- Every evidence quote must occur literally in an actual authorised input.
 for x in select * from jsonb_array_elements(basis) loop
  if length(btrim(x->>'quote')) not between 2 and 160 or not exists(select 1 from jsonb_array_elements(s.sources) r
   where r->>'id'=x->>'source_id' and position(x->>'quote' in private.extraction_record(r->>'table',(r->>'id')::uuid)->>'content')>0) then raise exception 'INVALID_EVIDENCE';end if;
 end loop;
 if e.source_table='private_notes' and (kind<>'pattern' or tag<>'emotion_pattern' or jsonb_array_length(s.sources)<3
   or (select count(distinct ((private.extraction_record(e.source_table,(ev->>'source_id')::uuid)->>'at')::timestamptz at time zone 'Asia/Shanghai')::date) from jsonb_array_elements(basis) ev)<2) then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 if (e.source_table='private_notes' or e.p3_kind='shared_pattern') and (select count(distinct b->>'source_id') from jsonb_array_elements(basis) b)<3 then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 if shared and e.p3_kind='shared_pattern' and (kind<>'pattern' or jsonb_array_length(s.sources)<3
  or (select count(distinct ((private.extraction_record(e.source_table,(ev->>'source_id')::uuid)->>'at')::timestamptz at time zone 'Asia/Shanghai')::date) from jsonb_array_elements(basis) ev)<2) then raise exception 'INSUFFICIENT_EVIDENCE';end if;
 if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then raise exception 'INVALID_MEMORY';end if;
 -- All supplied raw records remain dependencies, including uncited context.
 refs:=s.sources;
 select * into related from private.memory_units m where m.authorization_snapshot=e.authorization_snapshot and m.memory_type=kind and m.context_tag=tag and private.memory_unit_valid(m.id)
  order by (m.content=body) desc,m.confirmation_state desc,m.updated_at desc limit 1;
 -- A merge may otherwise add an edge back to a descendant. Use a fresh
 -- candidate rather than making an existing inference depend on itself.
 if related.id is not null and exists(select 1 from jsonb_array_elements(s.comparisons) cmp
  where (cmp->>'id')::uuid<>related.id and private.memory_depends_on((cmp->>'id')::uuid,related.id)) then related:=null;end if;

 if related.id is not null and related.content=body then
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
   (p_plan->>'confidence')::numeric,clock_timestamp()+make_interval(days=>(p_plan->>'potential_validity_days')::int),op,related.id,related.version,'candidate') returning id into mid;
  for x in select * from jsonb_array_elements(refs) loop insert into private.memory_sources values(mid,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint);end loop;
  for c in select * from jsonb_array_elements(e.authorization_snapshot->'consents') loop insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);end loop;
 end if;

 if op<>'NO_OP' then
  insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
   select mid,m.id,m.version from jsonb_array_elements(s.comparisons) cmp join private.memory_units m on m.id=(cmp->>'id')::uuid where m.id<>mid
   on conflict(memory_id,input_memory_id) do update set input_version=excluded.input_version;
 end if;
 insert into private.memory_audit(operation,memory_id,status) values(op,mid,'done');return mid;
end $$;


create function public.claim_daily_memory_job() returns jsonb
language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;b private.memory_daily_batches;refs jsonb;comparisons jsonb;ids uuid[];
 cutoff timestamptz:=private.memory_daily_cutoff();batch_token uuid;key text;ready boolean;scanned int:=0;
begin
 perform private.lock_ai_state();
 -- Recover every member of an expired batch together; an old token can never
 -- acknowledge its replacement. Facts have independent leases as before.
 for b in select * from private.memory_daily_batches where status='running' and lease_until<=clock_timestamp() loop
  update private.memory_outbox set status=case when attempts>=3 then 'failed' else 'pending' end,lease_token=null,lease_until=null
   where id=any(b.event_ids) and lease_token=b.token and status='running';
  update private.memory_daily_batches set status='failed' where event_id=b.event_id and token=b.token;
 end loop;
 delete from private.memory_daily_batches where (event_id,token) in
  (select event_id,token from private.memory_daily_batches where status<>'running' and created_at<now()-interval '7 days' order by created_at limit 100);
 loop
  scanned:=scanned+1;if scanned>100 then return null;end if;
  select * into e from private.memory_outbox q where event_type='upsert' and status='pending' and attempts<3
   and created_at<=cutoff and retry_at<=now() and (authorization_snapshot->>'scope_type'='personal' or p3_kind='shared_pattern')
   and not exists(select 1 from private.memory_daily_batches d where d.scope_key=private.memory_daily_scope(q.authorization_snapshot) and d.status='running')
   order by created_at,id for update skip locked limit 1;
  if not found then return null;end if;
  if private.p3_source_enrolled(e.source_table,e.source_id) is not true
   or private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot
   or not exists(select 1 from private.source_revisions where source_table=e.source_table and source_id=e.source_id and revision=e.source_version and not deleted)
   or (e.source_table='personal_items' and not exists(select 1 from public.personal_items where id=e.source_id and kind='memo')) then
   update private.memory_outbox set status='cancelled' where id=e.id;continue;
  end if;
  if exists(select 1 from private.source_revisions where source_table=e.source_table and source_id=e.source_id and changed_at>cutoff) then
   update private.memory_outbox set retry_at=cutoff+interval '1 day' where id=e.id;continue;
  end if;
  if e.source_table='private_notes' or e.p3_kind='shared_pattern' then
   select count(*)>=3 and count(distinct (v.origin_at at time zone 'Asia/Shanghai')::date)>=2 into ready
    from private.source_revisions v where v.source_table=e.source_table and not v.deleted and v.changed_at<=cutoff
     and v.relationship_id is not distinct from (e.authorization_snapshot->>'relationship_id')::uuid
     and (e.authorization_snapshot->>'scope_type'='shared' or v.owner_id=(e.authorization_snapshot->>'owner_id')::uuid)
     and private.p3_source_enrolled(v.source_table,v.source_id)
     and private.memory_source_authorization(v.source_table,v.source_id)=e.authorization_snapshot
     and (v.origin_at>=cutoff-interval '30 days' or exists(select 1 from private.memory_outbox q where q.source_table=v.source_table and q.source_id=v.source_id
      and q.source_version=v.revision and q.status='pending' and q.created_at<=cutoff and q.retry_at<=now() and q.authorization_snapshot=e.authorization_snapshot and q.p3_kind=e.p3_kind));
   if not ready then
    update private.memory_outbox set retry_at=cutoff+interval '1 day' where status='pending' and source_table=e.source_table
     and authorization_snapshot=e.authorization_snapshot and p3_kind=e.p3_kind and created_at<=cutoff;continue;
   end if;
  end if;
  begin refs:=private.daily_memory_refs(e,cutoff);
  exception when sqlstate '22001' then
   update private.memory_outbox set status='failed' where id=e.id;
   insert into private.memory_audit(operation,status) values('daily_consolidation','CONTEXT_TOO_LARGE');continue;
  end;
  select array_agg(q.id order by q.created_at,q.id) into ids from private.memory_outbox q
   where event_type='upsert' and status='pending' and attempts<3 and q.created_at<=cutoff and q.retry_at<=now()
    and q.source_table=e.source_table and q.p3_kind=e.p3_kind and q.authorization_snapshot=e.authorization_snapshot
    and exists(select 1 from jsonb_array_elements(refs) r where r->>'id'=q.source_id::text and (r->>'revision')::bigint=q.source_version);
  ready:=jsonb_array_length(refs)>0;
  if e.source_table='private_notes' or e.p3_kind='shared_pattern' then
   select count(*)>=3 and count(distinct (v.origin_at at time zone 'Asia/Shanghai')::date)>=2 into ready
    from jsonb_array_elements(refs) r join private.source_revisions v on v.source_table=r->>'table' and v.source_id=(r->>'id')::uuid;
  end if;
  if not ready then
   -- Evidence-insufficient changes remain pending, with no prose read or charge.
   update private.memory_outbox set retry_at=cutoff+interval '1 day' where id=any(ids);continue;
  end if;
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'type',m.memory_type,'tag',m.context_tag)),'[]') into comparisons
   from (select * from private.memory_units where authorization_snapshot=e.authorization_snapshot and confirmation_state='candidate'
    and length(content)<=300 and private.memory_unit_valid(id)
    order by (memory_type=case when e.source_table='private_notes' or e.p3_kind='shared_pattern' then 'pattern' else 'goal' end) desc,updated_at desc,id limit 5) m;
  batch_token:=gen_random_uuid();key:=private.memory_daily_scope(e.authorization_snapshot);
  update private.memory_outbox set status='running',attempts=attempts+1,lease_token=batch_token,lease_until=clock_timestamp()+interval '5 minutes' where id=any(ids);
  insert into private.extraction_snapshots(event_id,token,sources,comparisons) values(e.id,batch_token,refs,comparisons)
   on conflict(event_id) do update set token=excluded.token,sources=excluded.sources,comparisons=excluded.comparisons,charged=false;
  insert into private.memory_daily_batches(event_id,token,scope_key,window_end,event_ids,lease_until)
   values(e.id,batch_token,key,cutoff,ids,clock_timestamp()+interval '5 minutes');
  return jsonb_build_object('id',e.id,'token',batch_token);
 end loop;
end $$;


create function public.finish_daily_memory_job(p_event uuid,p_token uuid,p_plans jsonb) returns uuid[]
language plpgsql security definer set search_path='' as $$
declare b private.memory_daily_batches;e private.memory_outbox;s private.extraction_snapshots;x jsonb;mid uuid;results uuid[]:='{}';
begin
 perform private.lock_ai_state();
 select * into b from private.memory_daily_batches where event_id=p_event and token=p_token for update;
 if not found then raise exception 'FORBIDDEN';end if;
 if b.status='done' then return b.result_ids;end if;
 if b.status<>'running' or b.lease_until<=clock_timestamp() then raise exception 'STALE_CONTEXT';end if;
 select * into e from private.memory_outbox where id=p_event and lease_token=p_token and status='running' and lease_until>clock_timestamp();
 if not found then raise exception 'STALE_CONTEXT';end if;
 select * into s from private.extraction_snapshots where event_id=p_event and token=p_token and charged;
 if not found then raise exception 'STALE_CONTEXT';end if;
 -- Validate the exact frozen input set before applying any candidate. Every
 -- candidate is then stored in this same transaction under the shared gate.
 if exists(select 1 from private.memory_outbox q where id=any(b.event_ids) and
  (q.status<>'running' or q.lease_token is distinct from p_token or q.lease_until<=clock_timestamp()
   or private.p3_source_enrolled(q.source_table,q.source_id) is not true
   or private.memory_source_authorization(q.source_table,q.source_id) is distinct from q.authorization_snapshot
   or not exists(select 1 from private.source_revisions v where v.source_table=q.source_table and v.source_id=q.source_id and v.revision=q.source_version and not v.deleted))) then raise exception 'STALE_CONTEXT';end if;
 if exists(select 1 from jsonb_array_elements(s.sources) r where not exists(select 1 from private.source_revisions v
  where v.source_table=r->>'table' and v.source_id=(r->>'id')::uuid and v.revision=(r->>'revision')::bigint and not v.deleted)
  or private.memory_source_authorization(r->>'table',(r->>'id')::uuid) is distinct from e.authorization_snapshot) then raise exception 'STALE_CONTEXT';end if;
 if exists(select 1 from jsonb_array_elements(s.comparisons) c where not exists(select 1 from private.memory_units m where m.id=(c->>'id')::uuid
  and m.version=(c->>'version')::bigint and m.authorization_snapshot=e.authorization_snapshot and private.memory_unit_valid(m.id))) then raise exception 'STALE_CONTEXT';end if;
 if jsonb_typeof(p_plans) is distinct from 'array' or jsonb_array_length(p_plans)>12 then raise exception 'INVALID_MEMORY';end if;
 for x in select * from jsonb_array_elements(p_plans) loop
  if x->>'type'='shared_fact' or (e.authorization_snapshot->>'scope_type'='shared' and x->>'type'<>'pattern') then raise exception 'INVALID_MEMORY';end if;
  if not exists(select 1 from jsonb_array_elements(x->'factual_basis') f join private.memory_outbox q
   on q.source_id::text=f->>'source_id' where q.id=any(b.event_ids)) then raise exception 'INVALID_EVIDENCE';end if;
  mid:=private.store_daily_memory_plan(e,s,x);
  if mid is not null then results:=array_append(results,mid);end if;
 end loop;
 update private.memory_outbox set status='done',result_id=results[1] where id=any(b.event_ids) and lease_token=p_token;
 update private.memory_daily_batches set status='done',result_ids=results where event_id=p_event and token=p_token;
 insert into private.memory_audit(operation,status) values('daily_consolidation',case when cardinality(results)=0 then 'NO_OP' else 'done' end);
 return results;
end $$;


create function public.fail_daily_memory_job(p_event uuid,p_token uuid,p_code text) returns void
language plpgsql security definer set search_path='' as $$
declare b private.memory_daily_batches;
begin
 perform private.lock_ai_state();
 select * into b from private.memory_daily_batches where event_id=p_event and token=p_token and status='running' for update;
 if not found then return;end if;
 update private.memory_outbox set status=case when p_code<>'RATE_LIMITED' and attempts>=3 then 'failed' else 'pending' end,
  attempts=case when p_code='RATE_LIMITED' then greatest(attempts-1,0) else attempts end,
  retry_at=case when p_code in ('RATE_LIMITED','STALE_CONTEXT') then private.memory_daily_cutoff()+interval '1 day'
    else clock_timestamp()+case when attempts=1 then interval '5 minutes' else interval '15 minutes' end end,
  lease_token=null,lease_until=null where id=any(b.event_ids) and lease_token=p_token and status='running';
 update private.memory_daily_batches set status='failed' where event_id=p_event and token=p_token;
 insert into private.memory_audit(operation,status) values('daily_consolidation',case when p_code in ('RATE_LIMITED','STALE_CONTEXT','MODEL_UNAVAILABLE','MODEL_NOT_CONFIGURED') then p_code else 'INVALID_OUTPUT' end);
end $$;


-- No renamed historical extraction implementations are retained. The public
-- fact and daily endpoints above are the only P3 worker paths.
revoke all on function private.memory_daily_cutoff(timestamptz),private.memory_daily_scope(jsonb),private.daily_memory_refs(private.memory_outbox,timestamptz),
 private.store_daily_memory_plan(private.memory_outbox,private.extraction_snapshots,jsonb) from public,anon,authenticated,service_role;
revoke all on function public.claim_extraction_job(),public.extraction_job_context(uuid,uuid),public.finish_extraction_job(uuid,uuid,jsonb),public.fail_extraction_job(uuid,uuid,text),
 public.claim_daily_memory_job(),public.finish_daily_memory_job(uuid,uuid,jsonb),public.fail_daily_memory_job(uuid,uuid,text) from public,anon,authenticated;
grant execute on function public.claim_extraction_job(),public.extraction_job_context(uuid,uuid),public.finish_extraction_job(uuid,uuid,jsonb),public.fail_extraction_job(uuid,uuid,text),
 public.claim_daily_memory_job(),public.finish_daily_memory_job(uuid,uuid,jsonb),public.fail_daily_memory_job(uuid,uuid,text) to service_role;
commit;
