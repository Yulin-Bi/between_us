-- One advice pipeline for every enabled space. Preferences are optional context only.
begin;
update private.advice_jobs set status='invalid' where status='running';
alter table private.enhanced_advice_jobs rename to advice_input_snapshots;
alter table private.advice_input_snapshots add column preference_version bigint;
create or replace function private.advice_subject_allowed(p_owner uuid,p_relationship uuid) returns boolean language sql security definer set search_path='' stable as $$
 select coalesce((select enabled from public.relationship_advice_settings where owner_id=p_owner and relationship_id=p_relationship),true)
  and exists(select 1 from public.relationships where id=p_relationship and status='active')
  and (select count(*) from public.relationship_members where relationship_id=p_relationship)=2
  and exists(select 1 from public.relationship_members where user_id=p_owner and relationship_id=p_relationship)
  and not exists(select 1 from public.relationship_members m join public.deletion_requests d on d.user_id=m.user_id where m.relationship_id=p_relationship);
$$;
create or replace function public.claim_advice_job(p_limit integer default 50) returns jsonb language plpgsql security definer set search_path='' as $$
declare cfg private.advice_runtime;c record;uid uuid;target uuid;j private.advice_jobs;
 refs jsonb;ids bigint[];start_at timestamptz;w timestamptz;t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();select * into cfg from private.advice_runtime;
 w:=((t at time zone 'Asia/Shanghai')::date+make_interval(hours=>cfg.window_hour)) at time zone 'Asia/Shanghai';
 if t<w or t>=w+make_interval(mins=>cfg.window_minutes) then return null;end if;
 update private.advice_jobs set status='invalid' where status='running' and lease_until<=t and id in(select id from private.advice_input_snapshots);
 for c in select m.user_id owner_id,m.relationship_id from public.relationship_members m order by m.user_id,m.relationship_id loop
  uid:=c.owner_id;start_at:=private.advice_processing_since(uid,c.relationship_id);
  if not private.advice_subject_allowed(uid,c.relationship_id)
   or not exists(select 1 from public.relationships where id=c.relationship_id and status='active')
   or (select count(*) from public.relationship_members where relationship_id=c.relationship_id)<>2
   or not exists(select 1 from public.relationship_members where relationship_id=c.relationship_id and user_id=uid)
   or not coalesce((select enabled from public.relationship_advice_settings where owner_id=uid and relationship_id=c.relationship_id),true)
   or exists(select 1 from public.relationship_members m join public.deletion_requests d on d.user_id=m.user_id where m.relationship_id=c.relationship_id)
   or exists(select 1 from private.advice_input_snapshots where owner_id=uid and relationship_id=c.relationship_id and window_start=w)
   or exists(select 1 from private.advice_jobs where owner_id=uid and relationship_id=c.relationship_id and status='running' and lease_until>t)
   or exists(select 1 from public.relationship_advice where source_user_id=uid and relationship_id=c.relationship_id and created_at>t-make_interval(hours=>cfg.min_interval_hours))
   or exists(select 1 from private.advice_deliveries where owner_id=uid and relationship_id=c.relationship_id and delivered_at>t-make_interval(hours=>cfg.min_interval_hours))
   then continue;end if;
  select user_id into target from public.relationship_members where relationship_id=c.relationship_id and user_id<>uid;
  if exists(select 1 from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id and pause_until>t) then continue;end if;
  select jsonb_agg(jsonb_build_object('id',x.source_id,'revision',x.revision) order by x.id),array_agg(x.id order by x.id) into refs,ids from
   (select e.* from private.advice_source_events e join public.private_notes n on n.id=e.source_id and n.revision=e.revision
    where e.owner_id=uid and e.relationship_id=c.relationship_id and e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
     and n.created_at>=greatest(start_at,t-interval '14 days') order by e.id limit least(greatest(coalesce(p_limit,50),1),50)) x;
  if coalesce(array_length(ids,1),0)<3 or (select count(distinct (n.created_at at time zone 'Asia/Shanghai')::date) from public.private_notes n where refs @> jsonb_build_array(jsonb_build_object('id',n.id)))<2 then continue;end if;
  insert into private.advice_jobs(relationship_id,owner_id,target_id,setting_epoch,membership_epoch,source_epoch,target_epoch,sources,event_ids)
  values(c.relationship_id,uid,target,coalesce((select epoch from private.advice_setting_epochs where relationship_id=c.relationship_id and owner_id=uid),0),
   (select epoch from private.membership_epochs where relationship_id=c.relationship_id),coalesce((select epoch from private.processing_epochs where user_id=uid),0),coalesce((select epoch from private.processing_epochs where user_id=target),0),refs,ids) returning * into j;
  insert into private.advice_input_snapshots(id,owner_id,relationship_id,window_start,window_end,scope_since,recipient_epoch,policy_version,runtime_snapshot,policy_hash)
  values(j.id,uid,c.relationship_id,w,w+make_interval(mins=>cfg.window_minutes),start_at,
   coalesce((select epoch from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id),0),cfg.policy_version,to_jsonb(cfg),(select md5(templates::text) from private.advice_policies where version=cfg.policy_version));
  return jsonb_build_object('id',j.id,'token',j.token);
 end loop;
 return null;
end $$;
create or replace function private.advice_input_valid(p_job uuid,p_token uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.advice_jobs j join private.advice_input_snapshots s on s.id=j.id
  join private.advice_runtime cfg on cfg.singleton
  where j.id=p_job and j.token=p_token and private.advice_job_valid(j) and clock_timestamp()>=s.window_start and clock_timestamp()<s.window_end
   and s.scope_since=private.advice_processing_since(j.owner_id,j.relationship_id) and private.advice_subject_allowed(j.owner_id,j.relationship_id)
   and cfg.policy_version=s.policy_version
   and to_jsonb(cfg)=s.runtime_snapshot and s.policy_hash=(select md5(templates::text) from private.advice_policies where version=cfg.policy_version)
   and (s.preference_version is null or s.preference_version=coalesce((select version from private.memory_consents where owner_id=j.owner_id and relationship_id is null and purpose='profile_memory'),0))
   and s.recipient_epoch=coalesce((select epoch from private.advice_recipient_state where user_id=j.target_id and relationship_id=j.relationship_id),0)
   and not exists(select 1 from private.advice_recipient_state where user_id=j.target_id and relationship_id=j.relationship_id and pause_until>clock_timestamp())
   and not exists(select 1 from public.relationship_advice where source_user_id=j.owner_id and relationship_id=j.relationship_id and created_at>clock_timestamp()-make_interval(hours=>cfg.min_interval_hours))
   and not exists(select 1 from private.advice_deliveries where owner_id=j.owner_id and relationship_id=j.relationship_id and delivered_at>clock_timestamp()-make_interval(hours=>cfg.min_interval_hours))
   and (s.memory_snapshot is null or private.memory_context_valid(s.memory_snapshot,j.owner_id)));
$$;
create or replace function public.advice_job_context(p_job uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs;s private.advice_input_snapshots;m jsonb;refs jsonb;sid uuid;emotions jsonb;preferences jsonb;brief boolean;pref_version bigint;pref_on boolean;
begin
 perform private.lock_ai_state();
 if private.advice_input_valid(p_job,p_token) is not true then raise exception 'STALE_CONTEXT';end if;
 select * into j from private.advice_jobs where id=p_job;select * into s from private.advice_input_snapshots where id=p_job;
 if s.memory_snapshot is null then
  select version,enabled into pref_version,pref_on from private.memory_consents where owner_id=j.owner_id and relationship_id is null and purpose='profile_memory';
  refs:='[]';
  if coalesce(pref_on,false) then
  -- Only questionnaires. P3 inferences, shared memory and other spaces are never queried.
  select jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)) into refs
   from private.memory_units m join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries'
   join private.profile_entries e on e.id=ms.source_id
   where m.owner_id=j.owner_id and m.scope_type='personal' and m.relationship_id is null and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id);
  end if;
  refs:=coalesce(refs,'[]');
  insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at) values(j.owner_id,j.relationship_id,'cross_user_advice',refs,least(j.lease_until,s.window_end)) returning id into sid;
  update private.advice_input_snapshots set memory_snapshot=sid,preference_version=coalesce(pref_version,0) where id=p_job;
 else sid:=s.memory_snapshot;end if;
 select jsonb_agg(jsonb_build_object('field',e.field,'content',m.content)) into preferences
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' join private.profile_entries e on e.id=ms.source_id where snap.id=sid;
 select jsonb_agg(jsonb_build_object('content',n.content,'mood',n.mood) order by e.id) into emotions from private.advice_source_events e
  join public.private_notes n on n.id=e.source_id and n.revision=e.revision where e.id=any(j.event_ids);
 if length(emotions::text)>30000 or length(preferences::text)>1800 then raise exception 'CONTEXT_TOO_LARGE';end if;
 select count(*)>=3 into brief from public.advice_feedback f join public.relationship_advice a on a.id=f.advice_id
  where f.user_id=j.target_id and a.relationship_id=j.relationship_id and f.feedback='not_helpful' and f.updated_at>now()-interval '14 days';
 return jsonb_build_object('emotions',emotions,'confirmed_preferences',coalesce(preferences,'[]'),'recipient_tone',case when brief then 'brief' else 'gentle' end);
end $$;
create or replace function public.publish_relationship_advice(p_job uuid,p_token uuid,p_signal jsonb) returns boolean language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs;s private.advice_input_snapshots;cfg private.advice_runtime;a text;tone text;texts jsonb;mid uuid;x jsonb;
begin
 perform private.lock_ai_state();select * into j from private.advice_jobs where id=p_job;select * into s from private.advice_input_snapshots where id=p_job;
 if j.token=p_token and j.status='done' then return false;end if;
 if private.advice_input_valid(p_job,p_token) is not true or s.memory_snapshot is null then raise exception 'STALE_CONTEXT';end if;
 if jsonb_typeof(p_signal) is distinct from 'object' or (select array_agg(key order by key) from jsonb_object_keys(p_signal) key) is distinct from array['action','shouldSuggest','tone']::text[]
  or jsonb_typeof(p_signal->'shouldSuggest') is distinct from 'boolean' or p_signal->>'action' is null or p_signal->>'action' not in ('none','offer_company','give_space','light_activity')
  or p_signal->>'tone' is null or p_signal->>'tone' not in ('gentle','brief') or ((p_signal->>'shouldSuggest')::boolean)=(p_signal->>'action'='none') then raise exception 'INVALID_SIGNAL';end if;
 select * into cfg from private.advice_runtime;a:=p_signal->>'action';tone:=p_signal->>'tone';
 if (select count(*) from public.advice_feedback f join public.relationship_advice ad on ad.id=f.advice_id where f.user_id=j.target_id and ad.relationship_id=j.relationship_id and f.feedback='not_helpful' and f.updated_at>now()-interval '14 days')>=3 then tone:='brief';end if;
 if a<>'none' and not exists(select 1 from private.advice_deliveries d where d.owner_id=j.owner_id and d.target_id=j.target_id and d.relationship_id=j.relationship_id and d.action=a and d.delivered_at>clock_timestamp()-make_interval(days=>cfg.repeat_days)) then
  texts:=private.advice_template(a,tone);
  insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice,policy_version,created_at)
   values(j.relationship_id,j.owner_id,j.target_id,texts->>'title',texts->>'body',s.policy_version,s.window_start) returning id into mid;
  insert into private.advice_deliveries values(mid,j.owner_id,j.target_id,j.relationship_id,a,clock_timestamp());
  select jsonb_agg(ref||jsonb_build_object('table','private_notes')) into x from jsonb_array_elements(j.sources) ref;
  perform private.record_context('relationship_advice',mid,j.target_id,j.relationship_id,x);
  perform private.attach_memory_context('relationship_advice',mid,s.memory_snapshot);
 end if;
 update private.advice_source_events set processed_at=clock_timestamp() where id=any(j.event_ids);
 insert into public.relationship_advice_settings(relationship_id,owner_id,enabled,last_analyzed_at) values(j.relationship_id,j.owner_id,true,clock_timestamp())
 on conflict(relationship_id,owner_id) do update set last_analyzed_at=excluded.last_analyzed_at;
 update private.advice_jobs set status='done',result_id=mid where id=p_job;
 return mid is not null;
end $$;
create or replace function public.pending_advice_sources(p_limit integer default 2) returns table(relationship_id uuid,source_user_id uuid,last_analyzed_at timestamptz) language sql security definer set search_path='' stable as $$
 select m.relationship_id,m.user_id,s.last_analyzed_at from public.relationship_members m
 left join public.relationship_advice_settings s on s.relationship_id=m.relationship_id and s.owner_id=m.user_id
 where private.advice_subject_allowed(m.user_id,m.relationship_id)
 and exists(select 1 from private.advice_source_events e join private.source_revisions v on v.source_table='private_notes' and v.source_id=e.source_id and v.revision=e.revision and not v.deleted
  where e.owner_id=m.user_id and e.relationship_id=m.relationship_id and e.event_type='upsert' and e.processed_at is null and e.attempts<3 and e.retry_at<=now())
 order by coalesce(s.last_analyzed_at,timestamptz '-infinity'),m.relationship_id,m.user_id
 limit least(greatest(coalesce(p_limit,2),0),20);
$$;

-- Retire the second task protocol and unrestricted text publication entirely.
drop function public.claim_enhanced_advice_job();
drop function public.enhanced_advice_context(uuid,uuid);
drop function public.finish_enhanced_advice(uuid,uuid,jsonb);
drop function public.publish_relationship_advice(uuid,uuid,text,text);
drop function private.enhanced_advice_valid(uuid,uuid);
drop function private.enhanced_advice_enrolled(uuid,uuid);
revoke all on function private.advice_subject_allowed(uuid,uuid),private.advice_input_valid(uuid,uuid) from public,anon,authenticated,service_role;
revoke all on function public.claim_advice_job(integer),public.advice_job_context(uuid,uuid),public.publish_relationship_advice(uuid,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.claim_advice_job(integer),public.advice_job_context(uuid,uuid),public.publish_relationship_advice(uuid,uuid,jsonb) to service_role;
commit;
