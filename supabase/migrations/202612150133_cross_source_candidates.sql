-- Limit validation work to the requested page without changing eligibility,
-- source authorization, history order, or the continuation checkpoint.
begin;
set local lock_timeout = '5s';

create or replace function public.list_cross_source_candidates(
  p_hours integer default 72, p_limit integer default 15, p_min_items integer default 3,
  p_min_chars integer default 60, p_max_pending_candidates integer default 6
) returns jsonb language sql stable security definer set search_path='' as $$
  with grouped as materialized (
    select q.owner_id,q.relationship_id, count(*) n,sum(q.chars) chars,
           min(q.queued_at) oldest, bool_or(q.continuation) continuation
    from private.portrait_changes q
    where q.relationship_id is null or exists(
      select from public.relationship_members rm join public.relationships r on r.id=rm.relationship_id
      where rm.relationship_id=q.relationship_id and rm.user_id=q.owner_id and r.status='active')
    group by q.owner_id,q.relationship_id
  ), choice as (
    select distinct on (g.owner_id) g.owner_id,g.relationship_id,
           w.last_memory_consolidated_at,w.last_memory_source_at,
           w.last_memory_source_table,w.last_memory_source_id,
           least(g.oldest,m.oldest) oldest
    from grouped g left join grouped m on m.owner_id=g.owner_id
      and g.relationship_id is not null and m.relationship_id is null
    left join private.user_worker_state w on w.user_id=g.owner_id
    where (w.memory_retry_at is null or w.memory_retry_at<=now())
      and not exists(select from public.deletion_requests d where d.user_id=g.owner_id)
      and (g.continuation or m.continuation or (
        (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at<=now()-
          make_interval(hours=>least(greatest(coalesce(p_hours,72),1),720)))
        and g.n+coalesce(m.n,0)>=least(greatest(coalesce(p_min_items,3),1),50)
        and g.chars+coalesce(m.chars,0)>=least(greatest(coalesce(p_min_chars,60),0),5000)
      ))
    order by g.owner_id,g.continuation desc,g.oldest,g.relationship_id nulls first
  ), ordered as (
    -- Sort the cheap owner metadata before checking the pending cap. OFFSET 0
    -- keeps the correlated validity checks above this sort. Do not put the
    -- page limit here: a capped owner must yield their place to the next one.
    select * from choice
    order by last_memory_consolidated_at asc nulls first,oldest,owner_id
    offset 0
  ), activity as materialized (
    select * from ordered c
    where (select count(*) from (select 1 from private.memory_units m
           where m.owner_id=c.owner_id and m.scope_type='personal' and m.content is not null
             and m.confirmation_state='candidate' and m.lifecycle_state='active'
             and private.memory_unit_valid(m.id)
           limit least(greatest(coalesce(p_max_pending_candidates,6),1),50)) capped)
           < least(greatest(coalesce(p_max_pending_candidates,6),1),50)
    order by last_memory_consolidated_at asc nulls first,oldest,owner_id
    limit least(greatest(coalesce(p_limit,15),1),50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id',u.owner_id,
    'new_item_count',batch.n,'new_total_chars',batch.chars,
    'memos',batch.memos,'emotions',batch.emotions,'chat_messages','[]'::jsonb,
    'source_refs',batch.refs,'existing_memories',existing.memories,'existing_memory_refs',existing.refs,
    'checkpoint',jsonb_build_object(
      'previous_at',u.last_memory_source_at,'previous_table',u.last_memory_source_table,
      'previous_id',u.last_memory_source_id,'has_more',batch.n>15,
      'pending_through',case when batch.n>15 then batch.through end,
      'scope',batch.scope_id,'pending_scope',u.relationship_id,
      'inputs_hash',md5(jsonb_build_array(batch.refs,existing.refs,batch.scope_id,u.relationship_id,
        batch.n>15,case when batch.n>15 then extract(epoch from batch.through) end)::text)
    )
  ) order by u.last_memory_consolidated_at asc nulls first,u.oldest,u.owner_id),'[]')
  from activity u
  cross join lateral (
    with authorized as materialized (
      select q.*,private.memory_source_authorization(q.source_table,q.source_id) as auth
      from private.portrait_changes q
      where q.owner_id=u.owner_id and (q.relationship_id is null or q.relationship_id=u.relationship_id)
    ), ranked as (
      select a.*,count(*) over () n,sum(a.chars) over () total,
        max(a.queued_at) over () through,bool_or(a.continuation) over () carry
      from authorized a where a.auth is not null
      order by a.continuation desc,a.origin_at,a.source_table,a.source_id limit 15
    )
    select max(q.n) n,max(q.total) chars,max(q.through) through,
      (array_agg(q.relationship_id) filter(where q.relationship_id is not null))[1] scope_id,
      coalesce(jsonb_agg(jsonb_build_object('id',p.id,'kind',p.kind,'content',p.content,
        'created_at',p.created_at,'revision',q.revision) order by q.origin_at,q.source_id)
        filter(where p.id is not null),'[]') memos,
      coalesce(jsonb_agg(jsonb_build_object('id',n.id,'mood',n.mood,'content',n.content,
        'created_at',n.created_at,'revision',q.revision) order by q.origin_at,q.source_id)
        filter(where n.id is not null),'[]') emotions,
      jsonb_agg(jsonb_build_object('table',q.source_table,'id',q.source_id,
        'revision',q.revision,'authorization',q.auth,'ticket',q.ticket)
        order by q.origin_at,q.source_table,q.source_id) refs
    from ranked q
    left join public.personal_items p on q.source_table='personal_items' and p.id=q.source_id
    left join public.private_notes n on q.source_table='private_notes' and n.id=q.source_id
    having bool_or(q.carry) or (max(q.n)>=least(greatest(coalesce(p_min_items,3),1),50)
        and max(q.total)>=least(greatest(coalesce(p_min_chars,60),0),5000))
  ) batch
  cross join lateral (
    select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'content',m.content,
              'type',m.memory_type,'state',m.confirmation_state) order by m.updated_at desc,m.id),'[]') memories,
           coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)
              order by m.updated_at desc,m.id),'[]') refs
    from (
      -- Check the history in display order. The sort barrier avoids walking
      -- the full comparison graph for entries beyond the first 25 valid ones.
      select m.* from (
        select id,version,content,memory_type,confirmation_state,updated_at
        from private.memory_units
        where owner_id=u.owner_id and scope_type='personal'
          and content is not null and confirmation_state in ('confirmed','candidate') and lifecycle_state='active'
          and (relationship_id is null or relationship_id=batch.scope_id)
        order by updated_at desc,id
        offset 0
      ) m
      where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
      order by m.updated_at desc,m.id limit 25
    ) m
  ) existing;
$$;

commit;
