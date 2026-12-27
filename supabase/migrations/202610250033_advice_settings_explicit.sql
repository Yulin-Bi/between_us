-- P0-02 修复（doc/PROJECT_REVIEW_2026-10-25.md）：关系建议设置的三层一致性。
-- 语义决定（用户确认）：
--   1) 无设置记录 = 默认开启（UI 与 worker 采用同一解释）；
--   2) 每个 (空间, 成员) 每天最多分析一次（last_analyzed_at 水位）；
--   3) 仅当情绪空间自上次分析（首次为 24 小时内）有新记录、且空间有另一名成员时才分析；
--   4) LLM 只有判断情绪不好才返回建议，否则为空（提示词层已实现，见 llm.ts）。
begin;

-- set_advice_settings：为每个提交的空间写入明确的 true/false（此前只写 true，
-- “关闭”无法持久化）；upsert 保留 last_analyzed_at 水位；仅清理不在本次提交中的空间行。
create or replace function private.set_advice_settings(p_owner uuid, items jsonb) returns void
language plpgsql security definer set search_path='' as $$
begin
  if auth.uid() is not null and auth.uid() <> p_owner then raise exception 'FORBIDDEN'; end if;
  delete from public.relationship_advice_settings s
   where s.owner_id = p_owner
     and not exists(select 1 from jsonb_array_elements(items) item
                    where (item->>'relationshipId')::uuid = s.relationship_id);
  insert into public.relationship_advice_settings(relationship_id, owner_id, enabled)
  select (item->>'relationshipId')::uuid, p_owner, coalesce((item->>'enabled')::boolean, true)
  from jsonb_array_elements(items) as item
  where exists(select 1 from public.relationship_members m
               where m.relationship_id = (item->>'relationshipId')::uuid
                 and m.user_id = p_owner)
  on conflict (relationship_id, owner_id)
    do update set enabled = excluded.enabled, updated_at = now();
end $$;
revoke all on function private.set_advice_settings(uuid,jsonb) from public,anon;
grant execute on function private.set_advice_settings(uuid,jsonb) to authenticated, service_role;

-- pending_advice_sources：worker 的每日分析资格查询。
-- 无设置记录 = 默认开启；24 小时水位；要求情绪空间有新记录且存在另一名成员。
-- 仅供 service_role（review-worker）调用。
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
  order by coalesce(s.last_analyzed_at, timestamptz '-infinity')
  limit greatest(coalesce(p_limit, 2), 0);
$$;
revoke all on function public.pending_advice_sources(integer) from public,anon,authenticated;
grant execute on function public.pending_advice_sources(integer) to service_role;

commit;
