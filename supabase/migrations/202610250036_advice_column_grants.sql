-- P0-04 修复：收窄建议表的客户端更新权限到必要列。
-- 此前（032）授予了整表 UPDATE，接收方可改写 title/advice 等正文字段，
-- AI 建议的内容完整性失去保证。
-- 现在只允许更新 is_read / accepted 两列；正文、来源、所属关系、接收人不可由客户端修改。
-- accept_advice / mark_advice_read 两个 invoker RPC 只 SET 这两列，继续可用。
begin;

revoke update on public.relationship_advice from authenticated;
grant update (is_read, accepted) on public.relationship_advice to authenticated;

drop policy if exists advice_update on public.relationship_advice;
create policy advice_update on public.relationship_advice
  for update to authenticated
  using(target_user_id = auth.uid())
  with check(target_user_id = auth.uid());

commit;
