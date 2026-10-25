-- 建议加 accepted 列：用户点「加入建议」后才出现在空间建议 tab。
begin;
alter table public.relationship_advice
  add column if not exists accepted boolean not null default false;

create or replace function public.accept_advice(advice_id uuid) returns void
language sql security invoker set search_path='' as $$
  update public.relationship_advice
  set accepted = true, is_read = true
  where id = advice_id and target_user_id = auth.uid();
$$;
revoke all on function public.accept_advice(uuid) from public, anon;
grant execute on function public.accept_advice(uuid) to authenticated;
commit;
