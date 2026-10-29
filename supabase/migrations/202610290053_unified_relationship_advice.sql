-- Product correction: one relationship-advice switch; no separate enhancement opt-in.
-- Apply after 052. Existing false settings and other memory consents are preserved.
begin;
alter table private.membership_epochs add column changed_at timestamptz not null default clock_timestamp();
alter table private.advice_setting_epochs add column changed_at timestamptz not null default clock_timestamp();
alter table private.advice_runtime add column introduced_at timestamptz not null default clock_timestamp();
alter table private.enhanced_advice_jobs add column scope_since timestamptz;
update private.advice_jobs set status='invalid' where status='running' and id in(select id from private.enhanced_advice_jobs);
update private.context_artifacts set context_allowed=false where artifact_kind='relationship_advice' and artifact_id in(select advice_id from private.advice_artifact_authorizations);
select private.invalidate_context('artifact','relationship_advice',advice_id) from private.advice_artifact_authorizations;
drop trigger advice_consent_invalidated on private.memory_consents;
drop function private.advice_consent_invalidated();
drop table private.advice_artifact_authorizations;

create function private.advice_epoch_time() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if new.epoch is distinct from old.epoch then new.changed_at:=clock_timestamp();end if;
 return new;
end $$;
create trigger advice_membership_time before update on private.membership_epochs for each row execute function private.advice_epoch_time();
create trigger advice_setting_time before update on private.advice_setting_epochs for each row execute function private.advice_epoch_time();
create function private.advice_processing_since(p_owner uuid,p_relationship uuid) returns timestamptz language sql security definer set search_path='' stable as $$
 select greatest(r.introduced_at,m.changed_at,s.changed_at) from private.advice_runtime r
 join private.membership_epochs m on m.relationship_id=p_relationship
 left join private.advice_setting_epochs s on s.owner_id=p_owner and s.relationship_id=p_relationship;
$$;
create or replace function private.enhanced_advice_enrolled(p_owner uuid,p_relationship uuid) returns boolean language sql security definer set search_path='' stable as $$
 select coalesce((select enabled from public.relationship_advice_settings where owner_id=p_owner and relationship_id=p_relationship),true)
  and exists(select 1 from public.relationships where id=p_relationship and status='active')
  and (select count(*) from public.relationship_members where relationship_id=p_relationship)=2
  and exists(select 1 from public.relationship_members where user_id=p_owner and relationship_id=p_relationship)
  and not exists(select 1 from public.relationship_members m join public.deletion_requests d on d.user_id=m.user_id where m.relationship_id=p_relationship)
  and exists(select 1 from private.memory_consents where owner_id=p_owner and relationship_id is null and purpose='profile_memory' and enabled)
  and exists(select 1 from private.memory_units m join private.memory_sources s on s.memory_id=m.id and s.source_table='profile_entries'
   where m.owner_id=p_owner and m.scope_type='personal' and m.relationship_id is null and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id));
$$;
-- Compatibility only: older clients change the same existing switch, never a second grant.
create or replace function public.set_cross_user_advice(p_relationship uuid,p_enabled boolean,p_notice_version text default null) returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if auth.uid() is null or p_enabled is null or not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 perform public.set_advice_setting(p_relationship,p_enabled);
 return jsonb_build_object('enabled',p_enabled);
end $$;
create or replace function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,p_sources text[] default '{}',p_since timestamptz default null) returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if p_purpose='cross_user_advice' then return public.set_cross_user_advice(p_relationship,p_enabled);end if;
 return private.set_memory_consent_before_p4(p_purpose,p_enabled,p_relationship,p_sources,p_since);
end $$;
create or replace function public.list_memory_consents() returns jsonb language sql security definer set search_path='' stable as $$
 select coalesce(jsonb_agg(c),'[]') from jsonb_array_elements(private.list_memory_consents_before_p4()) c where c->>'purpose'<>'cross_user_advice';
$$;

create or replace function public.claim_enhanced_advice_job() returns jsonb language plpgsql security definer set search_path='' as $$
declare cfg private.advice_runtime;c record;uid uuid;target uuid;j private.advice_jobs;
 refs jsonb;ids bigint[];start_at timestamptz;w timestamptz;t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();select * into cfg from private.advice_runtime;
 w:=((t at time zone 'Asia/Shanghai')::date+make_interval(hours=>cfg.window_hour)) at time zone 'Asia/Shanghai';
 if t<w or t>=w+make_interval(mins=>cfg.window_minutes) then return null;end if;
 update private.advice_jobs set status='invalid' where status='running' and lease_until<=t and id in(select id from private.enhanced_advice_jobs);
 for c in select m.user_id owner_id,m.relationship_id from public.relationship_members m order by m.user_id,m.relationship_id loop
  uid:=c.owner_id;start_at:=private.advice_processing_since(uid,c.relationship_id);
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
     and n.created_at>=greatest(start_at,t-interval '14 days') order by e.id limit 50) x;
  if coalesce(array_length(ids,1),0)<3 or (select count(distinct (n.created_at at time zone 'Asia/Shanghai')::date) from public.private_notes n where refs @> jsonb_build_array(jsonb_build_object('id',n.id)))<2 then continue;end if;
  insert into private.advice_jobs(relationship_id,owner_id,target_id,setting_epoch,membership_epoch,source_epoch,target_epoch,sources,event_ids)
  values(c.relationship_id,uid,target,coalesce((select epoch from private.advice_setting_epochs where relationship_id=c.relationship_id and owner_id=uid),0),
   (select epoch from private.membership_epochs where relationship_id=c.relationship_id),coalesce((select epoch from private.processing_epochs where user_id=uid),0),coalesce((select epoch from private.processing_epochs where user_id=target),0),refs,ids) returning * into j;
  insert into private.enhanced_advice_jobs(id,owner_id,relationship_id,window_start,window_end,scope_since,recipient_epoch,policy_version,runtime_snapshot,policy_hash)
  values(j.id,uid,c.relationship_id,w,w+make_interval(mins=>cfg.window_minutes),start_at,
   coalesce((select epoch from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id),0),cfg.policy_version,to_jsonb(cfg),(select md5(templates::text) from private.advice_policies where version=cfg.policy_version));
  return jsonb_build_object('id',j.id,'token',j.token);
 end loop;
 return null;
end $$;
create or replace function private.enhanced_advice_valid(p_job uuid,p_token uuid) returns boolean language sql security definer set search_path='' stable as $$
 select exists(select 1 from private.advice_jobs j join private.enhanced_advice_jobs s on s.id=j.id
  join private.advice_runtime cfg on cfg.singleton
  where j.id=p_job and j.token=p_token and private.advice_job_valid(j) and clock_timestamp()>=s.window_start and clock_timestamp()<s.window_end
   and s.scope_since=private.advice_processing_since(j.owner_id,j.relationship_id) and private.enhanced_advice_enrolled(j.owner_id,j.relationship_id)
   and cfg.policy_version=s.policy_version
   and to_jsonb(cfg)=s.runtime_snapshot and s.policy_hash=(select md5(templates::text) from private.advice_policies where version=cfg.policy_version)
   and exists(select 1 from private.memory_consents where owner_id=j.owner_id and relationship_id is null and purpose='profile_memory' and enabled)
   and s.recipient_epoch=coalesce((select epoch from private.advice_recipient_state where user_id=j.target_id and relationship_id=j.relationship_id),0)
   and not exists(select 1 from private.advice_recipient_state where user_id=j.target_id and relationship_id=j.relationship_id and pause_until>clock_timestamp())
   and not exists(select 1 from public.relationship_advice where source_user_id=j.owner_id and relationship_id=j.relationship_id and created_at>clock_timestamp()-make_interval(hours=>cfg.min_interval_hours))
   and not exists(select 1 from private.advice_deliveries where owner_id=j.owner_id and relationship_id=j.relationship_id and delivered_at>clock_timestamp()-make_interval(hours=>cfg.min_interval_hours))
   and (s.memory_snapshot is null or private.memory_context_valid(s.memory_snapshot,j.owner_id)));
$$;
create or replace function public.enhanced_advice_context(p_job uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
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
create or replace function public.finish_enhanced_advice(p_job uuid,p_token uuid,p_signal jsonb) returns boolean language plpgsql security definer set search_path='' as $$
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
 end if;
 update private.advice_source_events set processed_at=clock_timestamp() where id=any(j.event_ids);
 insert into public.relationship_advice_settings(relationship_id,owner_id,enabled,last_analyzed_at) values(j.relationship_id,j.owner_id,true,clock_timestamp())
 on conflict(relationship_id,owner_id) do update set last_analyzed_at=excluded.last_analyzed_at;
 update private.advice_jobs set status='done',result_id=mid where id=p_job;
 return mid is not null;
end $$;
create or replace function private.advice_epoch_invalidated() returns trigger language plpgsql security definer set search_path='' as $$
declare mid uuid;meta jsonb:=to_jsonb(new);
begin
 for mid in select ad.id from public.relationship_advice ad
  where (TG_TABLE_NAME='membership_epochs' and ad.relationship_id=(meta->>'relationship_id')::uuid)
   or (TG_TABLE_NAME='processing_epochs' and (ad.source_user_id=(meta->>'user_id')::uuid or ad.target_user_id=(meta->>'user_id')::uuid)) loop
  update private.context_artifacts set context_allowed=false where artifact_kind='relationship_advice' and artifact_id=mid;
  perform private.invalidate_context('artifact','relationship_advice',mid);
 end loop;
 return null;
end $$;

-- The existing advice-setting epoch gates in-flight work; invalidate published derivatives too.
create function private.advice_switch_invalidated() returns trigger language plpgsql security definer set search_path='' as $$
declare mid uuid;uid uuid;rid uuid;
begin
 if TG_OP='UPDATE' and new.enabled is not distinct from old.enabled then return null;end if;
 if TG_OP='INSERT' and new.enabled then return null;end if;
 if TG_OP='DELETE' and old.enabled then return null;end if;
 uid:=case when TG_OP='DELETE' then old.owner_id else new.owner_id end;
 rid:=case when TG_OP='DELETE' then old.relationship_id else new.relationship_id end;
 for mid in select id from public.relationship_advice where source_user_id=uid and relationship_id=rid loop
  update private.context_artifacts set context_allowed=false where artifact_kind='relationship_advice' and artifact_id=mid;
  perform private.invalidate_context('artifact','relationship_advice',mid);
 end loop;
 return null;
end $$;
create trigger advice_switch_invalidated after insert or update or delete on public.relationship_advice_settings for each row execute function private.advice_switch_invalidated();
alter table private.enhanced_advice_jobs drop column consent_id,drop column consent_version;
revoke all on function private.advice_epoch_time(),private.advice_processing_since(uuid,uuid),private.advice_switch_invalidated() from public,anon,authenticated,service_role;
commit;
