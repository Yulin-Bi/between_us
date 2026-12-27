-- P4a: explicitly enrolled, scheduled preference-enhanced advice. P4b stays off.
begin;
alter table private.memory_consents add column advice_notice_version text;
alter table private.memory_context_snapshots drop constraint memory_context_snapshots_scene_check;
alter table private.memory_context_snapshots add check(scene in ('personal_chat','memo_review','emotion_review','cross_user_advice'));
alter table public.relationship_advice add column policy_version text not null default 'legacy-v1';
create table public.advice_feedback (
 advice_id uuid not null references public.relationship_advice on delete cascade,
 user_id uuid not null references auth.users on delete cascade,
 feedback text not null check(feedback in ('helpful','not_helpful','not_now')),
 reason text check(reason in ('too_generic','not_relevant','offensive')),
 policy_version text not null,created_at timestamptz not null default clock_timestamp(),
 updated_at timestamptz not null default clock_timestamp(),primary key(advice_id,user_id)
);
alter table public.advice_feedback enable row level security;
revoke all on public.advice_feedback from public,anon,authenticated,service_role;
grant select on public.advice_feedback to authenticated;
create policy feedback_read on public.advice_feedback for select to authenticated using(user_id=auth.uid());

-- No private input, signal, trigger time or source reference is exposed here.
create table private.advice_policies (
 version text primary key, offline_pass boolean not null default false,
 model_evaluated boolean not null default false, reviewed_by text, approved_at timestamptz,
 evaluation_ref text,templates jsonb not null default '{}',created_at timestamptz not null default clock_timestamp()
);
insert into private.advice_policies(version,evaluation_ref) values('p4a-template-v1','builtin-baseline');
create table private.advice_runtime (
 singleton boolean primary key default true check(singleton),
 policy_version text not null references private.advice_policies,
 window_hour int not null default 20 check(window_hour between 0 and 23),
 window_minutes int not null default 60 check(window_minutes between 5 and 60),
 min_interval_hours int not null default 48 check(min_interval_hours>=24),
 repeat_days int not null default 7 check(repeat_days between 7 and 30)
);
insert into private.advice_runtime(policy_version) values('p4a-template-v1');
create table private.advice_recipient_state (
 user_id uuid not null references auth.users on delete cascade,
 relationship_id uuid not null references public.relationships on delete cascade,
 epoch bigint not null default 1,pause_until timestamptz,primary key(user_id,relationship_id)
);
create table private.enhanced_advice_jobs (
 id uuid primary key references private.advice_jobs on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,
 relationship_id uuid not null references public.relationships on delete cascade,
 window_start timestamptz not null,window_end timestamptz not null,
 consent_id uuid not null references private.memory_consents on delete cascade,
 consent_version bigint not null,memory_snapshot uuid,
 recipient_epoch bigint not null default 0,policy_version text not null,
 runtime_snapshot jsonb not null,policy_hash text not null,
 unique(owner_id,relationship_id,window_start)
);
-- Finite action retained privately only to suppress repeated deliveries, not as a profile.
create table private.advice_deliveries (
 advice_id uuid primary key references public.relationship_advice on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,
 target_id uuid not null references auth.users on delete cascade,
 relationship_id uuid not null references public.relationships on delete cascade,
 action text not null check(action in ('offer_company','give_space','light_activity')),
 delivered_at timestamptz not null
);
create table private.advice_artifact_authorizations (
 advice_id uuid primary key references public.relationship_advice on delete cascade,
 consent_id uuid not null references private.memory_consents on delete cascade,
 consent_version bigint not null
);
do $$declare t text;begin foreach t in array array['advice_policies','advice_runtime','advice_recipient_state','enhanced_advice_jobs','advice_deliveries','advice_artifact_authorizations'] loop
 execute format('alter table private.%I enable row level security',t);
 execute format('revoke all on private.%I from public,anon,authenticated,service_role',t);
end loop;end $$;

create function private.enhanced_advice_enrolled(p_owner uuid,p_relationship uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id
  where c.owner_id=p_owner and c.relationship_id=p_relationship and c.purpose='cross_user_advice' and c.enabled
   and c.advice_notice_version='p4a-notice-v1'
   and c.membership_epoch=e.epoch and c.source_tables=array['profile_entries','private_notes']::text[]);
$$;
-- A dedicated, versioned acknowledgement is needed. The generic RPC cannot opt in.
alter function public.set_memory_consent(text,boolean,uuid,text[],timestamptz) rename to set_memory_consent_before_p4;
alter function public.set_memory_consent_before_p4(text,boolean,uuid,text[],timestamptz) set schema private;
create function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,p_sources text[] default '{}',p_since timestamptz default null) returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if p_purpose='cross_user_advice' and p_enabled then raise exception 'ADVICE_ACK_REQUIRED';end if;
 return private.set_memory_consent_before_p4(p_purpose,p_enabled,p_relationship,p_sources,p_since);
end $$;
create function public.set_cross_user_advice(p_relationship uuid,p_enabled boolean,p_notice_version text default null) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();result jsonb;c private.memory_consents;
begin
 perform private.lock_ai_state();
 if uid is null or p_enabled is null or not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 if p_enabled and (p_notice_version is distinct from 'p4a-notice-v1' or
  (select count(*) from public.relationship_members where relationship_id=p_relationship)<>2 or
  not exists(select 1 from public.relationships where id=p_relationship and status='active')) then raise exception 'ADVICE_ACK_REQUIRED';end if;
 select * into c from private.memory_consents where owner_id=uid and relationship_id=p_relationship and purpose='cross_user_advice';
 if c.enabled is not distinct from p_enabled and (not p_enabled or private.enhanced_advice_enrolled(uid,p_relationship)) then
  return jsonb_build_object('enabled',p_enabled);end if;
 result:=private.set_memory_consent_before_p4('cross_user_advice',p_enabled,p_relationship,array['profile_entries','private_notes'],null);
 if p_enabled then
  update private.memory_consents set advice_notice_version='p4a-notice-v1' where owner_id=uid and relationship_id=p_relationship and purpose='cross_user_advice';
 end if;
 insert into private.memory_audit(actor_id,operation,purpose,status) values(uid,'p4a-notice-v1','cross_user_advice',case when p_enabled then 'accepted' else 'withdrawn' end);
 return result;
end $$;
alter function public.list_memory_consents() rename to list_memory_consents_before_p4;
alter function public.list_memory_consents_before_p4() set schema private;
create function public.list_memory_consents() returns jsonb language sql security definer set search_path='' stable as $$
 select coalesce(jsonb_agg(case when c->>'purpose'='cross_user_advice' then c||jsonb_build_object('effective_enabled',private.enhanced_advice_enrolled(auth.uid(),(c->>'relationship_id')::uuid)) else c end),'[]')
 from jsonb_array_elements(private.list_memory_consents_before_p4()) c;
$$;

-- Enrolled sources are handled only by the scheduled path; no fallback using its inputs.
alter function public.pending_advice_sources(integer) rename to pending_advice_sources_before_p4;
alter function public.pending_advice_sources_before_p4(integer) set schema private;
create function public.pending_advice_sources(p_limit integer default 2) returns table(relationship_id uuid,source_user_id uuid,last_analyzed_at timestamptz) language sql security definer set search_path='' stable as $$
 select m.relationship_id,m.user_id,s.last_analyzed_at
 from public.relationship_members m join public.relationships r on r.id=m.relationship_id and r.status='active'
 left join public.relationship_advice_settings s on s.relationship_id=m.relationship_id and s.owner_id=m.user_id
 where coalesce(s.enabled,true) and (s.last_analyzed_at is null or s.last_analyzed_at<now()-interval '24 hours')
 and not private.enhanced_advice_enrolled(m.user_id,m.relationship_id)
 and exists(select 1 from public.relationship_members b where b.relationship_id=m.relationship_id and b.user_id<>m.user_id and not exists(select 1 from public.deletion_requests d where d.user_id=b.user_id))
 and not exists(select 1 from public.deletion_requests d where d.user_id=m.user_id)
 and exists(select 1 from private.advice_source_events e join private.source_revisions v on v.source_table='private_notes' and v.source_id=e.source_id and v.revision=e.revision and not v.deleted
  where e.relationship_id=m.relationship_id and e.owner_id=m.user_id and e.event_type='upsert' and e.processed_at is null and e.attempts<3 and e.retry_at<=now())
 and not exists(select 1 from private.advice_jobs j where j.relationship_id=m.relationship_id and j.owner_id=m.user_id and j.status='running' and j.lease_until>now())
 order by coalesce(s.last_analyzed_at,timestamptz '-infinity'),m.relationship_id,m.user_id
 limit least(greatest(coalesce(p_limit,2),0),20);
$$;

create function public.submit_advice_feedback(p_advice uuid,p_feedback text,p_reason text default null) returns void language plpgsql security definer set search_path='' as $$
declare a public.relationship_advice;uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();select * into a from public.relationship_advice where id=p_advice;
 if uid is null or not found or a.target_user_id<>uid or not private.is_member(a.relationship_id)
  or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 if p_feedback is null or p_feedback not in ('helpful','not_helpful','not_now') or
  (p_reason is not null and p_reason not in ('too_generic','not_relevant','offensive')) then raise exception 'INVALID_FEEDBACK';end if;
 insert into public.advice_feedback(advice_id,user_id,feedback,reason,policy_version) values(p_advice,uid,p_feedback,p_reason,a.policy_version)
 on conflict(advice_id,user_id) do update set feedback=excluded.feedback,reason=excluded.reason,updated_at=clock_timestamp();
 -- Explicit receiver requests affect delivery to that receiver only, never A's memory.
 insert into private.advice_recipient_state(user_id,relationship_id,pause_until)
 values(uid,a.relationship_id,case when p_reason='offensive' then clock_timestamp()+interval '14 days' when p_feedback='not_now' then clock_timestamp()+interval '7 days' end)
 on conflict(user_id,relationship_id) do update set epoch=advice_recipient_state.epoch+1,
  pause_until=greatest(advice_recipient_state.pause_until,excluded.pause_until);
end $$;

create function public.claim_enhanced_advice_job() returns jsonb language plpgsql security definer set search_path='' as $$
declare cfg private.advice_runtime;c private.memory_consents;uid uuid;target uuid;j private.advice_jobs;
 refs jsonb;ids bigint[];w timestamptz;t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();select * into cfg from private.advice_runtime;
 w:=((t at time zone 'Asia/Shanghai')::date+make_interval(hours=>cfg.window_hour)) at time zone 'Asia/Shanghai';
 if t<w or t>=w+make_interval(mins=>cfg.window_minutes) then return null;end if;
 update private.advice_jobs set status='invalid' where status='running' and lease_until<=t and id in(select id from private.enhanced_advice_jobs);
 for c in select mc.* from private.memory_consents mc where purpose='cross_user_advice' and enabled order by mc.owner_id,mc.relationship_id loop
  uid:=c.owner_id;
  if not private.enhanced_advice_enrolled(uid,c.relationship_id)
   or not exists(select 1 from public.relationships where id=c.relationship_id and status='active')
   or (select count(*) from public.relationship_members where relationship_id=c.relationship_id)<>2
   or not exists(select 1 from public.relationship_members where relationship_id=c.relationship_id and user_id=uid)
   or not coalesce((select enabled from public.relationship_advice_settings where owner_id=uid and relationship_id=c.relationship_id),true)
   or exists(select 1 from public.relationship_members m join public.deletion_requests d on d.user_id=m.user_id where m.relationship_id=c.relationship_id)
   or not exists(select 1 from private.memory_consents where owner_id=uid and relationship_id is null and purpose='profile_memory' and enabled)
   or not exists(select 1 from private.memory_units m join private.memory_sources s on s.memory_id=m.id and s.source_table='profile_entries'
    where m.owner_id=uid and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id))
   or exists(select 1 from private.enhanced_advice_jobs where owner_id=uid and relationship_id=c.relationship_id and window_start=w)
   or exists(select 1 from private.advice_jobs where owner_id=uid and relationship_id=c.relationship_id and status='running' and lease_until>t)
   or exists(select 1 from public.relationship_advice where source_user_id=uid and relationship_id=c.relationship_id and created_at>t-make_interval(hours=>cfg.min_interval_hours))
   or exists(select 1 from private.advice_deliveries where owner_id=uid and relationship_id=c.relationship_id and delivered_at>t-make_interval(hours=>cfg.min_interval_hours))
   then continue;end if;
  select user_id into target from public.relationship_members where relationship_id=c.relationship_id and user_id<>uid;
  if exists(select 1 from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id and pause_until>t) then continue;end if;
  select jsonb_agg(jsonb_build_object('id',x.source_id,'revision',x.revision) order by x.id),array_agg(x.id order by x.id) into refs,ids from
   (select e.* from private.advice_source_events e join public.private_notes n on n.id=e.source_id and n.revision=e.revision
    where e.owner_id=uid and e.relationship_id=c.relationship_id and e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
     and n.created_at>=greatest(c.since_at,t-interval '14 days') order by e.id limit 50) x;
  if coalesce(array_length(ids,1),0)<3 or (select count(distinct (n.created_at at time zone 'Asia/Shanghai')::date) from public.private_notes n where refs @> jsonb_build_array(jsonb_build_object('id',n.id)))<2 then continue;end if;
  insert into private.advice_jobs(relationship_id,owner_id,target_id,setting_epoch,membership_epoch,source_epoch,target_epoch,sources,event_ids)
  values(c.relationship_id,uid,target,coalesce((select epoch from private.advice_setting_epochs where relationship_id=c.relationship_id and owner_id=uid),0),
   c.membership_epoch,coalesce((select epoch from private.processing_epochs where user_id=uid),0),coalesce((select epoch from private.processing_epochs where user_id=target),0),refs,ids) returning * into j;
  insert into private.enhanced_advice_jobs(id,owner_id,relationship_id,window_start,window_end,consent_id,consent_version,recipient_epoch,policy_version,runtime_snapshot,policy_hash)
  values(j.id,uid,c.relationship_id,w,w+make_interval(mins=>cfg.window_minutes),c.id,c.version,
   coalesce((select epoch from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id),0),cfg.policy_version,to_jsonb(cfg),(select md5(templates::text) from private.advice_policies where version=cfg.policy_version));
  return jsonb_build_object('id',j.id,'token',j.token);
 end loop;
 return null;
end $$;

create function private.enhanced_advice_valid(p_job uuid,p_token uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.advice_jobs j join private.enhanced_advice_jobs s on s.id=j.id
  join private.memory_consents c on c.id=s.consent_id join private.advice_runtime cfg on cfg.singleton
  where j.id=p_job and j.token=p_token and private.advice_job_valid(j) and clock_timestamp()>=s.window_start and clock_timestamp()<s.window_end
   and c.enabled and c.version=s.consent_version and private.enhanced_advice_enrolled(j.owner_id,j.relationship_id)
   and cfg.policy_version=s.policy_version
   and to_jsonb(cfg)=s.runtime_snapshot and s.policy_hash=(select md5(templates::text) from private.advice_policies where version=cfg.policy_version)
   and exists(select 1 from private.memory_consents where owner_id=j.owner_id and relationship_id is null and purpose='profile_memory' and enabled)
   and s.recipient_epoch=coalesce((select epoch from private.advice_recipient_state where user_id=j.target_id and relationship_id=j.relationship_id),0)
   and not exists(select 1 from private.advice_recipient_state where user_id=j.target_id and relationship_id=j.relationship_id and pause_until>clock_timestamp())
   and not exists(select 1 from public.relationship_advice where source_user_id=j.owner_id and relationship_id=j.relationship_id and created_at>clock_timestamp()-make_interval(hours=>cfg.min_interval_hours))
   and not exists(select 1 from private.advice_deliveries where owner_id=j.owner_id and relationship_id=j.relationship_id and delivered_at>clock_timestamp()-make_interval(hours=>cfg.min_interval_hours))
   and (s.memory_snapshot is null or private.memory_context_valid(s.memory_snapshot,j.owner_id)));
$$;
create function public.enhanced_advice_context(p_job uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs;s private.enhanced_advice_jobs;m jsonb;refs jsonb;sid uuid;emotions jsonb;preferences jsonb;brief boolean;
begin
 perform private.lock_ai_state();
 if private.enhanced_advice_valid(p_job,p_token) is not true then raise exception 'STALE_CONTEXT';end if;
 select * into j from private.advice_jobs where id=p_job;select * into s from private.enhanced_advice_jobs where id=p_job;
 if s.memory_snapshot is null then
  -- Only questionnaires. P3 inferences, shared memory and other spaces are never queried.
  select jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)) into refs
   from private.memory_units m join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries'
   join private.profile_entries e on e.id=ms.source_id
   where m.owner_id=j.owner_id and m.scope_type='personal' and m.relationship_id is null and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id);
  if refs is null then raise exception 'STALE_CONTEXT';end if;
  insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at) values(j.owner_id,j.relationship_id,'cross_user_advice',refs,least(j.lease_until,s.window_end)) returning id into sid;
  update private.enhanced_advice_jobs set memory_snapshot=sid where id=p_job;
 else sid:=s.memory_snapshot;end if;
 select jsonb_agg(jsonb_build_object('field',e.field,'content',m.content)) into preferences
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' join private.profile_entries e on e.id=ms.source_id where snap.id=sid;
 select jsonb_agg(jsonb_build_object('content',n.content,'mood',n.mood) order by e.id) into emotions from private.advice_source_events e
  join public.private_notes n on n.id=e.source_id and n.revision=e.revision where e.id=any(j.event_ids);
 if length(emotions::text)>30000 or length(preferences::text)>1800 then raise exception 'CONTEXT_TOO_LARGE';end if;
 select count(*)>=3 into brief from public.advice_feedback f join public.relationship_advice a on a.id=f.advice_id
  where f.user_id=j.target_id and a.relationship_id=j.relationship_id and f.feedback='not_helpful' and f.updated_at>now()-interval '14 days';
 return jsonb_build_object('emotions',emotions,'confirmed_preferences',preferences,'recipient_tone',case when brief then 'brief' else 'gentle' end);
end $$;

-- Stage two has no free text input. Render only audited finite templates.
create function private.advice_template(p_action text,p_tone text) returns jsonb language sql immutable set search_path='' as $$
 select case p_action
 when 'offer_company' then jsonb_build_object('title','留一点轻松相伴的时间','body',case when p_tone='brief' then '如果彼此方便，可以一起坐坐，陪伴不必急着给建议。' else '如果彼此方便，可以留一点轻松相伴的时间。先听听对方愿意分享的内容，也尊重不想聊的选择。' end)
 when 'give_space' then jsonb_build_object('title','给彼此一点自在的空间','body',case when p_tone='brief' then '可以少一点催促，给彼此留出自在的空间。' else '可以少一点催促，给彼此留出自在的空间。是否交流、何时交流，都可以一起商量。' end)
 when 'light_activity' then jsonb_build_object('title','邀请一次轻松的小活动','body',case when p_tone='brief' then '如果双方愿意，可以邀请对方散散步，也接受暂时不方便。' else '如果双方愿意，可以邀请对方散散步，或做一件轻松的小事。对方暂时不方便也没有关系。' end)
 end;
$$;
update private.advice_policies set templates=(select jsonb_object_agg(action,jsonb_build_object('gentle',private.advice_template(action,'gentle'),'brief',private.advice_template(action,'brief'))) from unnest(array['offer_company','give_space','light_activity']) action) where version='p4a-template-v1';
alter function private.advice_template(text,text) rename to advice_template_baseline;
create function private.advice_template(p_action text,p_tone text) returns jsonb language sql security definer set search_path='' stable as $$
 select p.templates->p_action->p_tone from private.advice_policies p join private.advice_runtime r on r.policy_version=p.version;
$$;
create function public.finish_enhanced_advice(p_job uuid,p_token uuid,p_signal jsonb) returns boolean language plpgsql security definer set search_path='' as $$
declare j private.advice_jobs;s private.enhanced_advice_jobs;cfg private.advice_runtime;a text;tone text;texts jsonb;mid uuid;x jsonb;
begin
 perform private.lock_ai_state();select * into j from private.advice_jobs where id=p_job;select * into s from private.enhanced_advice_jobs where id=p_job;
 if j.token=p_token and j.status='done' then return false;end if;
 if private.enhanced_advice_valid(p_job,p_token) is not true or s.memory_snapshot is null then raise exception 'STALE_CONTEXT';end if;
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
  insert into private.advice_artifact_authorizations values(mid,s.consent_id,s.consent_version);
 end if;
 update private.advice_source_events set processed_at=clock_timestamp() where id=any(j.event_ids);
 insert into public.relationship_advice_settings(relationship_id,owner_id,enabled,last_analyzed_at) values(j.relationship_id,j.owner_id,true,clock_timestamp())
 on conflict(relationship_id,owner_id) do update set last_analyzed_at=excluded.last_analyzed_at;
 update private.advice_jobs set status='done',result_id=mid where id=p_job;
 return mid is not null;
end $$;
create function private.advice_consent_invalidated() returns trigger language plpgsql security definer set search_path='' as $$
declare mid uuid;cid uuid:=case when TG_OP='DELETE' then old.id else new.id end;
begin
 for mid in select advice_id from private.advice_artifact_authorizations where consent_id=cid loop
  update private.context_artifacts set context_allowed=false where artifact_kind='relationship_advice' and artifact_id=mid;
  perform private.invalidate_context('artifact','relationship_advice',mid);
 end loop;
 if TG_OP='DELETE' then return old;end if;
 return new;
end $$;
create trigger advice_consent_invalidated before update or delete on private.memory_consents for each row execute function private.advice_consent_invalidated();
create function private.advice_epoch_invalidated() returns trigger language plpgsql security definer set search_path='' as $$
declare mid uuid;meta jsonb:=to_jsonb(new);
begin
 for mid in select aa.advice_id from private.advice_artifact_authorizations aa join public.relationship_advice ad on ad.id=aa.advice_id
  where (TG_TABLE_NAME='membership_epochs' and ad.relationship_id=(meta->>'relationship_id')::uuid)
   or (TG_TABLE_NAME='processing_epochs' and (ad.source_user_id=(meta->>'user_id')::uuid or ad.target_user_id=(meta->>'user_id')::uuid)) loop
  update private.context_artifacts set context_allowed=false where artifact_kind='relationship_advice' and artifact_id=mid;
  perform private.invalidate_context('artifact','relationship_advice',mid);
 end loop;
 return null;
end $$;
create trigger advice_membership_invalidated after insert or update on private.membership_epochs for each row execute function private.advice_epoch_invalidated();
create trigger advice_processing_invalidated after insert or update on private.processing_epochs for each row execute function private.advice_epoch_invalidated();

-- A legacy worker cannot read or publish a P4 job through the old signatures.
alter function public.advice_job_context(uuid,uuid) rename to advice_job_context_before_p4;
alter function public.advice_job_context_before_p4(uuid,uuid) set schema private;
create function public.advice_job_context(p_job uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if exists(select 1 from private.enhanced_advice_jobs where id=p_job) or exists(select 1 from private.advice_jobs j where j.id=p_job and private.enhanced_advice_enrolled(j.owner_id,j.relationship_id)) then raise exception 'FORBIDDEN';end if;
 return private.advice_job_context_before_p4(p_job,p_token);
end $$;
alter function public.publish_relationship_advice(uuid,uuid,text,text) rename to publish_relationship_advice_before_p4;
alter function public.publish_relationship_advice_before_p4(uuid,uuid,text,text) set schema private;
create function public.publish_relationship_advice(p_job uuid,p_token uuid,p_title text,p_body text) returns boolean language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 if exists(select 1 from private.enhanced_advice_jobs where id=p_job) or exists(select 1 from private.advice_jobs j where j.id=p_job and private.enhanced_advice_enrolled(j.owner_id,j.relationship_id)) then raise exception 'STALE_CONTEXT';end if;
 return private.publish_relationship_advice_before_p4(p_job,p_token,p_title,p_body);
end $$;

-- Operators supply evidence and explicitly approve; receiver feedback never promotes a policy.
create function private.activate_advice_policy(p_version text,p_reviewer text) returns void language plpgsql security definer set search_path='' as $$
declare p private.advice_policies;a text;t text;entry jsonb;
begin
 perform private.lock_ai_state();select * into p from private.advice_policies where version=p_version;
 if p.version is null or nullif(btrim(p_reviewer),'') is null then raise exception 'POLICY_NOT_REVIEWED';end if;
 if p.version<>'p4a-template-v1' and (not p.offline_pass or not p.model_evaluated or nullif(p.evaluation_ref,'') is null
  or (p.approved_at is null and ((select count(*) from public.advice_feedback where created_at>now()-interval '14 days')<30
   or not exists(select 1 from public.advice_feedback where created_at<=now()-interval '14 days')))) then raise exception 'POLICY_EVIDENCE_REQUIRED';end if;
 foreach a in array array['offer_company','give_space','light_activity'] loop
  foreach t in array array['gentle','brief'] loop
   entry:=p.templates->a->t;
   if entry is null or length(coalesce(entry->>'title','')) not between 1 and 40 or length(coalesce(entry->>'body','')) not between 1 and 500 then raise exception 'INVALID_POLICY_TEMPLATES';end if;
  end loop;
 end loop;
 update private.advice_policies set reviewed_by=p_reviewer,approved_at=clock_timestamp() where version=p_version;
 update private.advice_runtime set policy_version=p_version;
 insert into private.memory_audit(operation,purpose,status) values('advice_policy','cross_user_advice','reviewed');
end $$;
-- Generic recall cannot open P4b or bypass the dedicated scheduled P4a protocol.
alter function public.recall_memory(uuid,uuid,text,integer) rename to recall_memory_before_p4;
alter function public.recall_memory_before_p4(uuid,uuid,text,integer) set schema private;
create function public.recall_memory(p_owner uuid,p_relationship uuid,p_scene text,p_limit integer default 5) returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if p_scene='cross_user_advice' then return '[]';end if;
 return private.recall_memory_before_p4(p_owner,p_relationship,p_scene,p_limit);
end $$;
alter function public.purge_memory_batch(integer) rename to purge_memory_batch_before_p4;
alter function public.purge_memory_batch_before_p4(integer) set schema private;
create function public.purge_memory_batch(p_limit integer default 100) returns integer language plpgsql security definer set search_path='' as $$
declare n int;
begin
 n:=private.purge_memory_batch_before_p4(p_limit);
 delete from private.advice_deliveries where delivered_at<now()-interval '30 days';
 return n;
end $$;
alter function public.execute_account_deletion(uuid) rename to execute_account_deletion_before_p4;
alter function public.execute_account_deletion_before_p4(uuid) set schema private;
create function public.execute_account_deletion(p_user uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();delete from public.advice_feedback where user_id=p_user;
 delete from private.advice_recipient_state where user_id=p_user;
 delete from private.advice_deliveries where owner_id=p_user or target_id=p_user;
 perform private.execute_account_deletion_before_p4(p_user);
end $$;

revoke all on function private.enhanced_advice_enrolled(uuid,uuid),private.set_memory_consent_before_p4(text,boolean,uuid,text[],timestamptz),private.pending_advice_sources_before_p4(integer),private.enhanced_advice_valid(uuid,uuid),private.advice_template(text,text),private.advice_template_baseline(text,text),private.advice_job_context_before_p4(uuid,uuid),private.publish_relationship_advice_before_p4(uuid,uuid,text,text),private.activate_advice_policy(text,text),private.purge_memory_batch_before_p4(integer),private.execute_account_deletion_before_p4(uuid),private.recall_memory_before_p4(uuid,uuid,text,integer),private.advice_consent_invalidated(),private.list_memory_consents_before_p4(),private.advice_epoch_invalidated() from public,anon,authenticated,service_role;
revoke all on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz),public.set_cross_user_advice(uuid,boolean,text),public.submit_advice_feedback(uuid,text,text),public.list_memory_consents() from public,anon,service_role;
grant execute on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz),public.set_cross_user_advice(uuid,boolean,text),public.submit_advice_feedback(uuid,text,text),public.list_memory_consents() to authenticated;
revoke all on function public.pending_advice_sources(integer),public.claim_enhanced_advice_job(),public.enhanced_advice_context(uuid,uuid),public.finish_enhanced_advice(uuid,uuid,jsonb),public.advice_job_context(uuid,uuid),public.publish_relationship_advice(uuid,uuid,text,text),public.purge_memory_batch(integer),public.execute_account_deletion(uuid),public.recall_memory(uuid,uuid,text,integer) from public,anon,authenticated;
grant execute on function public.pending_advice_sources(integer),public.claim_enhanced_advice_job(),public.enhanced_advice_context(uuid,uuid),public.finish_enhanced_advice(uuid,uuid,jsonb),public.advice_job_context(uuid,uuid),public.publish_relationship_advice(uuid,uuid,text,text),public.purge_memory_batch(integer),public.execute_account_deletion(uuid),public.recall_memory(uuid,uuid,text,integer) to service_role;
commit;
