-- Independent leases, bounded vector changes and deterministic reconciliation.
begin;
create index if not exists advice_ready_events on private.advice_source_events(retry_at,owner_id,relationship_id,id)
 where processed_at is null and event_type='upsert' and attempts<3;
create index if not exists shared_extract_pending on private.memory_outbox(created_at,id)
 where event_type='upsert' and status='pending' and attempts<3 and p3_kind='extract' and authorization_snapshot->>'scope_type'='shared';
create index if not exists pending_review_created on public.review_jobs(created_at,id) where status='pending';
create index if not exists delete_scheduled on public.deletion_requests(scheduled_at);
create index if not exists vector_eligible_ids on private.memory_units(id) where confirmation_state='confirmed' and lifecycle_state='active';
create table private.vector_changes (
 memory_id uuid primary key references private.memory_units(id) on delete cascade,
 ticket uuid not null default gen_random_uuid(), available_at timestamptz not null default now());
create index vector_changes_ready on private.vector_changes(available_at,memory_id);
create table private.worker_leases (
 task text primary key, token uuid, expires_at timestamptz, cursor_id uuid, cursor_doc text);
alter table private.worker_leases enable row level security;
alter table private.vector_changes enable row level security;
revoke all on private.worker_leases,private.vector_changes from public,anon,authenticated,service_role;
create function public.worker_lease(p_task text,p_token uuid,p_seconds integer) returns boolean
language plpgsql security definer set search_path='' as $$
begin
 if p_task not in ('cross_source','mango','maintenance','deletion') or p_token is null then raise exception 'INVALID_INPUT';end if;
 if p_seconds<=0 then
  update private.worker_leases set token=null,expires_at=null where task=p_task and token=p_token;
 else
  insert into private.worker_leases as w(task,token,expires_at)
   values(p_task,p_token,clock_timestamp()+make_interval(secs=>least(1800,p_seconds)))
   on conflict(task) do update set token=excluded.token,expires_at=excluded.expires_at
   where w.token=p_token or w.expires_at is null or w.expires_at<clock_timestamp();
 end if;
 return found;
end $$;
create function private.enqueue_vector_change() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if new.lifecycle_state='active' and new.confirmation_state='confirmed' then
  insert into private.vector_changes(memory_id) values(new.id) on conflict(memory_id)
   do update set ticket=gen_random_uuid(),available_at=clock_timestamp();
 else delete from private.vector_changes where memory_id=new.id;
 end if;
 return null;
end $$;
create trigger enqueue_vector after insert or update of version,confirmation_state,lifecycle_state,content,valid_until
 on private.memory_units for each row execute function private.enqueue_vector_change();
insert into private.vector_changes(memory_id)
 select id from private.memory_units where lifecycle_state='active' and confirmation_state='confirmed' on conflict do nothing;

-- Crash recovery uses an expiring ticket. A concurrent edit replaces the ticket
-- so old acknowledgements cannot erase the new work.
create function public.claim_vector_changes(p_user uuid default null,p_limit int default 32) returns jsonb
language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
 with due as (
  select v.memory_id from private.vector_changes v join private.memory_units m on m.id=v.memory_id
  where v.available_at<=now() and (p_user is null or (m.owner_id=p_user and m.scope_type='personal')
   or (m.scope_type='shared' and exists(select from public.relationship_members rm join public.relationships r on r.id=rm.relationship_id
    where rm.user_id=p_user and rm.relationship_id=m.relationship_id and r.status='active')))
  order by v.available_at,v.memory_id limit greatest(1,least(p_limit,64)) for update of v skip locked
 ), taken as (
  update private.vector_changes v set available_at=clock_timestamp()+interval '5 minutes',ticket=gen_random_uuid()
  from due where v.memory_id=due.memory_id returning v.memory_id,v.ticket
 ), valid as materialized (
  select m.* from taken v join private.memory_units m on m.id=v.memory_id where
    m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
    and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
    and not exists(select from public.deletion_requests d where d.user_id=m.owner_id)
 )
 select coalesce(jsonb_agg(jsonb_build_object('id',v.memory_id,'ticket',v.ticket,'version',m.version,
  'owner_id',m.owner_id,'relationship_id',m.relationship_id,'scope_type',m.scope_type,
  'memory_type',m.memory_type,'updated_at',m.updated_at,
  'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)), '[]')
 into result from taken v left join valid m on m.id=v.memory_id;
 return result;
end $$;
create function public.ack_vector_changes(p_tickets uuid[]) returns int
language sql security definer set search_path='' as $$
 with gone as (delete from private.vector_changes where ticket=any(p_tickets) returning 1)
 select count(*)::int from gone;
$$;
create unique index vector_ticket on private.vector_changes(ticket);

-- Walk both keyspaces one bounded page per maintenance run, even past 10k.
-- Never decide orphanhood from the absence of an ID on an incomplete page.
create function public.recheck_vector_window() returns int
language plpgsql security definer set search_path='' as $$
declare w private.worker_leases; ids uuid[]; docs text[]; changed uuid[]; n int;
begin
 if to_regclass('private.openjiuwen_memory_vectors') is null then return 0; end if;
 insert into private.worker_leases(task) values('vector_cursor') on conflict do nothing;
 select * into w from private.worker_leases where task='vector_cursor' for update;
 ids:=array(select id from private.memory_units where id>coalesce(w.cursor_id,'00000000-0000-0000-0000-000000000000')
  and lifecycle_state='active' and confirmation_state='confirmed' order by id limit 500);
 docs:=array(select doc_id from private.openjiuwen_memory_vectors where collection_name='zhijian_semantic_memories'
  and doc_id>coalesce(w.cursor_doc,'') order by doc_id limit 32);
 changed:=array(select m.id from private.memory_units m left join private.openjiuwen_memory_vectors v
  on v.collection_name='zhijian_semantic_memories' and v.doc_id='ledger:'||m.id::text
 where m.id=any(ids) and (v.doc_id is null or v.metadata->>'ledger_version' is distinct from m.version::text
  or v.metadata->>'content_hash' is null)
  and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
  and not exists(select from public.deletion_requests d where d.user_id=m.owner_id)
  and private.memory_unit_valid(m.id));
 -- Prune only after taking the same fence as memory edits and verifying again.
 if cardinality(docs)>0 and exists(select from private.openjiuwen_memory_vectors v where collection_name='zhijian_semantic_memories' and v.doc_id=any(docs)
   and (v.doc_id like 'distilled:%' or (v.doc_id like 'ledger:%' and not exists(
    select from private.memory_units m where m.id=case when substring(v.doc_id from 8) ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then substring(v.doc_id from 8)::uuid end
    and m.lifecycle_state='active' and m.confirmation_state='confirmed'
    and private.memory_unit_valid(m.id)
    and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
    and not exists(select from public.deletion_requests d where d.user_id=m.owner_id)
   )))) then
  perform private.lock_ai_state();
  delete from private.openjiuwen_memory_vectors v where collection_name='zhijian_semantic_memories' and v.doc_id=any(docs)
   and (v.doc_id like 'distilled:%' or (v.doc_id like 'ledger:%' and not exists(
    select from private.memory_units m where m.id=case when substring(v.doc_id from 8) ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then substring(v.doc_id from 8)::uuid end
    and m.lifecycle_state='active' and m.confirmation_state='confirmed'
    and private.memory_unit_valid(m.id)
    and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
    and not exists(select from public.deletion_requests d where d.user_id=m.owner_id)
   )));
 end if;
 insert into private.vector_changes(memory_id)
 select id from private.memory_units where id=any(changed) on conflict do nothing;
 get diagnostics n=row_count;
 update private.worker_leases set cursor_id=case when cardinality(ids)=500 then ids[500] end,
  cursor_doc=case when cardinality(docs)=32 then docs[32] end where task='vector_cursor';
 return n;
end $$;
create or replace function public.vector_ledger_page(
  p_limit integer default 200,
  p_after uuid default null,
  p_user uuid default null
)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', m.id,
        'version', m.version,
        'scope_type', m.scope_type,
        'owner_id', m.owner_id,
        'relationship_id', m.relationship_id,
        'memory_type', m.memory_type,
        'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end,
        'updated_at', m.updated_at
      )
      order by m.id asc
    ),
    '[]'::jsonb
  )
  from (
    select m.*
    from private.memory_units m
    where (p_after is null or m.id>p_after) and m.confirmation_state = 'confirmed'
      and m.lifecycle_state = 'active'
      and private.memory_unit_valid(m.id) is true
      and not exists (
        select 1
        from private.memory_sources ms
        where ms.memory_id = m.id
          and ms.source_table = 'profile_entries'
      )
      and (
        m.owner_id is null
        or not exists (
          select 1 from public.deletion_requests d where d.user_id = m.owner_id
        )
      )
      and (
        p_user is null
        or (m.scope_type='personal' and m.owner_id = p_user)
        or (
          m.scope_type = 'shared'
          and exists (
            select 1
            from public.relationship_members rm
            join public.relationships r on r.id = rm.relationship_id
            where rm.relationship_id = m.relationship_id
              and rm.user_id = p_user
              and r.status = 'active'
          )
        )
      )
    order by m.id asc
    limit least(greatest(coalesce(p_limit, 200), 1), 500)

  ) m;
$$;

revoke all on function private.enqueue_vector_change(),public.worker_lease(text,uuid,int),public.claim_vector_changes(uuid,int),
 public.ack_vector_changes(uuid[]),public.recheck_vector_window(),public.vector_ledger_page(int,uuid,uuid) from public,anon,authenticated,service_role;
grant execute on function public.worker_lease(text,uuid,int),public.claim_vector_changes(uuid,int),
 public.ack_vector_changes(uuid[]),public.recheck_vector_window(),public.vector_ledger_page(int,uuid,uuid) to service_role;
create or replace function public.claim_advice_job(p_limit integer default 50) returns jsonb language plpgsql security definer set search_path='' as $$
declare cfg private.advice_runtime;c record;uid uuid;target uuid;j private.advice_jobs;
 refs jsonb;ids bigint[];start_at timestamptz;w timestamptz;t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();select * into cfg from private.advice_runtime;
 w:=((t at time zone 'Asia/Shanghai')::date+make_interval(hours=>cfg.window_hour)) at time zone 'Asia/Shanghai';
 if t<w or t>=w+make_interval(mins=>cfg.window_minutes) then return null;end if;
 with expired as (
   update private.advice_jobs set status='failed' where status='running' and lease_until<=t
   and id in(select id from private.advice_input_snapshots) returning event_ids
 ) update private.advice_source_events set attempts=attempts+1,retry_at=t+interval '5 minutes'*(attempts+1)
 where processed_at is null and id in (select unnest(event_ids) from expired);
 for c in select e.owner_id,e.relationship_id from private.advice_source_events e
   where e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
   group by e.owner_id,e.relationship_id having count(*)>=3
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
  select jsonb_agg(jsonb_build_object('id',x.source_id,'revision',x.revision) order by x.id),array_agg(x.id order by x.id) into refs,ids from
   (select e.* from private.advice_source_events e join public.private_notes n on n.id=e.source_id and n.revision=e.revision
    where e.owner_id=uid and e.relationship_id=c.relationship_id and e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
     and n.created_at>=greatest(start_at,t-interval '14 days') order by e.id limit least(greatest(coalesce(p_limit,50),1),50)) x;
  if coalesce(array_length(ids,1),0)<3 or (select count(distinct (n.created_at at time zone 'Asia/Shanghai')::date) from private.advice_source_events e join public.private_notes n on n.id=e.source_id where e.id=any(ids))<2 then continue;end if;
  -- Only release failed window reservations after fresh eligibility checks.
  delete from private.advice_input_snapshots s using private.advice_jobs old
    where s.id=old.id and s.owner_id=uid and s.relationship_id=c.relationship_id and s.window_start=w and old.status='failed';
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

create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15,
  p_min_items integer default 3,
  p_min_chars integer default 60,
  p_max_pending_candidates integer default 6
) returns jsonb
language sql stable security definer set search_path = '' as $$
  with eligible_users as (
    select c.owner_id as user_id, w.last_memory_source_at, w.last_memory_source_table,
           w.last_memory_source_id, w.memory_consolidation_pending_through,
           (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at <= now() -
             make_interval(hours => least(greatest(coalesce(p_hours,72),1),720))) as cooldown_elapsed,
           case when w.memory_consolidation_pending_through is not null then w.last_memory_source_at
                else greatest(w.last_memory_source_at, now() - interval '14 days') end as source_after
    from private.memory_consents c
    left join private.user_worker_state w on w.user_id = c.owner_id
    where c.purpose = 'source_memory' and c.relationship_id is null and c.enabled
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
      and (w.memory_consolidation_pending_through is not null or w.last_memory_consolidated_at is null
           or w.last_memory_consolidated_at <= now() - make_interval(hours => least(greatest(coalesce(p_hours,72),1),720)))
      and (select count(*) from (select 1 from private.memory_units m
           where m.owner_id = c.owner_id and m.scope_type = 'personal'
             and m.confirmation_state = 'candidate' and m.lifecycle_state = 'active'
             and private.memory_unit_valid(m.id) limit least(greatest(coalesce(p_max_pending_candidates,6),1),50)) capped) < least(greatest(coalesce(p_max_pending_candidates,6),1),50)
  ), authorized_records as materialized (
    select u.user_id, s.source_table, s.source_id, s.origin_at, s.revision,
           a.authorization,
           length(btrim(coalesce(p.content,n.content,''))) as chars
    from eligible_users u
    join private.source_revisions s on s.owner_id = u.user_id and not s.deleted
    left join public.personal_items p on s.source_table = 'personal_items' and p.id = s.source_id
    left join public.private_notes n on s.source_table = 'private_notes' and n.id = s.source_id
    cross join lateral (select private.memory_source_authorization(s.source_table, s.source_id) as authorization) a
    where (p.id is not null or n.id is not null) and a.authorization is not null
      and (s.origin_at > u.source_after or (
        s.origin_at = u.source_after and s.origin_at = u.last_memory_source_at
        and (s.source_table, s.source_id) > (u.last_memory_source_table, u.last_memory_source_id)
      ))
  ), totals as (
    select r.user_id,count(*) item_count,sum(r.chars) char_count,max(r.origin_at) latest_at,
           bool_or(r.origin_at<=u.memory_consolidation_pending_through) continuation
    from authorized_records r join eligible_users u using(user_id) group by r.user_id
  ), activity as (
    select u.*,a.item_count,a.char_count,a.latest_at
    from eligible_users u join totals a using(user_id)
    where a.item_count > 0 and (a.continuation or (
      u.cooldown_elapsed and a.item_count >= least(greatest(coalesce(p_min_items,3),1),50)
      and a.char_count >= least(greatest(coalesce(p_min_chars,60),0),5000)
    ))
    order by coalesce(a.continuation, false) desc, a.latest_at desc, u.user_id
    limit least(greatest(coalesce(p_limit,15),1),50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id', u.user_id,
    'new_item_count', u.item_count,
    'new_total_chars', u.char_count,
    'memos', batch.memos,
    'emotions', batch.emotions,
    'chat_messages', '[]'::jsonb,
    'source_refs', batch.refs,
    'checkpoint', jsonb_build_object(
      'previous_at', u.last_memory_source_at, 'previous_table', u.last_memory_source_table,
      'previous_id', u.last_memory_source_id, 'has_more', u.item_count > jsonb_array_length(batch.refs),
      'pending_through', case when u.item_count > jsonb_array_length(batch.refs) then u.latest_at end
    ),
    'existing_memories', existing.memories,
    'existing_memory_refs', existing.refs
  )), '[]'::jsonb)
  from activity u
  cross join lateral (
    select
      coalesce(jsonb_agg(r.record order by r.origin_at, r.source_id)
        filter (where r.source_table = 'personal_items'), '[]'::jsonb) as memos,
      coalesce(jsonb_agg(r.record order by r.origin_at, r.source_id)
        filter (where r.source_table = 'private_notes'), '[]'::jsonb) as emotions,
      jsonb_agg(jsonb_build_object('table', r.source_table, 'id', r.source_id,
        'revision', r.revision, 'authorization', r.authorization)
        order by r.origin_at, r.source_table, r.source_id) as refs
    from (
      select q.*,case when q.source_table='personal_items' then
        jsonb_build_object('id',p.id,'kind',p.kind,'content',p.content,'created_at',p.created_at,'revision',q.revision)
        else jsonb_build_object('id',n.id,'mood',n.mood,'content',n.content,'created_at',n.created_at,'revision',q.revision)
        end as record
      from (select * from authorized_records where user_id=u.user_id
        order by origin_at,source_table,source_id limit 15) q
      left join public.personal_items p on q.source_table='personal_items' and p.id=q.source_id
      left join public.private_notes n on q.source_table='private_notes' and n.id=q.source_id
    ) r
  ) batch
  cross join lateral (
    select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version, 'content', m.content,
             'type', m.memory_type, 'state', m.confirmation_state) order by m.updated_at desc, m.id), '[]'::jsonb) as memories,
           coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version)
             order by m.updated_at desc, m.id), '[]'::jsonb) as refs
    from (
      select * from private.memory_units m where m.owner_id = u.user_id and m.scope_type = 'personal'
        and m.confirmation_state in ('confirmed','candidate') and m.lifecycle_state = 'active'
        and private.memory_unit_valid(m.id)
      order by updated_at desc, id limit 25
    ) m
  ) existing;
$$;

create function public.worker_due() returns jsonb language sql stable security definer set search_path='' as $$
 select jsonb_build_object(
  'vectors',exists(select from private.vector_changes where available_at<=now()),
  'deletion',exists(select from public.deletion_requests where scheduled_at<=now()),
  'extract',exists(select from private.memory_outbox where event_type='upsert' and p3_kind='extract'
   and authorization_snapshot->>'scope_type'='shared' and ((status='pending' and attempts<3 and retry_at<=now()) or (status='running' and lease_until<=now()))),
  'recap',exists(select from public.ai_permissions where enabled and auto_enabled and next_run_at<=now())
   or exists(select from public.review_jobs where (status='pending' and retry_at<=now()) or (status='running' and lease_until<=now())),
  'advice',exists(select from private.advice_runtime cfg
   where (now() at time zone 'Asia/Shanghai')::time >= make_time(cfg.window_hour,0,0)
   and (now() at time zone 'Asia/Shanghai')::time - make_time(cfg.window_hour,0,0)<make_interval(mins=>cfg.window_minutes))
   and (exists(select from private.advice_source_events where processed_at is null and attempts<3 and retry_at<=now() and event_type='upsert')
    or exists(select from private.advice_jobs where status='running' and lease_until<=now()))
 );
$$;
revoke all on function public.worker_due() from public,anon,authenticated;
grant execute on function public.worker_due() to service_role;
notify pgrst,'reload schema';
commit;
