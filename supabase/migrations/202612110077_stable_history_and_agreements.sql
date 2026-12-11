create index agent_messages_thread_cursor
  on public.agent_messages(thread_id, created_at desc, id desc);

create index shared_tasks_relationship_cursor
  on public.shared_tasks(relationship_id, created_at desc, id desc);
create index lightweight_agreements_relationship_cursor
  on public.lightweight_agreements(relationship_id, created_at desc, id desc);
create index agreed_negotiations_relationship_cursor
  on public.negotiations(relationship_id, created_at desc, id desc) where status = 'AGREED';

create function public.list_relationship_agreements(
  p_relationship uuid,
  p_filter text default 'ongoing',
  p_before_at timestamptz default null,
  p_before_origin text default null,
  p_before_id uuid default null,
  p_limit integer default 31
) returns jsonb
language sql stable security invoker set search_path = '' as $$
  with agreements as not materialized (
    select t.id, t.title, 'decision'::text as origin, t.created_at,
      t.status = 'done' as done, t.status = 'done' as mine, null::boolean as peer,
      null::uuid as card_id, null::uuid as negotiation_id
    from public.shared_tasks t where t.relationship_id = p_relationship
    union all
    select a.id, a.title, 'card', a.created_at, a.sender_done and a.recipient_done,
      case when c.sender_id = auth.uid() then a.sender_done when c.recipient_id = auth.uid() then a.recipient_done end,
      case when c.sender_id = auth.uid() then a.recipient_done when c.recipient_id = auth.uid() then a.sender_done end,
      a.card_id, null::uuid
    from public.lightweight_agreements a
    left join public.relationship_wish_cards c on c.id = a.card_id and c.relationship_id = a.relationship_id
    where a.relationship_id = p_relationship
    union all
    select n.id, '完成了关于「' || n.topic || '」的协商', 'negotiation', n.created_at,
      true, null::boolean, null::boolean, null::uuid, n.id
    from public.negotiations n where n.relationship_id = p_relationship and n.status = 'AGREED'
  ), page as (
    select * from agreements
    where (p_filter = 'all' or (p_filter = 'done' and done) or (p_filter = 'ongoing' and not done))
      and (p_before_at is null or (created_at, origin, id) < (p_before_at, p_before_origin, p_before_id))
    order by created_at desc, origin desc, id desc
    limit greatest(1, least(coalesce(p_limit, 31), 101))
  )
  select jsonb_build_object(
    'items', coalesce((select jsonb_agg(to_jsonb(page) order by created_at desc, origin desc, id desc) from page), '[]'::jsonb),
    'counts', case when p_before_at is null then (
      select jsonb_build_object('ongoing', count(*) filter (where not done), 'done', count(*) filter (where done)) from agreements
    ) end
  );
$$;

revoke all on function public.list_relationship_agreements(uuid,text,timestamptz,text,uuid,integer) from public, anon;
grant execute on function public.list_relationship_agreements(uuid,text,timestamptz,text,uuid,integer) to authenticated;
