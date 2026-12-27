-- Consume one bounded batch with the same exact set at claim, model and
-- acknowledgement. A large burst on a single day cannot hide the next day.
begin;
set local lock_timeout='3s';
select private.lock_ai_state();
update private.advice_jobs
set status='failed'
where status='running' and cardinality(event_ids)>10;

create or replace function private.next_advice_candidate(p_limit integer,t timestamptz)
returns table(subject uuid,space_id uuid,recipient uuid,since_at timestamptz,window_at timestamptz,
  events bigint[],sources jsonb) language plpgsql stable security definer set search_path='' as $$
declare cfg private.advice_runtime;c record;uid uuid;target uuid;
  refs jsonb;ids bigint[];start_at timestamptz;w timestamptz;
begin
  select * into cfg from private.advice_runtime;
  w:=((t at time zone 'Asia/Shanghai')::date+make_interval(hours=>cfg.window_hour)) at time zone 'Asia/Shanghai';
  if t<w or t>=w+make_interval(mins=>cfg.window_minutes) then return;end if;
 for c in select e.owner_id,e.relationship_id from private.advice_source_events e
   join public.private_notes n on n.id=e.source_id and n.revision=e.revision and n.owner_id=e.owner_id
     and n.relationship_id=e.relationship_id and n.created_at>=t-interval '14 days'
   where e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
   group by e.owner_id,e.relationship_id having count(*)>=3 and min((n.created_at at time zone 'Asia/Shanghai')::date)<max((n.created_at at time zone 'Asia/Shanghai')::date)
   order by min(e.id),e.owner_id,e.relationship_id loop
  uid:=c.owner_id;start_at:=private.advice_processing_since(uid,c.relationship_id);
  if not private.advice_subject_allowed(uid,c.relationship_id)
   or exists(select 1 from private.advice_input_snapshots s join private.advice_jobs old on old.id=s.id
     where s.owner_id=uid and s.relationship_id=c.relationship_id and s.window_start=w and old.status<>'failed')
   or exists(select 1 from private.advice_jobs where owner_id=uid and relationship_id=c.relationship_id and status='running' and lease_until>t)
   or exists(select 1 from public.relationship_advice where source_user_id=uid and relationship_id=c.relationship_id and created_at>t-make_interval(hours=>cfg.min_interval_hours))
   or exists(select 1 from private.advice_deliveries where owner_id=uid and relationship_id=c.relationship_id and delivered_at>t-make_interval(hours=>cfg.min_interval_hours))
   then continue;end if;
  select user_id into target from public.relationship_members where relationship_id=c.relationship_id and user_id<>uid;
  if exists(select 1 from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id and pause_until>t) then continue;end if;
  with eligible as materialized (
    select e.id,e.source_id,e.revision,(n.created_at at time zone 'Asia/Shanghai')::date as day
    from private.advice_source_events e
    join public.private_notes n on n.id=e.source_id and n.revision=e.revision
    where e.owner_id=uid and e.relationship_id=c.relationship_id and n.owner_id=uid
      and n.relationship_id=c.relationship_id and e.processed_at is null
      and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
      and n.created_at>=greatest(start_at,t-interval '14 days')
  ), seeds as (
    select min(id) as id from eligible group by day order by min(id) limit 2
  ), chosen as (
    select * from eligible
    order by (id in(select id from seeds)) desc,id
    limit least(greatest(coalesce(p_limit,10),1),10)
  )
  select jsonb_agg(jsonb_build_object('id',x.source_id,'revision',x.revision) order by x.id),
         array_agg(x.id order by x.id) into refs,ids
  from chosen x having count(*)>=3 and count(distinct day)>=2;
  if ids is null then continue;end if;
  return query select uid,c.relationship_id,target,start_at,w,ids,refs;
  return;
 end loop;
end $$;
revoke all on function private.next_advice_candidate(integer,timestamptz) from public,anon,authenticated,service_role;

create or replace function private.claim_review_job_pre_p0()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  p public.ai_permissions;
  j public.review_jobs;
  cutoff timestamptz;
  next_at timestamptz;
  previous_end timestamptz;
begin
  for p in
    select *
    from public.ai_permissions
    where enabled
      and auto_enabled
      and next_run_at <= now()
      and not exists(select 1 from public.deletion_requests d where d.user_id = ai_permissions.owner_id)
    order by next_run_at
    for update skip locked
    limit 20
  loop
    -- The scheduled boundary, not today's date, determines both sides of
    -- each window. Process at most one missed interval per grant per pass.
    cutoff := ((p.next_run_at at time zone 'Asia/Shanghai')::date + time '08:00') at time zone 'Asia/Shanghai';
    if cutoff>p.next_run_at then cutoff:=cutoff-interval '1 day'; end if;
    select greatest(
      coalesce(max(jobs.period_end),p.processing_since,cutoff - make_interval(days => p.cadence_days)),
      p.processing_since
    ) into previous_end
    from public.review_jobs jobs
    where jobs.owner_id=p.owner_id and jobs.scope=p.scope
      and jobs.permission_version=p.version and jobs.status<>'cancelled';

    if previous_end<cutoff then
      insert into public.review_jobs(owner_id, scope, permission_version, period_start, period_end)
      values(p.owner_id, p.scope, p.version, previous_end, cutoff)
      on conflict (owner_id,scope,period_end) do nothing;
    end if;
    if extract(isodow from (cutoff at time zone 'Asia/Shanghai'))::int=
       (case when p.scope='memo' then 6 else 7 end) then
      next_at := cutoff + make_interval(days => p.cadence_days);
    else
      next_at := private.next_biweekly_review_at(p.scope,cutoff);
    end if;

    update public.ai_permissions
    set next_run_at = next_at
    where owner_id = p.owner_id and scope = p.scope;
  end loop;

  update public.review_jobs
  set status = case when attempts >= 3 then 'failed' else 'pending' end,
      retry_at = now(),
      lease_token = null,
      error_code = 'WORKER_TIMEOUT'
  where status = 'running' and lease_until < now();

  select * into j
  from public.review_jobs
  where status = 'pending'
    and retry_at <= now()
    and not exists(select 1 from public.deletion_requests d where d.user_id = review_jobs.owner_id)
  order by created_at,period_end,id
  for update skip locked
  limit 1;

  if not found then
    return null;
  end if;

  update public.review_jobs
  set status = 'running',
      attempts = attempts + 1,
      lease_token = gen_random_uuid(),
      lease_until = now() + interval '5 minutes'
  where id = j.id
  returning * into j;

  return jsonb_build_object('id', j.id, 'token', j.lease_token);
end;
$$;


-- Keep the CAS version of the settings row independent of the two source
-- grants. Missing entries use the pre-migration version, so historic,
-- currently authorized evidence continues to compare byte-for-byte.
alter table private.memory_consents add column source_versions jsonb not null default '{}';

create or replace function private.memory_consent_before()
returns trigger language plpgsql security definer set search_path='' as $$
declare k text;
begin
  if tg_op='UPDATE' then
    if new.id<>old.id or new.owner_id<>old.owner_id or new.relationship_id is distinct from old.relationship_id
       or new.purpose<>old.purpose then raise exception 'IMMUTABLE_CONSENT_SCOPE';end if;
    new.version:=old.version+1;
    if new.purpose='source_memory' then
      foreach k in array array['personal_items','private_notes'] loop
        new.source_versions:=jsonb_set(new.source_versions,array[k],to_jsonb(
          case when old.enabled and new.enabled and k=any(old.source_tables) and k=any(new.source_tables)
             and coalesce((old.source_since->>k)::timestamptz,old.since_at)
                is not distinct from coalesce((new.source_since->>k)::timestamptz,new.since_at)
            then coalesce((old.source_versions->>k)::bigint,old.version)
            else new.version end));
      end loop;
    end if;
  else
    new.version:=1;
  end if;
  new.membership_epoch:=case when new.purpose in ('profile_memory','source_memory') then null
    else (select epoch from private.membership_epochs where relationship_id=new.relationship_id) end;
  new.updated_at:=clock_timestamp();
  return new;
end $$;

create or replace function private.memory_source_authorization(p_table text,p_source uuid)
returns jsonb language plpgsql security definer set search_path='' stable as $$
declare grant_version bigint; a jsonb;
begin
  if p_table in ('personal_items','private_notes') then
    select coalesce((c.source_versions->>p_table)::bigint,c.version) into grant_version
    from private.source_revisions s join private.memory_consents c
      on c.owner_id=s.owner_id and c.relationship_id is null and c.purpose='source_memory'
    where s.source_table=p_table and s.source_id=p_source and c.enabled and p_table=any(c.source_tables)
      and s.origin_at>=coalesce((c.source_since->>p_table)::timestamptz,c.since_at);
    if not found then return null;end if;
    a:=private.memory_source_authorization_before_defaults(p_table,p_source);
    if a is null then return null;end if;
    return jsonb_set(a,'{consents,0,version}',to_jsonb(grant_version));
  end if;
  return private.memory_source_authorization_before_defaults(p_table,p_source);
end $$;

-- One durable ticket per pending revision. No input text is retained in
-- the queue. Origin is still the consent boundary, never the ack cursor.
create table private.portrait_changes (
  source_table text not null check(source_table in ('personal_items','private_notes')),
  source_id uuid not null,
  owner_id uuid not null references auth.users on delete cascade,
  relationship_id uuid,
  revision bigint not null,
  ticket uuid not null default gen_random_uuid(),
  chars int not null,
  origin_at timestamptz not null,
  queued_at timestamptz not null default clock_timestamp(),
  continuation boolean not null default false,
  primary key(source_table,source_id),
  foreign key(source_table,source_id) references private.source_revisions(source_table,source_id) on delete cascade
);
alter table private.portrait_changes enable row level security;
revoke all on private.portrait_changes from public,anon,authenticated,service_role;
create index portrait_changes_owner on private.portrait_changes(owner_id,relationship_id,origin_at,source_table,source_id);

create function private.queue_portrait_source(p_table text,p_id uuid)
returns void language plpgsql security definer set search_path='' as $$
begin
  if p_table not in ('personal_items','private_notes') then return;end if;
  insert into private.portrait_changes as q(source_table,source_id,owner_id,relationship_id,revision,origin_at,chars)
  select s.source_table,s.source_id,s.owner_id,s.relationship_id,s.revision,s.origin_at,
         length(btrim(coalesce(m.content,n.content,'')))
  from private.source_revisions s
  join private.memory_consents c on c.owner_id=s.owner_id and c.purpose='source_memory'
    and c.relationship_id is null and c.enabled and s.source_table=any(c.source_tables)
    and s.origin_at>=coalesce((c.source_since->>s.source_table)::timestamptz,c.since_at)
  left join public.personal_items m on s.source_table='personal_items' and m.id=s.source_id
  left join public.private_notes n on s.source_table='private_notes' and n.id=s.source_id
  where s.source_table=p_table and s.source_id=p_id and not s.deleted and (m.id is not null or n.id is not null)
    and not exists(select from private.memory_suppressions b where b.owner_id=s.owner_id
      and b.source_table=s.source_table and b.source_id=s.source_id)
  on conflict (source_table,source_id) do update set
    revision=excluded.revision,ticket=excluded.ticket,chars=excluded.chars,
    relationship_id=excluded.relationship_id,origin_at=excluded.origin_at,queued_at=excluded.queued_at;
  if not found then
    delete from private.portrait_changes where source_table=p_table and source_id=p_id;
  end if;
end $$;

create function private.portrait_source_changed() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  if tg_op='INSERT' or new.revision<>old.revision or new.deleted<>old.deleted or new.forget_epoch<>old.forget_epoch then
    perform private.queue_portrait_source(new.source_table,new.source_id);
  end if;
  return null;
end $$;
create trigger portrait_source_changed after insert or update on private.source_revisions
for each row when(new.source_table in ('personal_items','private_notes'))
execute function private.portrait_source_changed();

-- If a comparison parent or a single input is withdrawn, rebuild from the
-- remaining authorized evidence. An explicit archive is not a replay request.
create function private.portrait_inputs_changed() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  perform private.queue_portrait_source(s.source_table,s.source_id)
  from private.memory_sources s where s.memory_id=old.id
    and s.source_table in ('personal_items','private_notes');
  return null;
end $$;
create trigger portrait_inputs_changed after update of lifecycle_state on private.memory_units
for each row when(old.scope_type='personal' and old.lifecycle_state='active' and new.lifecycle_state='inactive')
execute function private.portrait_inputs_changed();
revoke all on function private.queue_portrait_source(text,uuid),private.portrait_source_changed(),
  private.portrait_inputs_changed() from public,anon,authenticated,service_role;

create or replace function private.memory_consent_after() returns trigger
language plpgsql security definer set search_path='' as $$
declare cid uuid; mid uuid; s record; k text; uid uuid;
begin
  cid:=case when tg_op='DELETE' then old.id else new.id end;
  if coalesce(new.purpose,old.purpose)='source_memory' then
    uid:=coalesce(new.owner_id,old.owner_id);
    foreach k in array array['personal_items','private_notes'] loop
      if tg_op='UPDATE' and (
        (not (old.enabled and k=any(old.source_tables)) and not (new.enabled and k=any(new.source_tables)))
        or coalesce((old.source_versions->>k)::bigint,old.version)
          =coalesce((new.source_versions->>k)::bigint,new.version)
      ) then continue;end if;
      delete from private.portrait_changes where owner_id=uid and source_table=k;
      if tg_op<>'INSERT' then
        for mid in select m.id from private.memory_units m
          where m.owner_id=uid and m.scope_type='personal' and m.lifecycle_state<>'inactive'
            and exists(select from private.memory_sources ms where ms.memory_id=m.id and ms.source_table=k)
        loop perform private.invalidate_memory(mid);end loop;
      end if;
      if tg_op<>'DELETE' and new.enabled and k=any(new.source_tables) then
        perform private.queue_portrait_source(v.source_table,v.source_id)
          from private.source_revisions v where v.owner_id=uid and v.source_table=k and not v.deleted
          and v.origin_at>=coalesce((new.source_since->>k)::timestamptz,new.since_at);
      end if;
    end loop;
    return null;
  end if;
 for mid in select memory_id from private.memory_dependencies where consent_id=cid loop perform private.invalidate_memory(mid); end loop;
 -- A newly added local deny also supersedes a formerly effective global allow.
 if TG_OP<>'DELETE' then
  for mid in select m.id from private.memory_units m where
   (owner_id=new.owner_id or (scope_type='shared' and relationship_id=new.relationship_id)) and
   (new.relationship_id is null or relationship_id=new.relationship_id) and exists(select 1 from private.memory_sources ms
    where ms.memory_id=m.id and private.memory_source_authorization(ms.source_table,ms.source_id) is distinct from coalesce(ms.source_authorization,m.authorization_snapshot))
   loop perform private.invalidate_memory(mid); end loop;
  if new.enabled then
   for s in select source_table,source_id from private.source_revisions where
    (owner_id=new.owner_id or (source_table='relationship_wish_cards' and relationship_id=new.relationship_id))
    and (new.relationship_id is null or relationship_id=new.relationship_id) and not deleted loop
    perform private.enqueue_memory_source(s.source_table,s.source_id);
   end loop;
  end if;
 end if;
 return null;
end $$;

create or replace function private.insert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb,
  p_existing_memory_refs jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_verified_refs jsonb := '[]'::jsonb;
  v_primary_auth jsonb := null;
  v_primary_src_id uuid := null;
  v_all_consents jsonb := '[]'::jsonb;
  v_ref jsonb;
  v_ref_table text;
  v_ref_id uuid;
  v_ref_rev bigint;
  v_cur_rev bigint;
  v_cur_auth jsonb;
  v_mem_ref jsonb;
  v_mem_id uuid;
  v_mem_ver bigint;
  v_cur_mem_ver bigint;
  x jsonb;
  c jsonb;
  raw_type text;
  mapped_type text;
  mapped_tag text;
  body text;
  quote text;
  mid uuid;
  inserted_count integer := 0;
  valid_duplicate boolean := false;
  relevant_relationship uuid;
begin
  if p_owner is null or jsonb_typeof(p_candidates) is distinct from 'array' then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_owner) then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Strictly require a non-empty source snapshot; NO legacy fallback allowed.
  if p_source_refs is null or jsonb_typeof(p_source_refs) is distinct from 'array' or jsonb_array_length(p_source_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  for v_ref in select * from jsonb_array_elements(p_source_refs) loop
    v_ref_table := v_ref->>'table';
    begin
      v_ref_id := (v_ref->>'id')::uuid;
      v_ref_rev := (v_ref->>'revision')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_ref_table not in ('personal_items', 'private_notes') or v_ref_id is null or v_ref_rev is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select s.revision, private.memory_source_authorization(s.source_table, s.source_id)
      into v_cur_rev, v_cur_auth
      from private.source_revisions s
     where s.owner_id = p_owner
       and s.source_table = v_ref_table
       and s.source_id = v_ref_id
       and s.deleted is false;

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null
       or v_cur_auth is distinct from v_ref->'authorization' then
      raise exception 'STALE_CONTEXT';
    end if;

    if v_primary_auth is null then
      v_primary_auth := v_cur_auth;
      v_primary_src_id := v_ref_id;
    end if;
    v_all_consents := v_all_consents || coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := v_verified_refs || jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev, 'authorization', v_cur_auth)
    );
  end loop;

  -- Re-verify EVERY existing memory that entered the LLM prompt (id + version + validity).
  if jsonb_typeof(p_existing_memory_refs) is distinct from 'array' then
    raise exception 'STALE_CONTEXT';
  end if;
  for v_mem_ref in select * from jsonb_array_elements(p_existing_memory_refs) loop
    begin
      v_mem_id := (v_mem_ref->>'id')::uuid;
      v_mem_ver := (v_mem_ref->>'version')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_mem_id is null or v_mem_ver is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select m.version
      into v_cur_mem_ver
      from private.memory_units m
     where m.id = v_mem_id
       and m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state in ('confirmed', 'candidate')
       and private.memory_unit_valid(m.id) is true;

    if not found or v_cur_mem_ver is distinct from v_mem_ver then
      raise exception 'STALE_CONTEXT';
    end if;
  end loop;

  if v_primary_auth is null or jsonb_array_length(v_verified_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  -- A single space can be recorded on the unit. Cross-space conclusions
  -- remain personal and are excluded from any one relationship's chat.
  select case when count(distinct r) = 1 then (array_agg(r) filter(where r is not null))[1] end
    into relevant_relationship
    from (select (ref->'authorization'->>'relationship_id')::uuid r
          from jsonb_array_elements(v_verified_refs) ref) a;

  for x in select * from jsonb_array_elements(p_candidates) limit 5 loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      continue;
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      continue;
    end if;

    if exists (
      select 1
      from private.memory_units m
      where m.scope_type = 'personal'
        and m.owner_id = p_owner
        and m.lifecycle_state = 'active'
        and m.confirmation_state in ('confirmed', 'candidate')
        and m.content is not null and m.relationship_id is not distinct from relevant_relationship
        and private.portrait_in_scope(m.id,p_owner,relevant_relationship,'personal_chat')
        and lower(btrim(m.content)) = lower(body)
        and private.memory_unit_valid(m.id)
    ) then
      valid_duplicate := true;
      continue;
    end if;

    raw_type := coalesce(x->>'memory_type', 'habit_pattern');
    mapped_type := case raw_type
      when 'life_goal' then 'goal'
      when 'preference' then 'preference'
      else 'pattern'
    end;
    mapped_tag := case raw_type
      when 'life_goal' then 'goal'
      when 'emotional_trigger' then 'emotion_pattern'
      when 'relationship_style' then 'communication'
      when 'preference' then 'care'
      else 'event'
    end;
    quote := left(btrim(coalesce(x->>'evidence_quote', body)), 140);

    insert into private.memory_units (
      scope_type,
      owner_id,
      relationship_id,
      memory_type,
      content,
      authorization_snapshot,
      factual_basis,
      context_tag,
      confidence,
      valid_until,
      operation,
      confirmation_state,
      lifecycle_state
    )
    values (
      'personal',
      p_owner,
      relevant_relationship,
      mapped_type,
      body,
      v_primary_auth,
      jsonb_build_array(jsonb_build_object('source_id', v_primary_src_id, 'quote', quote)),
      mapped_tag,
      0.85,
      clock_timestamp() + interval '180 days',
      'ADD',
      'candidate',
      'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(v_verified_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version, source_authorization)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint, v_ref->'authorization')
      on conflict do nothing;
    end loop;

    for c in select * from jsonb_array_elements(v_all_consents) loop
      insert into private.memory_dependencies (memory_id, consent_id, consent_version)
      values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
      on conflict do nothing;
    end loop;

    insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
    select mid, ref.id, ref.version
    from jsonb_to_recordset(p_existing_memory_refs) as ref(id uuid, version bigint)
    on conflict do nothing;

    insert into private.memory_audit (operation, memory_id, status)
    values ('ADD', mid, 'done');

    if private.memory_unit_valid(mid) is not true then raise exception 'STALE_CONTEXT';end if;
    inserted_count := inserted_count + 1;
  end loop;

  -- An explicitly empty or deduplicated result is valid. A malformed
  -- non-empty result must not consume the source cursor in the outer RPC.
  if inserted_count=0 and not valid_duplicate and jsonb_array_length(p_candidates)>0 then
    raise exception 'INVALID_MEMORY';
  end if;
  return inserted_count;
end $$;

-- Migrate only work beyond the previous checkpoint and revisions that
-- changed after consolidation. Never acknowledge a ticket by timestamp.
do $$
declare row record; mid uuid;
begin
  for row in
    select s.source_table,s.source_id
    from private.source_revisions s
    join private.memory_consents c on c.owner_id=s.owner_id and c.purpose='source_memory'
      and c.enabled and c.relationship_id is null and s.source_table=any(c.source_tables)
    left join private.user_worker_state w on w.user_id=s.owner_id
    where s.source_table in ('private_notes','personal_items') and not s.deleted
      and s.origin_at>=coalesce((c.source_since->>s.source_table)::timestamptz,c.since_at)
      and (
        ((w.last_memory_source_at is null or (s.origin_at,s.source_table,s.source_id)>
              (w.last_memory_source_at,w.last_memory_source_table,w.last_memory_source_id))
         and (s.origin_at>=now()-interval '14 days' or w.memory_consolidation_pending_through is not null))
        or (s.revision>1 and s.changed_at>w.last_memory_consolidated_at)
      )
  loop perform private.queue_portrait_source(row.source_table,row.source_id); end loop;
  update private.portrait_changes c set continuation=true
  from private.user_worker_state w where c.owner_id=w.user_id and c.origin_at<=w.memory_consolidation_pending_through;

  -- Retire cross-space comparison results intact. Changes to lifecycle
  -- requeue their own inputs and those of affected descendants.
  for mid in select m.id from private.memory_units m
    where m.scope_type='personal' and m.lifecycle_state='active'
      and exists(select from private.memory_comparison_dependencies d where d.memory_id=m.id)
      and not private.portrait_in_scope(m.id,m.owner_id,m.relationship_id,'personal_chat')
  loop perform private.invalidate_memory(mid);end loop;
end $$;

-- Aggregate pending metadata once. A batch can combine global memos and one
-- space's notes. Independent spaces never contribute to each other's gate.
create or replace function public.list_cross_source_candidates(
  p_hours integer default 72, p_limit integer default 15, p_min_items integer default 3,
  p_min_chars integer default 60, p_max_pending_candidates integer default 6
) returns jsonb language sql stable security definer set search_path='' as $$
  with grouped as materialized (
    select q.owner_id,q.relationship_id, count(*) n,sum(q.chars) chars,
           min(q.queued_at) oldest, bool_or(q.continuation) continuation
    from private.portrait_changes q
    where q.relationship_id is null or exists(
      select from public.relationship_members rm join public.relationships r on r.id=rm.relationship_id
      where rm.relationship_id=q.relationship_id and rm.user_id=q.owner_id and r.status='active')
    group by q.owner_id,q.relationship_id
  ), choice as (
    select distinct on (g.owner_id) g.owner_id,g.relationship_id,
           w.last_memory_consolidated_at,w.last_memory_source_at,
           w.last_memory_source_table,w.last_memory_source_id,
           least(g.oldest,m.oldest) oldest
    from grouped g left join grouped m on m.owner_id=g.owner_id
      and g.relationship_id is not null and m.relationship_id is null
    left join private.user_worker_state w on w.user_id=g.owner_id
    where (w.memory_retry_at is null or w.memory_retry_at<=now())
      and not exists(select from public.deletion_requests d where d.user_id=g.owner_id)
      and (g.continuation or m.continuation or (
        (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at<=now()-
          make_interval(hours=>least(greatest(coalesce(p_hours,72),1),720)))
        and g.n+coalesce(m.n,0)>=least(greatest(coalesce(p_min_items,3),1),50)
        and g.chars+coalesce(m.chars,0)>=least(greatest(coalesce(p_min_chars,60),0),5000)
      ))
    order by g.owner_id,g.continuation desc,g.oldest,g.relationship_id nulls first
  ), activity as materialized (
    select * from choice c
    where (select count(*) from (select 1 from private.memory_units m
           where m.owner_id=c.owner_id and m.scope_type='personal' and m.content is not null
             and m.confirmation_state='candidate' and m.lifecycle_state='active'
             and private.memory_unit_valid(m.id)
           limit least(greatest(coalesce(p_max_pending_candidates,6),1),50)) capped)
           < least(greatest(coalesce(p_max_pending_candidates,6),1),50)
    order by last_memory_consolidated_at asc nulls first,oldest,owner_id
    limit least(greatest(coalesce(p_limit,15),1),50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id',u.owner_id,
    'new_item_count',batch.n,'new_total_chars',batch.chars,
    'memos',batch.memos,'emotions',batch.emotions,'chat_messages','[]'::jsonb,
    'source_refs',batch.refs,'existing_memories',existing.memories,'existing_memory_refs',existing.refs,
    'checkpoint',jsonb_build_object(
      'previous_at',u.last_memory_source_at,'previous_table',u.last_memory_source_table,
      'previous_id',u.last_memory_source_id,'has_more',batch.n>15,
      'pending_through',case when batch.n>15 then batch.through end,
      'scope',batch.scope_id,'pending_scope',u.relationship_id,
      'inputs_hash',md5(jsonb_build_array(batch.refs,existing.refs,batch.scope_id,u.relationship_id,
        batch.n>15,case when batch.n>15 then extract(epoch from batch.through) end)::text)
    )
  ) order by u.last_memory_consolidated_at asc nulls first,u.oldest,u.owner_id),'[]')
  from activity u
  cross join lateral (
    with authorized as materialized (
      select q.*,private.memory_source_authorization(q.source_table,q.source_id) as auth
      from private.portrait_changes q
      where q.owner_id=u.owner_id and (q.relationship_id is null or q.relationship_id=u.relationship_id)
    ), ranked as (
      select a.*,count(*) over () n,sum(a.chars) over () total,
        max(a.queued_at) over () through,bool_or(a.continuation) over () carry
      from authorized a where a.auth is not null
      order by a.continuation desc,a.origin_at,a.source_table,a.source_id limit 15
    )
    select max(q.n) n,max(q.total) chars,max(q.through) through,
      (array_agg(q.relationship_id) filter(where q.relationship_id is not null))[1] scope_id,
      coalesce(jsonb_agg(jsonb_build_object('id',p.id,'kind',p.kind,'content',p.content,
        'created_at',p.created_at,'revision',q.revision) order by q.origin_at,q.source_id)
        filter(where p.id is not null),'[]') memos,
      coalesce(jsonb_agg(jsonb_build_object('id',n.id,'mood',n.mood,'content',n.content,
        'created_at',n.created_at,'revision',q.revision) order by q.origin_at,q.source_id)
        filter(where n.id is not null),'[]') emotions,
      jsonb_agg(jsonb_build_object('table',q.source_table,'id',q.source_id,
        'revision',q.revision,'authorization',q.auth,'ticket',q.ticket)
        order by q.origin_at,q.source_table,q.source_id) refs
    from ranked q
    left join public.personal_items p on q.source_table='personal_items' and p.id=q.source_id
    left join public.private_notes n on q.source_table='private_notes' and n.id=q.source_id
    having bool_or(q.carry) or (max(q.n)>=least(greatest(coalesce(p_min_items,3),1),50)
        and max(q.total)>=least(greatest(coalesce(p_min_chars,60),0),5000))
  ) batch
  cross join lateral (
    select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'content',m.content,
              'type',m.memory_type,'state',m.confirmation_state) order by m.updated_at desc,m.id),'[]') memories,
           coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)
              order by m.updated_at desc,m.id),'[]') refs
    from (
      select * from private.memory_units m where m.owner_id=u.owner_id and m.scope_type='personal'
        and m.content is not null and m.confirmation_state in ('confirmed','candidate') and m.lifecycle_state='active'
        and (m.relationship_id is null or m.relationship_id=batch.scope_id)
        and private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
      order by m.updated_at desc,m.id limit 25
    ) m
  ) existing;
$$;

-- Validate the exact prompt at dispatch and commit. Each input retains its
-- revision, authorization and queue ticket. Updating the same revision's
-- comparison evidence also replaces the ticket, fencing a delayed reply.
create function private.portrait_batch_current(p_owner uuid,p_source_refs jsonb,
  p_existing_memory_refs jsonb,p_checkpoint jsonb)
returns boolean language plpgsql stable security definer set search_path='' as $$
declare prior private.user_worker_state; scope_id uuid; pending_scope uuid;
begin
  select * into prior from private.user_worker_state where user_id=p_owner;
  scope_id:=(p_checkpoint->>'scope')::uuid;
  pending_scope:=(p_checkpoint->>'pending_scope')::uuid;
  if jsonb_typeof(p_checkpoint) is distinct from 'object'
     or jsonb_typeof(p_source_refs) is distinct from 'array'
     or jsonb_typeof(p_existing_memory_refs) is distinct from 'array'
     or jsonb_typeof(p_checkpoint->'has_more') is distinct from 'boolean'
     or prior.last_memory_source_at is distinct from (p_checkpoint->>'previous_at')::timestamptz
     or prior.last_memory_source_table is distinct from p_checkpoint->>'previous_table'
     or prior.last_memory_source_id is distinct from (p_checkpoint->>'previous_id')::uuid
     or p_checkpoint->>'inputs_hash' is distinct from
         md5(jsonb_build_array(p_source_refs,p_existing_memory_refs,scope_id,pending_scope,
           (p_checkpoint->>'has_more')::boolean,
           extract(epoch from (p_checkpoint->>'pending_through')::timestamptz))::text)
     or exists(select from public.deletion_requests where user_id=p_owner)
     or prior.memory_retry_at>now() then return false;end if;
  if jsonb_array_length(p_source_refs) not between 1 and 15
     or jsonb_array_length(p_existing_memory_refs)>25
     or (select count(distinct q.ticket)
          from jsonb_to_recordset(p_source_refs) r("table" text,id uuid,revision bigint,ticket uuid)
          join private.portrait_changes q on q.source_table=r."table" and q.source_id=r.id
            and q.ticket=r.ticket and q.revision=r.revision and q.owner_id=p_owner
            and (q.relationship_id is null or q.relationship_id=scope_id)
        )<>jsonb_array_length(p_source_refs)
     or exists(select from jsonb_to_recordset(p_existing_memory_refs) r(id uuid)
          where not private.portrait_in_scope(r.id,p_owner,scope_id,'personal_chat'))
  then return false;end if;
  return true;
end $$;
revoke all on function private.portrait_batch_current(uuid,jsonb,jsonb,jsonb) from public,anon,authenticated,service_role;

create or replace function public.check_consolidation_batch(p_owner uuid,p_source_refs jsonb,
  p_existing_memory_refs jsonb,p_checkpoint jsonb,p_defer boolean default false)
returns boolean language plpgsql security definer set search_path='' as $$
begin
  perform private.lock_ai_state();
  if not private.portrait_batch_current(p_owner,p_source_refs,p_existing_memory_refs,p_checkpoint)
    then return false;end if;
  -- A stale model failure must not back off the replacement batch after a
  -- membership, consent or comparison input change.
  perform private.insert_cross_source_memory_candidates(p_owner,'[]',p_source_refs,p_existing_memory_refs);
  if p_defer then
    insert into private.user_worker_state as w(user_id,memory_failures,memory_retry_at)
      values(p_owner,1,now()+interval '5 minutes') on conflict(user_id) do update
      set memory_failures=least(w.memory_failures+1,7),
          memory_retry_at=now()+interval '5 minutes'*(1<<least(w.memory_failures,6));
    return true;
  end if;
  return true;
end $$;

create or replace function public.finish_cross_source_memory_batch(
  p_owner uuid,p_candidates jsonb,p_source_refs jsonb,p_existing_memory_refs jsonb,p_checkpoint jsonb
) returns integer language plpgsql security definer set search_path='' as $$
declare last_source private.source_revisions; pending_through timestamptz; inserted_count integer; consumed int;
begin
  perform private.lock_ai_state();
  if not private.portrait_batch_current(p_owner,p_source_refs,p_existing_memory_refs,p_checkpoint)
    then raise exception 'STALE_CONTEXT';end if;
  inserted_count:=private.insert_cross_source_memory_candidates(p_owner,p_candidates,p_source_refs,p_existing_memory_refs);
  select s.* into last_source
  from jsonb_to_recordset(p_source_refs) as ref("table" text,id uuid)
  join private.source_revisions s on s.source_table=ref."table" and s.source_id=ref.id
  order by s.origin_at desc,s.source_table desc,s.source_id desc limit 1;
  pending_through:=(p_checkpoint->>'pending_through')::timestamptz;
  if not found or (p_checkpoint->>'has_more')::boolean is distinct from (pending_through is not null)
    then raise exception 'STALE_CONTEXT';end if;
  delete from private.portrait_changes q using jsonb_to_recordset(p_source_refs)
    as r("table" text,id uuid,ticket uuid)
    where q.owner_id=p_owner and q.source_table=r."table" and q.source_id=r.id and q.ticket=r.ticket;
  get diagnostics consumed=row_count;
  if consumed<>jsonb_array_length(p_source_refs) then raise exception 'STALE_CONTEXT';end if;
  if pending_through is not null then
    update private.portrait_changes set continuation=true
      where owner_id=p_owner and queued_at<=pending_through and not continuation
        and (relationship_id is null or relationship_id=(p_checkpoint->>'pending_scope')::uuid);
  end if;
  insert into private.user_worker_state(user_id, last_memory_consolidated_at, last_memory_source_at,
    last_memory_source_table, last_memory_source_id, memory_consolidation_pending_through, updated_at)
  values (p_owner, now(), last_source.origin_at, last_source.source_table, last_source.source_id,
    pending_through, now())
  on conflict (user_id) do update set
    last_memory_consolidated_at = excluded.last_memory_consolidated_at,
    last_memory_source_at = excluded.last_memory_source_at,
    last_memory_source_table = excluded.last_memory_source_table,
    last_memory_source_id = excluded.last_memory_source_id,
    memory_consolidation_pending_through = excluded.memory_consolidation_pending_through,
    updated_at = excluded.updated_at,
    memory_retry_at = null, memory_failures=0;
  return inserted_count;
end $$;

commit;
