-- Automatic processing is a new opt-in, never inferred from the earlier manual consent.
alter table public.ai_permissions add column auto_enabled boolean not null default false;
alter table public.ai_permissions add column cadence_days integer not null default 3 check(cadence_days in (1,3,7));
alter table public.ai_permissions add column next_run_at timestamptz;

create table public.review_jobs (
 id uuid primary key default gen_random_uuid(),
 owner_id uuid not null references auth.users on delete cascade,
 scope text not null check(scope in ('memo','emotion')),
 permission_version integer not null,
 period_start timestamptz not null,
 period_end timestamptz not null,
 status text not null default 'pending' check(status in ('pending','running','done','skipped','failed','cancelled')),
 attempts integer not null default 0,
 lease_token uuid,
 lease_until timestamptz,
 retry_at timestamptz not null default now(),
 error_code text,
 created_at timestamptz not null default now(),
 unique(owner_id,scope,period_end),
 check(period_start<period_end)
);
alter table public.review_jobs enable row level security;
grant select on public.review_jobs to authenticated;
create policy review_jobs_read on public.review_jobs for select to authenticated using(owner_id=auth.uid());
create index review_jobs_queue on public.review_jobs(status,retry_at);

create table public.personal_reviews (
 id uuid primary key default gen_random_uuid(),
 job_id uuid not null unique references public.review_jobs on delete cascade,
 owner_id uuid not null references auth.users on delete cascade,
 scope text not null check(scope in ('memo','emotion')),
 title text not null check(length(title) between 1 and 40),
 summary text not null check(length(summary) between 1 and 1800),
 advice text not null check(length(advice) between 1 and 180),
 source_count integer not null check(source_count between 1 and 20),
 relationship_ids uuid[] not null default '{}',
 period_start timestamptz not null,
 period_end timestamptz not null,
 created_at timestamptz not null default now()
);
alter table public.personal_reviews enable row level security;
grant select,delete on public.personal_reviews to authenticated;
create policy personal_reviews_read on public.personal_reviews for select to authenticated using(
 owner_id=auth.uid() and exists(select 1 from public.ai_permissions p where p.owner_id=auth.uid() and p.scope=personal_reviews.scope and p.enabled)
 and not exists(select 1 from unnest(relationship_ids) rid where not private.is_member(rid))
);
create policy personal_reviews_delete on public.personal_reviews for delete to authenticated using(owner_id=auth.uid());
create index personal_reviews_history on public.personal_reviews(owner_id,scope,created_at desc,id desc);

create function private.cancel_review_jobs() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if not new.enabled or not new.auto_enabled or new.version<>old.version then
  update public.review_jobs set status='cancelled',lease_token=null,lease_until=null where owner_id=new.owner_id and scope=new.scope and status in ('pending','running');
 end if;
 if not new.enabled then
  new.auto_enabled=false; new.next_run_at=null;
  delete from public.personal_reviews where owner_id=new.owner_id and scope=new.scope;
 end if;
 return new;
end $$;
create trigger cancel_review_jobs before update on public.ai_permissions for each row execute function private.cancel_review_jobs();
revoke all on function private.cancel_review_jobs() from public,anon,authenticated;

create function public.configure_review(target_scope text,allow_processing boolean,days integer) returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); p public.ai_permissions;
begin
 if uid is null or target_scope is null or target_scope not in ('memo','emotion') or allow_processing is null or days is null or days not in (1,3,7) then raise exception 'FORBIDDEN'; end if;
 insert into public.ai_permissions(owner_id,scope) values(uid,target_scope) on conflict do nothing;
 select * into p from public.ai_permissions where owner_id=uid and scope=target_scope for update;
 if p.enabled=allow_processing and p.auto_enabled=allow_processing and p.cadence_days=days then return; end if;
 update public.ai_permissions set enabled=allow_processing,auto_enabled=allow_processing,cadence_days=days,version=version+1,updated_at=now(),
 next_run_at=case when allow_processing then ((now() at time zone 'Asia/Shanghai')::date + days + time '08:00') at time zone 'Asia/Shanghai' else null end
 where owner_id=uid and scope=target_scope;
 if not allow_processing then delete from public.private_insights where owner_id=uid and scope=target_scope; end if;
end $$;
revoke all on function public.configure_review(text,boolean,integer) from public,anon;
grant execute on function public.configure_review(text,boolean,integer) to authenticated;

-- Each tick claims one bounded job; two workers may run without duplicating a lease.
create function public.claim_review_job() returns jsonb language plpgsql security definer set search_path='' as $$
declare p public.ai_permissions; j public.review_jobs; cutoff timestamptz;
begin
 for p in select * from public.ai_permissions where enabled and auto_enabled and next_run_at<=now() order by next_run_at for update skip locked limit 20 loop
  cutoff=((now() at time zone 'Asia/Shanghai')::date + time '08:00') at time zone 'Asia/Shanghai';
  if cutoff>now() then cutoff=cutoff-interval '1 day'; end if;
  insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end)
   values(p.owner_id,p.scope,p.version,cutoff-make_interval(days=>p.cadence_days),cutoff) on conflict do nothing;
  update public.ai_permissions set next_run_at=cutoff+make_interval(days=>p.cadence_days) where owner_id=p.owner_id and scope=p.scope;
 end loop;
 update public.review_jobs set status=case when attempts>=3 then 'failed' else 'pending' end,retry_at=now(),lease_token=null,error_code='WORKER_TIMEOUT'
 where status='running' and lease_until<now();
 select * into j from public.review_jobs where status='pending' and retry_at<=now() order by created_at for update skip locked limit 1;
 if not found then return null; end if;
 update public.review_jobs set status='running',attempts=attempts+1,lease_token=gen_random_uuid(),lease_until=now()+interval '5 minutes' where id=j.id returning * into j;
 return jsonb_build_object('id',j.id,'token',j.lease_token);
end $$;

create function public.review_job_context(jid uuid,token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.review_jobs; p public.ai_permissions; records jsonb; rids uuid[]; used private.ai_usage; since_at timestamptz;
begin
 select * into j from public.review_jobs where id=jid;
 select * into p from public.ai_permissions where owner_id=j.owner_id and scope=j.scope for update;
 if not found or not p.enabled or not p.auto_enabled or p.version<>j.permission_version then raise exception 'FORBIDDEN'; end if;
 select * into j from public.review_jobs where id=jid and lease_token=token and status='running' and lease_until>now() for update;
 if not found then raise exception 'CONFLICT'; end if;
 select greatest(j.period_start,coalesce(max(period_end),j.period_start)) into since_at from public.review_jobs where owner_id=j.owner_id and scope=j.scope and status in ('done','skipped');
 if j.scope='memo' then
  select jsonb_agg(jsonb_build_object('kind',x.kind,'content',left(x.content,1500),'due_at',x.due_at,'completed',x.completed_at is not null)) into records
  from (select * from public.personal_items where owner_id=j.owner_id and updated_at>=since_at and updated_at<j.period_end order by updated_at desc,id desc limit 20) x;
  rids='{}';
 else
  select jsonb_agg(jsonb_build_object('content',left(x.content,1500),'mood',x.mood)),array_agg(distinct x.relationship_id) into records,rids
  from (select n.* from public.private_notes n join public.relationships r on r.id=n.relationship_id and r.status='active'
    where n.owner_id=j.owner_id and n.updated_at>=since_at and n.updated_at<j.period_end and exists(select 1 from public.relationship_members m where m.relationship_id=r.id and m.user_id=j.owner_id)
    order by n.updated_at desc,n.id desc limit 20) x;
 end if;
 if records is not null then
  insert into private.ai_usage(user_id,calls,last_call) values(j.owner_id,0,now()-interval '1 minute') on conflict do nothing;
  select * into used from private.ai_usage where user_id=j.owner_id and day=current_date for update;
  if used.calls>=30 then raise exception 'RATE_LIMITED'; end if;
  update private.ai_usage set calls=calls+1,last_call=now() where user_id=j.owner_id and day=current_date;
 end if;
 return jsonb_build_object('scope',j.scope,'records',coalesce(records,'[]'),'relationship_ids',coalesce(rids,'{}'),'period_start',j.period_start,'period_end',j.period_end);
end $$;

create function public.finish_review_job(jid uuid,token uuid,result jsonb,item_count integer,rids uuid[]) returns void language plpgsql security definer set search_path='' as $$
declare j public.review_jobs; p public.ai_permissions; rid uuid;
begin
 select * into j from public.review_jobs where id=jid;
 select * into p from public.ai_permissions where owner_id=j.owner_id and scope=j.scope for update;
 if not found or not p.enabled or not p.auto_enabled or p.version<>j.permission_version then raise exception 'FORBIDDEN'; end if;
 select * into j from public.review_jobs where id=jid and lease_token=token and status='running' and lease_until>now() for update;
 if not found then raise exception 'CONFLICT'; end if;
 if result is null then update public.review_jobs set status='skipped',lease_token=null,lease_until=null where id=jid; return; end if;
 foreach rid in array coalesce(rids,'{}') loop
  perform 1 from public.relationships r join public.relationship_members m on m.relationship_id=r.id where r.id=rid and r.status='active' and m.user_id=j.owner_id for update of r;
  if not found then raise exception 'FORBIDDEN'; end if;
 end loop;
 if j.scope='emotion' and cardinality(coalesce(rids,'{}'))=0 then raise exception 'FORBIDDEN'; end if;
 insert into public.personal_reviews(job_id,owner_id,scope,title,summary,advice,source_count,relationship_ids,period_start,period_end)
 values(j.id,j.owner_id,j.scope,result->>'title',result->>'summary',result->>'advice',item_count,coalesce(rids,'{}'),j.period_start,j.period_end);
 update public.review_jobs set status='done',lease_token=null,lease_until=null,error_code=null where id=jid;
end $$;

create function public.fail_review_job(jid uuid,token uuid,code text) returns void language plpgsql security definer set search_path='' as $$
begin
 update public.review_jobs set status=case when attempts>=3 then 'failed' else 'pending' end,retry_at=now()+interval '15 minutes',lease_token=null,lease_until=null,
 error_code=case when code in ('MODEL_UNAVAILABLE','RATE_LIMITED','FORBIDDEN','CONFLICT') then code else 'MODEL_UNAVAILABLE' end
 where id=jid and lease_token=token and status='running';
end $$;
revoke all on function public.claim_review_job() from public,anon,authenticated;
revoke all on function public.review_job_context(uuid,uuid) from public,anon,authenticated;
revoke all on function public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]) from public,anon,authenticated;
revoke all on function public.fail_review_job(uuid,uuid,text) from public,anon,authenticated;
grant execute on function public.claim_review_job(),public.review_job_context(uuid,uuid),public.finish_review_job(uuid,uuid,jsonb,integer,uuid[]),public.fail_review_job(uuid,uuid,text) to service_role;

-- Deletes and edits are reflected in the next eligible window.
create trigger note_review_timestamp before update on public.private_notes for each row execute function private.personal_item_timestamp();

create or replace function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 update public.ai_permissions set enabled=false,version=version+1,updated_at=now() where owner_id=uid;
 for n in select * from public.negotiations where id in(select negotiation_id from public.negotiation_contributions where user_id=uid) order by id for update loop
  if n.status<>'AGREED' then
   update public.negotiations set status='CANCELLED',current_version=current_version+1,generation_id=null where id=n.id;
   update public.proposals set status='invalidated' where negotiation_id=n.id;
   update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now() where negotiation_id=n.id;
  end if;
 end loop;
 delete from public.negotiation_contributions where user_id=uid;
 delete from public.private_notes where owner_id=uid;
 delete from public.agent_threads where owner_id=uid;
 delete from public.personal_items where owner_id=uid;
 delete from public.private_insights where owner_id=uid;
 delete from public.review_jobs where owner_id=uid;

end $$;

