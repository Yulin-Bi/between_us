-- 私人助手：会话概览与删除
-- 只给本人返回/删除本人的 thread；不开放 agent_threads 的直接 delete 权限。
create index if not exists agent_threads_owner_space_created_idx
  on public.agent_threads(owner_id, relationship_id, created_at desc);

create or replace function public.chat_threads_overview(p_relationship uuid)
returns table(
  thread_id uuid,
  created_at timestamptz,
  message_count bigint,
  title text,
  last_message text
)
language sql
stable
security definer
set search_path = ''
as $$
  select
    t.id as thread_id,
    t.created_at,
    count(m.id) as message_count,
    left((array_agg(m.content order by m.created_at asc) filter (where m.role = 'user'))[1], 80) as title,
    left((array_agg(m.content order by m.created_at desc))[1], 80) as last_message
  from public.agent_threads t
  left join public.agent_messages m
    on m.thread_id = t.id
   and m.owner_id = t.owner_id
   and m.relationship_id = t.relationship_id
  where t.owner_id = auth.uid()
    and t.relationship_id = p_relationship
    and exists (
      select 1
      from public.relationship_members rm
      where rm.user_id = auth.uid()
        and rm.relationship_id = p_relationship
    )
  group by t.id, t.created_at
  order by t.created_at desc
  limit 30;
$$;
revoke all on function public.chat_threads_overview(uuid) from public, anon;
grant execute on function public.chat_threads_overview(uuid) to authenticated;

create or replace function public.delete_chat_thread(p_relationship uuid, p_thread uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  if not exists (
    select 1
    from public.relationship_members rm
    where rm.user_id = auth.uid()
      and rm.relationship_id = p_relationship
  ) then
    raise exception 'FORBIDDEN';
  end if;
  delete from public.agent_threads
  where id = p_thread
    and relationship_id = p_relationship
    and owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed > 0;
end;
$$;
revoke all on function public.delete_chat_thread(uuid, uuid) from public, anon;
grant execute on function public.delete_chat_thread(uuid, uuid) to authenticated;

create or replace function public.delete_all_chat_threads(p_relationship uuid)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  if not exists (
    select 1
    from public.relationship_members rm
    where rm.user_id = auth.uid()
      and rm.relationship_id = p_relationship
  ) then
    raise exception 'FORBIDDEN';
  end if;
  delete from public.agent_threads
  where relationship_id = p_relationship
    and owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed;
end;
$$;
revoke all on function public.delete_all_chat_threads(uuid) from public, anon;
grant execute on function public.delete_all_chat_threads(uuid) to authenticated;
