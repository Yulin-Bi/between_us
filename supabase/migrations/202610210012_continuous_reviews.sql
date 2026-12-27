-- Preserve legacy long content; enforce the new limit only on new/changed text.
begin;
create function private.enforce_record_length() returns trigger language plpgsql set search_path='' as $$
begin
 if TG_OP='UPDATE' then
   if new.content is not distinct from old.content then return new; end if;
 end if;
 if char_length(btrim(new.content))>520 then raise exception 'RECORD_TOO_LONG: maximum 520 characters' using errcode='23514'; end if;
 return new;
end $$;
revoke all on function private.enforce_record_length() from public,anon,authenticated;
create trigger record_length before insert or update of content on public.personal_items for each row execute function private.enforce_record_length();
create trigger record_length before insert or update of content on public.private_notes for each row execute function private.enforce_record_length();
alter table public.personal_reviews drop constraint personal_reviews_source_count_check;
alter table public.personal_reviews add constraint personal_reviews_source_count_check check(source_count>=1);
create or replace function public.review_job_context(jid uuid,token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.review_jobs; p public.ai_permissions; records jsonb; rids uuid[]; used private.ai_usage; since_at timestamptz; previous public.personal_reviews;
begin
 select * into j from public.review_jobs where id=jid;
 select * into p from public.ai_permissions where owner_id=j.owner_id and scope=j.scope for update;
 if not found or not p.enabled or not p.auto_enabled or p.version<>j.permission_version then raise exception 'FORBIDDEN'; end if;
 select * into j from public.review_jobs where id=jid and lease_token=token and status='running' and lease_until>now() for update;
 if not found then raise exception 'CONFLICT'; end if;
 select coalesce(max(period_end),j.period_start) into since_at from public.review_jobs where owner_id=j.owner_id and scope=j.scope and status in ('done','skipped') and period_end<=j.period_start;
 if j.scope='memo' then
  select jsonb_agg(jsonb_build_object('kind',x.kind,'content',x.content,'due_at',x.due_at,'completed',x.completed_at is not null)) into records
  from (select * from public.personal_items where owner_id=j.owner_id and updated_at>=since_at and updated_at<j.period_end order by updated_at,id) x;
  rids='{}';
 else
  select jsonb_agg(jsonb_build_object('content',x.content,'mood',x.mood,'space',x.relationship_id)),array_agg(distinct x.relationship_id) into records,rids
  from (select n.* from public.private_notes n join public.relationships r on r.id=n.relationship_id and r.status='active'
    where n.owner_id=j.owner_id and n.updated_at>=since_at and n.updated_at<j.period_end and exists(select 1 from public.relationship_members m where m.relationship_id=r.id and m.user_id=j.owner_id)
    order by n.updated_at,n.id) x;
 end if;
 select * into previous from public.personal_reviews r
 where r.owner_id=j.owner_id and r.scope=j.scope and r.period_end<=j.period_start
 and not exists(select 1 from unnest(r.relationship_ids) rid where not exists(
   select 1 from public.relationships rel join public.relationship_members m on m.relationship_id=rel.id
   where rel.id=rid and rel.status='active' and m.user_id=j.owner_id))
 order by r.period_end desc,r.created_at desc,r.id desc limit 1;
 if previous.id is not null then
   select array_agg(distinct rid) into rids from unnest(coalesce(rids,'{}') || previous.relationship_ids) rid;
 end if;
 if records is not null then
  insert into private.ai_usage(user_id,calls,last_call) values(j.owner_id,0,now()-interval '1 minute') on conflict do nothing;
  select * into used from private.ai_usage where user_id=j.owner_id and day=current_date for update;
  if used.calls>=30 then raise exception 'RATE_LIMITED'; end if;
  update private.ai_usage set calls=calls+1,last_call=now() where user_id=j.owner_id and day=current_date;
 end if;
 return jsonb_build_object('previous_review',case when previous.id is null then null else jsonb_build_object('title',previous.title,'summary',previous.summary,'advice',previous.advice,'period_end',previous.period_end) end,'scope',j.scope,'records',coalesce(records,'[]'),'relationship_ids',coalesce(rids,'{}'),'period_start',since_at,'period_end',j.period_end);
end $$;


commit;
