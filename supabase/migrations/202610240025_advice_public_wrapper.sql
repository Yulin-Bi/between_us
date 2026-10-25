-- 补充：公开包装函数，让前端可以直接保存关系建议设置。
begin;
create or replace function public.set_advice_settings(items jsonb) returns void
language sql security invoker set search_path='' as $$
  select private.set_advice_settings(auth.uid(), items);
$$;
revoke all on function public.set_advice_settings(jsonb) from public, anon;
grant execute on function public.set_advice_settings(jsonb) to authenticated;
commit;
