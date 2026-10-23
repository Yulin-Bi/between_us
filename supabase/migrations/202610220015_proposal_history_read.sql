-- 协商成员可回看本协商的全部版本建议（含已作废版本）。
-- 每一版在待定时双方均已可见，事后回看不引入新的信息暴露；非成员仍不可见。
drop policy if exists proposal_read on public.proposals;
create policy proposal_read on public.proposals
  for select to authenticated
  using (private.is_member(relationship_id));
