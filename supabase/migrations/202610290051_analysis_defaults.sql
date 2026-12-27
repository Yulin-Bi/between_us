-- Product decision 2026-10-29: new/unset analysis settings default on.
-- Existing explicit choices survive; no historical raw-record enrolment.
begin;
alter table private.memory_consents add column is_default boolean not null default false;
alter table private.memory_consents add column source_since jsonb not null default '{}';
alter table public.ai_permissions add column processing_since timestamptz;

create function private.seed_analysis_defaults(p_owner uuid) returns void language plpgsql security definer set search_path='' as $$
declare t timestamptz:=clock_timestamp();n int;inserted int:=0;
begin
 perform private.lock_ai_state();
 if exists(select 1 from public.deletion_requests where user_id=p_owner) then return;end if;
 insert into private.memory_consents(owner_id,purpose,enabled,source_tables,since_at,is_default)
 values(p_owner,'profile_memory',true,array['profile_entries'],t,true) on conflict do nothing;
 get diagnostics n=ROW_COUNT;inserted:=inserted+n;
 insert into private.memory_consents(owner_id,purpose,enabled,source_tables,since_at,source_since,is_default)
 values(p_owner,'source_memory',true,array['personal_items','private_notes'],t,jsonb_build_object('personal_items',t,'private_notes',t),true) on conflict do nothing;
 get diagnostics n=ROW_COUNT;inserted:=inserted+n;
 insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled,cadence_days,next_run_at,processing_since)
 select p_owner,scope,true,true,days,((t at time zone 'Asia/Shanghai')::date+days+time '08:00') at time zone 'Asia/Shanghai',t
 from (values('memo',7),('emotion',5)) v(scope,days) on conflict do nothing;
 get diagnostics n=ROW_COUNT;inserted:=inserted+n;
 if inserted>0 then insert into private.memory_audit(actor_id,operation,status) values(p_owner,'analysis_defaults','initialized');end if;
end $$;
create function private.analysis_defaults_on_signup() returns trigger language plpgsql security definer set search_path='' as $$
begin perform private.seed_analysis_defaults(new.id);return new;end $$;
create trigger initialize_analysis_defaults after insert on auth.users for each row execute function private.analysis_defaults_on_signup();

create function private.seed_space_analysis_defaults(p_relationship uuid) returns void language plpgsql security definer set search_path='' as $$
declare u uuid;t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();
 if not exists(select 1 from public.relationships where id=p_relationship and status='active') then return;end if;
 for u in select user_id from public.relationship_members where relationship_id=p_relationship loop
  if exists(select 1 from public.deletion_requests where user_id=u) then continue;end if;
  -- A new membership starts a new default scope, never reuses the old history.
  -- A member's explicit on/off row must be renewed by that member instead.
  update private.memory_consents c set since_at=t where c.owner_id=u and c.relationship_id=p_relationship and c.purpose='space_memory' and c.is_default and c.enabled
   and c.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id=p_relationship);
  insert into private.memory_consents(owner_id,relationship_id,purpose,enabled,source_tables,since_at,is_default)
   values(u,p_relationship,'space_memory',true,array['relationship_wish_cards','lightweight_agreements','proposals'],t,true) on conflict do nothing;
 end loop;
end $$;
create function private.space_analysis_defaults_changed() returns trigger language plpgsql security definer set search_path='' as $$
begin perform private.seed_space_analysis_defaults(new.relationship_id);return new;end $$;
create trigger zz_analysis_defaults after insert or update on private.membership_epochs for each row execute function private.space_analysis_defaults_changed();

-- Only an explicit mutation marks a space consent as an explicit choice.
-- Per-source start times keep an unchanged source's previous enrolment intact.
create or replace function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,p_sources text[] default '{}',p_since timestamptz default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();c private.memory_consents;t timestamptz:=clock_timestamp();starts jsonb:='{}';cutoff timestamptz;
begin
 perform private.lock_ai_state();
 if uid is null or p_enabled is null or p_purpose is null or p_purpose not in ('profile_memory','source_memory','space_memory','cross_user_advice','negotiation_profile')
  or p_sources is null or not p_sources<@array['private_notes','personal_items','relationship_wish_cards','profile_entries','lightweight_agreements','proposals']::text[]
  or (p_purpose not in ('profile_memory','source_memory') and p_relationship is null)
  or (p_purpose='source_memory' and (p_relationship is not null or not p_sources<@array['personal_items','private_notes']::text[]))
  or (p_purpose='space_memory' and not p_sources<@array['relationship_wish_cards','lightweight_agreements','proposals']::text[]) then raise exception 'FORBIDDEN';end if;
 if p_relationship is not null and not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 if p_enabled and exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 if p_enabled and (cardinality(p_sources)=0 or p_since>t) then raise exception 'INVALID_CONSENT_RANGE';end if;
 select * into c from private.memory_consents where owner_id=uid and purpose=p_purpose and relationship_id is not distinct from p_relationship;
 if p_enabled and p_purpose='source_memory' then
  select coalesce(jsonb_object_agg(s,coalesce(p_since,case when c.enabled and s=any(c.source_tables) then coalesce((c.source_since->>s)::timestamptz,c.since_at) end,t)),'{}') into starts from unnest(p_sources) s;
  select min(value::timestamptz) into cutoff from jsonb_each_text(starts);
 else cutoff:=coalesce(p_since,t);end if;
 if c.id is not null then
  update private.memory_consents set enabled=p_enabled,source_tables=p_sources,is_default=false,
   source_since=case when p_purpose='source_memory' and p_enabled then starts else source_since end,
   since_at=case when p_enabled then cutoff else since_at end where id=c.id returning * into c;
 else
  insert into private.memory_consents(owner_id,relationship_id,purpose,enabled,source_tables,since_at,source_since)
   values(uid,p_relationship,p_purpose,p_enabled,p_sources,cutoff,starts) returning * into c;
 end if;
 if p_enabled and p_purpose='space_memory' then perform private.enqueue_memory_source(v.source_table,v.source_id) from private.source_revisions v where relationship_id=p_relationship and source_table in ('lightweight_agreements','proposals') and not deleted;end if;
 insert into private.memory_audit(actor_id,operation,purpose,status) values(uid,'consent',p_purpose,'updated');
 return jsonb_build_object('id',c.id,'version',c.version,'enabled',c.enabled);
end $$;
alter function private.memory_source_authorization(text,uuid) rename to memory_source_authorization_before_defaults;
create function private.memory_source_authorization(p_table text,p_source uuid) returns jsonb language plpgsql security definer set search_path='' stable as $$
declare cutoff timestamptz;origin timestamptz;
begin
 if p_table in ('personal_items','private_notes') then
  select coalesce((c.source_since->>p_table)::timestamptz,c.since_at),s.origin_at into cutoff,origin from private.source_revisions s
   join private.memory_consents c on c.owner_id=s.owner_id and c.relationship_id is null and c.purpose='source_memory'
   where s.source_table=p_table and s.source_id=p_source;
  if cutoff is not null and origin<cutoff then return null;end if;
 end if;
 return private.memory_source_authorization_before_defaults(p_table,p_source);
end $$;

-- Defaults record the user's configured intent even before cron is installed.
-- Neither an explicit enable call nor a worker can bypass runtime readiness.
alter function public.configure_review(text,boolean) rename to configure_review_before_defaults;
alter function public.configure_review_before_defaults(text,boolean) set schema private;
create function public.configure_review(target_scope text,allow_processing boolean) returns void language plpgsql security definer set search_path='' as $$
declare previously_on boolean;
begin
 perform private.lock_ai_state();
 if allow_processing and not exists(select 1 from public.review_runtime where ready) then raise exception 'SCHEDULER_UNAVAILABLE';end if;
 select auto_enabled into previously_on from public.ai_permissions where owner_id=auth.uid() and scope=target_scope;
 perform private.configure_review_before_defaults(target_scope,allow_processing);
 if allow_processing and coalesce(previously_on,false) is false then
  update public.ai_permissions set processing_since=clock_timestamp() where owner_id=auth.uid() and scope=target_scope;
 end if;
end $$;
alter function public.claim_review_job() rename to claim_review_job_before_defaults;
alter function public.claim_review_job_before_defaults() set schema private;
create function public.claim_review_job() returns jsonb language plpgsql security definer set search_path='' as $$
declare data jsonb;j public.review_jobs;cutoff timestamptz;
begin
 perform private.lock_ai_state();
 if not exists(select 1 from public.review_runtime where ready) then return null;end if;
 for i in 1..20 loop
  data:=private.claim_review_job_before_defaults();
  if data is null then return null;end if;
  select * into j from public.review_jobs where id=(data->>'id')::uuid;
  select processing_since into cutoff from public.ai_permissions where owner_id=j.owner_id and scope=j.scope;
  if cutoff>=j.period_end then
   update public.review_jobs set status='skipped',lease_token=null,lease_until=null where id=j.id;
   continue;
  end if;
  if cutoff>j.period_start then update public.review_jobs set period_start=cutoff where id=j.id;end if;
  return data;
 end loop;
 return null;
end $$;

-- Backfill only missing settings; explicit disabled rows are never rewritten.
do $$declare u uuid;r uuid;begin
 for u in select id from auth.users loop perform private.seed_analysis_defaults(u);end loop;
 for r in select id from public.relationships where status='active' loop perform private.seed_space_analysis_defaults(r);end loop;
end $$;
revoke all on function private.seed_analysis_defaults(uuid),private.analysis_defaults_on_signup(),private.seed_space_analysis_defaults(uuid),private.space_analysis_defaults_changed(),private.memory_source_authorization_before_defaults(text,uuid),private.memory_source_authorization(text,uuid),private.configure_review_before_defaults(text,boolean),private.claim_review_job_before_defaults() from public,anon,authenticated,service_role;
revoke all on function public.configure_review(text,boolean),public.set_memory_consent(text,boolean,uuid,text[],timestamptz) from public,anon,service_role;
grant execute on function public.configure_review(text,boolean),public.set_memory_consent(text,boolean,uuid,text[],timestamptz) to authenticated;
revoke all on function public.claim_review_job() from public,anon,authenticated;
grant execute on function public.claim_review_job() to service_role;
commit;
