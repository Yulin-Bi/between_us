-- 修复：advice 表缺 UPDATE 权限，accept/markRead 被 RLS 静默拒绝。
begin;
grant update on public.relationship_advice to authenticated;
create policy advice_update on public.relationship_advice
  for update to authenticated
  using(target_user_id = auth.uid());
commit;
