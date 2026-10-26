-- P0-03（部分）：堵住 LLM 生成期间（最长 45 秒）的授权/删除/退出竞态。
-- publish_relationship_advice：写入前的最后核验与插入在同一事务完成。
-- 核验失败返回 false（不写入）：双方成员资格、建议开关（实时读，无记录=开启）、
-- 窗口内来源记录仍存在。内容长度非法直接抛错（zod 已前置校验，此处兜底）。
-- 仅供 service_role（review-worker）调用。
begin;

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

commit;
