-- P3 extraction is bounded and explicitly enrolled. No raw bodies are stored in jobs.
begin;
alter table private.memory_outbox add column p3_kind text not null default 'extract' check(p3_kind in ('extract','shared_pattern'));
create table private.extraction_usage(owner_id uuid not null references auth.users on delete cascade,day date not null default current_date,calls int not null default 0,primary key(owner_id,day));
create table private.extraction_snapshots(event_id uuid primary key references private.memory_outbox on delete cascade,token uuid not null,
 sources jsonb not null, comparisons jsonb not null,charged boolean not null default false);
alter table private.extraction_usage enable row level security;
alter table private.extraction_snapshots enable row level security;
revoke all on private.extraction_usage,private.extraction_snapshots from public,anon,authenticated,service_role;

create function private.p3_source_enrolled(p_table text,p_id uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.source_revisions v where source_table=p_table and source_id=p_id and not deleted and
  ((p_table in ('relationship_wish_cards','lightweight_agreements','proposals')) or
   (p_table in ('personal_items','private_notes') and exists(select 1 from private.memory_consents c where c.owner_id=v.owner_id and c.purpose='source_memory' and c.enabled and p_table=any(c.source_tables)))))
  and private.memory_source_authorization(p_table,p_id) is not null;
$$;
create function private.extraction_record(p_table text,p_id uuid) returns jsonb language plpgsql security definer set search_path='' stable as $$
declare data jsonb;
begin
 -- Call only after metadata authorization and source revision validation.
 if p_table='personal_items' then select jsonb_build_object('content',content,'kind',kind,'at',created_at) into data from public.personal_items where id=p_id and kind='memo';
 elsif p_table='private_notes' then select jsonb_build_object('content',content,'mood',mood,'at',created_at) into data from public.private_notes where id=p_id;
 elsif p_table='relationship_wish_cards' then select jsonb_build_object('content',public_content,'status',status,'at',created_at) into data from public.relationship_wish_cards where id=p_id;
 elsif p_table='lightweight_agreements' then select jsonb_build_object('content',title,'sender_done',sender_done,'recipient_done',recipient_done,'at',created_at) into data from public.lightweight_agreements where id=p_id;
 elsif p_table='proposals' then select jsonb_build_object('content',title,'status',status,'at',created_at) into data from public.proposals where id=p_id;end if;
 return data;
end $$;
create function public.claim_extraction_job() returns jsonb language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;
begin
 perform private.lock_ai_state();
 update private.memory_outbox set status=case when attempts>=3 then 'failed' else 'pending' end,lease_token=null,lease_until=null where status='running' and event_type='upsert' and lease_until<=clock_timestamp();
 loop
  select * into e from private.memory_outbox where event_type='upsert' and status='pending' and attempts<3 and retry_at<=now()
   and source_table in ('personal_items','private_notes','relationship_wish_cards','lightweight_agreements','proposals')
   and private.p3_source_enrolled(source_table,source_id)
   order by created_at,id for update skip locked limit 1;
  if not found then return null;end if;
  if private.memory_source_authorization(e.source_table,e.source_id) is distinct from e.authorization_snapshot or not exists(select 1 from private.source_revisions where source_table=e.source_table and source_id=e.source_id and revision=e.source_version and not deleted) then
   update private.memory_outbox set status='cancelled' where id=e.id;continue;end if;
  -- Changes to a todo still invalidate dependent state, but do not call a model.
  if e.source_table='personal_items' and not exists(select 1 from public.personal_items where id=e.source_id and kind='memo') then
   update private.memory_outbox set status='done' where id=e.id;continue;end if;
  if e.source_table='relationship_wish_cards' and exists(select 1 from public.relationship_wish_cards c join public.lightweight_agreements a on a.card_id=c.id where c.id=e.source_id and c.status='accepted') then
   update private.memory_outbox set status='done' where id=e.id;continue;end if;
  update private.memory_outbox set status='running',attempts=attempts+1,lease_token=gen_random_uuid(),lease_until=clock_timestamp()+interval '5 minutes' where id=e.id returning * into e;
  return jsonb_build_object('id',e.id,'token',e.lease_token);
 end loop;
end $$;
create function public.extraction_job_context(p_event uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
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
   (select * from private.memory_units m where m.authorization_snapshot=e.authorization_snapshot and private.memory_unit_valid(m.id)
    order by updated_at desc,id limit 5) m;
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
 return jsonb_build_object('scope',e.authorization_snapshot->>'scope_type','can_extract',can_extract,'job_kind',e.p3_kind,'source_table',e.source_table,'root_id',e.source_id,'records',records,'comparisons',comparisons);
end $$;
create function public.finish_extraction_job(p_event uuid,p_token uuid,p_plan jsonb) returns uuid language plpgsql security definer set search_path='' as $$
declare e private.memory_outbox;s private.extraction_snapshots;x jsonb;c jsonb;mid uuid;related private.memory_units;kind text;body text;tag text;op text;basis jsonb;shared boolean;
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
 select * into related from private.memory_units m where m.authorization_snapshot=e.authorization_snapshot and m.memory_type=kind and m.context_tag=tag and private.memory_unit_valid(m.id)
  order by (m.content=body) desc,m.confirmation_state desc,m.updated_at desc limit 1;
 if related.id is not null and related.content=body and (related.confirmation_state='confirmed' or (select count(*) from private.memory_sources where memory_id=related.id)<=14) then
  if related.confirmation_state='confirmed' then op:='NO_OP';mid:=related.id;
  else
   -- Exact duplicate candidates merge source evidence in the same checked scope.
   for x in select * from jsonb_array_elements(s.sources) loop insert into private.memory_sources values(related.id,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint) on conflict do nothing;end loop;
   update private.memory_units set version=version+1,operation='MERGE',updated_at=clock_timestamp(),valid_until=greatest(valid_until,clock_timestamp()+make_interval(days=>(p_plan->>'potential_validity_days')::int)) where id=related.id;
   op:='MERGE';mid:=related.id;
  end if;
 else
  op:=case when related.id is not null or (kind='preference' and exists(select 1 from private.profile_entries where owner_id=(e.authorization_snapshot->>'owner_id')::uuid)) then 'REVIEW_REQUIRED' else 'ADD' end;
  insert into private.memory_units(scope_type,owner_id,relationship_id,memory_type,content,authorization_snapshot,factual_basis,context_tag,confidence,valid_until,operation,related_memory,confirmation_state)
  values(e.authorization_snapshot->>'scope_type',(e.authorization_snapshot->>'owner_id')::uuid,(e.authorization_snapshot->>'relationship_id')::uuid,kind,body,e.authorization_snapshot,basis,tag,
   case when shared and e.p3_kind='extract' then null else (p_plan->>'confidence')::numeric end,case when shared and e.p3_kind='extract' and e.source_table in ('lightweight_agreements','proposals') then null else clock_timestamp()+make_interval(days=>(p_plan->>'potential_validity_days')::int) end,op,related.id,case when shared and e.p3_kind='extract' then 'confirmed' else 'candidate' end) returning id into mid;
  for x in select * from jsonb_array_elements(s.sources) loop insert into private.memory_sources values(mid,x->>'table',(x->>'id')::uuid,(x->>'revision')::bigint);end loop;
  for c in select * from jsonb_array_elements(e.authorization_snapshot->'consents') loop insert into private.memory_dependencies values(mid,(c->>'id')::uuid,(c->>'version')::bigint);end loop;
 end if;
 update private.memory_outbox set status='done',result_id=mid where id=p_event;
 if shared and e.p3_kind='extract' and e.source_table='relationship_wish_cards' and jsonb_array_length(s.sources)>=3 then
  insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot,p3_kind)
   values('upsert',e.source_table,e.source_id,e.source_version,'joint-pattern:'||(e.authorization_snapshot->>'relationship_id')||':'||md5((select jsonb_agg(ref order by ref->>'id') from jsonb_array_elements(s.sources) ref)::text||e.authorization_snapshot::text),e.authorization_snapshot,'shared_pattern') on conflict do nothing;
 end if;
 insert into private.memory_audit(operation,memory_id,status) values(op,mid,'done');return mid;
end $$;
create function public.fail_extraction_job(p_event uuid,p_token uuid,p_code text) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 update private.memory_outbox set status=case when p_code<>'RATE_LIMITED' and attempts>=3 then 'failed' else 'pending' end,attempts=case when p_code='RATE_LIMITED' then greatest(attempts-1,0) else attempts end,retry_at=clock_timestamp()+case when p_code='RATE_LIMITED' then interval '1 day' when attempts=1 then interval '5 minutes' else interval '15 minutes' end,lease_token=null,lease_until=null
 where id=p_event and lease_token=p_token and status='running';
 insert into private.memory_audit(operation,status) values('extraction',case when p_code in ('RATE_LIMITED','STALE_CONTEXT','MODEL_UNAVAILABLE','MODEL_NOT_CONFIGURED') then p_code else 'INVALID_OUTPUT' end);
end $$;
create function public.maintain_memory_batch() returns integer language plpgsql security definer set search_path='' as $$
declare n int;
begin
 perform private.lock_ai_state();
 with expired as(select id from private.memory_units where lifecycle_state='active' and not exists(select 1 from private.memory_sources where memory_id=memory_units.id and source_table='profile_entries')
  and not (memory_type='preference' and confirmation_state='confirmed')
  and not (memory_type='shared_fact' and exists(select 1 from private.memory_sources where memory_id=memory_units.id and source_table in ('lightweight_agreements','proposals')))
  and (valid_until<=now() or updated_at<now()-interval '180 days') order by updated_at limit 100),
 archived as(update private.memory_units set lifecycle_state='archived',version=version+1 where id in(select id from expired) returning id)
 insert into private.memory_audit(operation,memory_id,status) select 'archive',id,'done' from archived;
 get diagnostics n=ROW_COUNT;
 delete from private.extraction_snapshots where event_id in(select id from private.memory_outbox where status in ('done','failed','cancelled') and created_at<now()-interval '7 days');
 delete from private.extraction_usage where day<current_date-30;
 update private.memory_outbox set status='cancelled' where id in(select id from private.memory_outbox where event_type='upsert' and status='pending'
  and private.memory_source_authorization(source_table,source_id) is distinct from authorization_snapshot order by created_at,id limit 100);
 return n;
end $$;
-- Rebuild remaining evidence after one source changes, with a new idempotency
-- generation. Never reconstruct from the deleted body's cached model output.
create function private.queue_memory_survivors() returns trigger language plpgsql security definer set search_path='' as $$
declare v record;a jsonb;
begin
 if TG_OP<>'UPDATE' then return null;end if;
 for v in select distinct r.* from private.memory_sources s join private.memory_sources other on other.memory_id=s.memory_id
  join private.source_revisions r on r.source_table=other.source_table and r.source_id=other.source_id
  where s.source_table=new.source_table and s.source_id=new.source_id and (r.source_table,r.source_id)<>(new.source_table,new.source_id) and not r.deleted loop
  a:=private.memory_source_authorization(v.source_table,v.source_id);
  if a is not null then insert into private.memory_outbox(event_type,source_table,source_id,source_version,generation_key,authorization_snapshot)
   values('upsert',v.source_table,v.source_id,v.revision,v.source_table||':'||v.source_id||':'||v.revision||':'||md5(a::text)||':survivor:'||new.source_id||':'||new.revision,a) on conflict do nothing;end if;
 end loop;return null;
end $$;
create trigger p3_survivors after update on private.source_revisions for each row execute function private.queue_memory_survivors();
revoke all on function private.p3_source_enrolled(text,uuid),private.extraction_record(text,uuid),private.queue_memory_survivors() from public,anon,authenticated,service_role;
revoke all on function public.claim_extraction_job(),public.extraction_job_context(uuid,uuid),public.finish_extraction_job(uuid,uuid,jsonb),public.fail_extraction_job(uuid,uuid,text),public.maintain_memory_batch() from public,anon,authenticated;
grant execute on function public.claim_extraction_job(),public.extraction_job_context(uuid,uuid),public.finish_extraction_job(uuid,uuid,jsonb),public.fail_extraction_job(uuid,uuid,text),public.maintain_memory_batch() to service_role;
commit;
