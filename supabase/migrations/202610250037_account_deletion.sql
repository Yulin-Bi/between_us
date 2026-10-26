-- P0-05（A' 方案）：删除私人数据并注销（7 天宽限 + 匿名化注销）。
-- 产品语义（用户确认）：
--   1) 申请后进入 7 天宽限期，期间不主动推送、不分析该用户的任何内容，且完全可逆（撤回即恢复）；
--   2) 宽限期结束未撤回：删除其全部私人数据（含建议两表）、退出所有空间（仅剩其本人的
--      单人空间整体删除，多方空间中他人的数据一律保留）、协商按既有 erase 语义取消未达成项、
--      显示名改为「已注销用户」；
--   3) 账号匿名化 + 封禁（Auth Admin API，由 worker 执行），不删 auth.users 行，
--      共享物件（created_by / 卡片收发）的外键因此无需任何重指派。
begin;

create table public.deletion_requests (
  user_id uuid primary key references auth.users on delete cascade,
  requested_at timestamptz not null default now(),
  scheduled_at timestamptz not null default now() + interval '7 days'
);
alter table public.deletion_requests enable row level security;
revoke all on public.deletion_requests from anon, authenticated;
-- request_account_deletion 使用 on conflict do update，需要 update 权限。
grant select, insert, update, delete on public.deletion_requests to authenticated;
create policy deletion_request_own on public.deletion_requests
  for all to authenticated
  using(user_id = auth.uid())
  with check(user_id = auth.uid());

-- 申请注销：重复申请重置 7 天窗口。
create or replace function public.request_account_deletion() returns timestamptz
language sql security invoker set search_path='' as $$
  insert into public.deletion_requests(user_id) values (auth.uid())
  on conflict (user_id) do update set requested_at = now(), scheduled_at = now() + interval '7 days'
  returning scheduled_at;
$$;
revoke all on function public.request_account_deletion() from public,anon;
grant execute on function public.request_account_deletion() to authenticated;

-- 撤回注销：删除请求行即恢复一切（宽限期内未改动任何授权数据）。
create or replace function public.withdraw_account_deletion() returns void
language sql security invoker set search_path='' as $$
  delete from public.deletion_requests where user_id = auth.uid();
$$;
revoke all on function public.withdraw_account_deletion() from public,anon;
grant execute on function public.withdraw_account_deletion() to authenticated;

-- 静默 1/3：建议分析资格排除宽限期用户。
create or replace function public.pending_advice_sources(p_limit integer default 2)
returns table(relationship_id uuid, source_user_id uuid, last_analyzed_at timestamptz)
language sql security definer set search_path='' stable as $$
  select m.relationship_id, m.user_id, s.last_analyzed_at
  from public.relationship_members m
  left join public.relationship_advice_settings s
    on s.relationship_id = m.relationship_id and s.owner_id = m.user_id
  where coalesce(s.enabled, true)
    and (s.last_analyzed_at is null or s.last_analyzed_at < now() - interval '24 hours')
    and exists(select 1 from public.relationship_members m2
               where m2.relationship_id = m.relationship_id and m2.user_id <> m.user_id)
    and exists(select 1 from public.private_notes n
               where n.relationship_id = m.relationship_id
                 and n.owner_id = m.user_id
                 and n.created_at > coalesce(s.last_analyzed_at, now() - interval '24 hours'))
    and not exists(select 1 from public.deletion_requests d where d.user_id = m.user_id)
  order by coalesce(s.last_analyzed_at, timestamptz '-infinity')
  limit greatest(coalesce(p_limit, 2), 0);
$$;
revoke all on function public.pending_advice_sources(integer) from public,anon,authenticated;
grant execute on function public.pending_advice_sources(integer) to service_role;

-- 静默 2/3：发布核验拒绝宽限期用户（作为来源或接收方均拒绝）。
create or replace function public.publish_relationship_advice(
  p_source uuid, p_relationship uuid, p_target uuid,
  p_title text, p_body text, p_since timestamptz
) returns boolean
language plpgsql security definer set search_path='' as $$
begin
  if length(btrim(p_title)) not between 1 and 40
     or length(btrim(p_body)) not between 1 and 500 then
    raise exception 'INVALID_ADVICE';
  end if;
  if exists(select 1 from public.deletion_requests where user_id in (p_source, p_target)) then
    return false;
  end if;
  if not exists(select 1 from public.relationship_members m
                 where m.relationship_id = p_relationship and m.user_id = p_source)
     or not exists(select 1 from public.relationship_members m
                   where m.relationship_id = p_relationship and m.user_id = p_target) then
    return false;
  end if;
  if not coalesce((select s.enabled from public.relationship_advice_settings s
                   where s.relationship_id = p_relationship and s.owner_id = p_source), true) then
    return false;
  end if;
  if not exists(select 1 from public.private_notes n
                where n.relationship_id = p_relationship and n.owner_id = p_source
                  and n.created_at > p_since) then
    return false;
  end if;
  insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice)
  values(p_relationship, p_source, p_target, btrim(p_title), btrim(p_body));
  return true;
end $$;
revoke all on function public.publish_relationship_advice(uuid,uuid,uuid,text,text,timestamptz) from public,anon,authenticated;
grant execute on function public.publish_relationship_advice(uuid,uuid,uuid,text,text,timestamptz) to service_role;

-- 静默 3/3：回顾任务——宽限期用户不建新任务、不领取已有任务。
create or replace function public.claim_review_job() returns jsonb language plpgsql security definer set search_path='' as $$
declare p public.ai_permissions; j public.review_jobs; cutoff timestamptz;
begin
  for p in select * from public.ai_permissions
            where enabled and auto_enabled and next_run_at<=now()
              and not exists(select 1 from public.deletion_requests d where d.user_id=ai_permissions.owner_id)
            order by next_run_at for update skip locked limit 20 loop
   cutoff=((now() at time zone 'Asia/Shanghai')::date + time '08:00') at time zone 'Asia/Shanghai';
   if cutoff>now() then cutoff=cutoff-interval '1 day'; end if;
   insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end)
    values(p.owner_id,p.scope,p.version,cutoff-make_interval(days=>p.cadence_days),cutoff) on conflict do nothing;
   update public.ai_permissions set next_run_at=cutoff+make_interval(days=>p.cadence_days) where owner_id=p.owner_id and scope=p.scope;
  end loop;
  update public.review_jobs set status=case when attempts>=3 then 'failed' else 'pending' end,retry_at=now(),lease_token=null,error_code='WORKER_TIMEOUT'
  where status='running' and lease_until<now();
  select * into j from public.review_jobs
   where status='pending' and retry_at<=now()
     and not exists(select 1 from public.deletion_requests d where d.user_id=review_jobs.owner_id)
   order by created_at for update skip locked limit 1;
  if not found then return null; end if;
  update public.review_jobs set status='running',attempts=attempts+1,lease_token=gen_random_uuid(),lease_until=now()+interval '5 minutes' where id=j.id returning * into j;
  return jsonb_build_object('id',j.id,'token',j.lease_token);
end $$;
revoke all on function public.claim_review_job() from public,anon,authenticated;
grant execute on function public.claim_review_job() to service_role;

-- 到期执行：删除全部本人数据；他人数据一律不动。不删 deletion_requests 行
--（由 worker 在匿名化封禁成功后调用 complete_account_deletion 收尾，保证可重试）。
create or replace function public.execute_account_deletion(p_user uuid) returns void
language plpgsql security definer set search_path='' as $$
begin
  -- 参与且未达成的协商取消（已达成的保留为共享记录）；提案作废；贡献先撤回。
  update public.negotiations set status='CANCELLED',current_version=current_version+1,generation_id=null
   where status<>'AGREED'
     and id in (select negotiation_id from public.negotiation_contributions where user_id=p_user);
  update public.proposals set status='invalidated'
   where negotiation_id in (select negotiation_id from public.negotiation_contributions where user_id=p_user)
     and negotiation_id in (select id from public.negotiations where status='CANCELLED');
  update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now()
   where user_id=p_user and revoked_at is null;

  -- 本人私人数据（对齐 erase_private_data 并补齐建议两表与回复）。
  delete from public.negotiation_contributions where user_id=p_user;
  delete from public.private_notes where owner_id=p_user;
  delete from public.agent_messages where owner_id=p_user;
  delete from public.agent_threads where owner_id=p_user;
  delete from public.personal_items where owner_id=p_user;
  delete from public.private_insights where owner_id=p_user;
  delete from public.review_jobs where owner_id=p_user;
  delete from public.personal_reviews where owner_id=p_user;
  delete from public.ai_permissions where owner_id=p_user;
  delete from public.relationship_advice_settings where owner_id=p_user;
  delete from public.relationship_advice where source_user_id=p_user or target_user_id=p_user;
  delete from public.wish_card_replies where author_id=p_user;

  -- 退出所有空间；仅剩本人的空间（原单人空间）整体删除；多方空间与他人数据保留。
  delete from public.relationship_members where user_id=p_user;
  delete from public.relationships r
   where not exists(select 1 from public.relationship_members m where m.relationship_id=r.id);

  -- 匿名化：保留 profiles 行以维持对方界面的显示回退。
  update public.profiles set display_name='已注销用户' where id=p_user;
end $$;
revoke all on function public.execute_account_deletion(uuid) from public,anon,authenticated;
grant execute on function public.execute_account_deletion(uuid) to service_role;

-- 收尾：匿名化封禁成功后移除请求行（幂等）。
create or replace function public.complete_account_deletion(p_user uuid) returns void
language sql security definer set search_path='' as $$
  delete from public.deletion_requests where user_id=p_user;
$$;
revoke all on function public.complete_account_deletion(uuid) from public,anon,authenticated;
grant execute on function public.complete_account_deletion(uuid) to service_role;

commit;
