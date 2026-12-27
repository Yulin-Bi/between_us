-- Prioritize the most recently active consented users in `list_cross_source_candidates`
-- so newly created memos/notes/chats are never starved behind older users when batching.
begin;

create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  v_since_at timestamptz := now() - make_interval(hours => least(greatest(coalesce(p_hours, 72), 1), 720));
  max_users integer := least(greatest(coalesce(p_limit, 15), 1), 50);
  out_json jsonb;
begin
  with eligible_users as (
    select
      c.owner_id as user_id,
      greatest(
        coalesce((select max(p.created_at) from public.personal_items p where p.owner_id = c.owner_id and p.created_at >= v_since_at), '-infinity'::timestamptz),
        coalesce((select max(n.created_at) from public.private_notes n where n.owner_id = c.owner_id and n.created_at >= v_since_at), '-infinity'::timestamptz),
        coalesce((
          select max(a.created_at) from public.agent_messages a
          where a.owner_id = c.owner_id
            and a.role = 'user'
            and a.created_at >= v_since_at
            and private.context_allowed('agent_message', a.id, a.owner_id, 'personal_chat') is true
        ), '-infinity'::timestamptz)
      ) as last_activity_at
    from private.memory_consents c
    where c.purpose = 'profile_memory'
      and c.relationship_id is null
      and c.enabled is true
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
  ),
  ranked_users as (
    select user_id
    from eligible_users
    where last_activity_at > '-infinity'::timestamptz
    group by user_id
    order by max(last_activity_at) desc
    limit max_users
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'user_id', u.user_id,
        'memos', coalesce((
          select jsonb_agg(jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content, 'created_at', p.created_at) order by p.created_at desc)
          from (
            select id, kind, content, created_at
            from public.personal_items
            where owner_id = u.user_id and created_at >= v_since_at
            order by created_at desc
            limit 15
          ) p
        ), '[]'::jsonb),
        'emotions', coalesce((
          select jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content, 'created_at', n.created_at) order by n.created_at desc)
          from (
            select id, mood, content, created_at
            from public.private_notes
            where owner_id = u.user_id and created_at >= v_since_at
            order by created_at desc
            limit 15
          ) n
        ), '[]'::jsonb),
        'chat_messages', coalesce((
          select jsonb_agg(jsonb_build_object('role', a.role, 'content', a.content, 'created_at', a.created_at) order by a.created_at desc)
          from (
            select role, content, created_at
            from public.agent_messages
            where owner_id = u.user_id
              and role = 'user'
              and created_at >= v_since_at
              and private.context_allowed('agent_message', id, owner_id, 'personal_chat') is true
            order by created_at desc
            limit 15
          ) a
        ), '[]'::jsonb),
        'existing_memories', coalesce((
          select jsonb_agg(jsonb_build_object('id', m.id, 'content', m.content, 'type', m.memory_type, 'state', m.confirmation_state) order by m.updated_at desc)
          from (
            select id, content, memory_type, confirmation_state, updated_at
            from private.memory_units
            where scope_type = 'personal'
              and owner_id = u.user_id
              and confirmation_state in ('confirmed', 'candidate')
              and lifecycle_state = 'active'
              and private.memory_unit_valid(id) is true
            order by updated_at desc
            limit 25
          ) m
        ), '[]'::jsonb)
      )
    ),
    '[]'::jsonb
  )
  into out_json
  from ranked_users u;

  return out_json;
end $$;

revoke all on function public.list_cross_source_candidates(integer, integer) from public, anon, authenticated;
grant execute on function public.list_cross_source_candidates(integer, integer) to service_role;

commit;
