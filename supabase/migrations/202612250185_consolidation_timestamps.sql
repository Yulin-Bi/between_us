-- Phase 0 fixes:
-- 1) B1: Include `created_at` and `updated_at` on `existing.memories` returned by
--    `public.list_cross_source_candidates` so consolidation can order old vs new facts.
-- 2) B4: Allow `public.extend_chat_recall` to expand global personal memories beyond 32
--    items in standalone solo mode (`p_relationship is null` and `p_request is null`),
--    strictly isolating away any shared or space-scoped memories.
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
    with history as not materialized (
      select id,version,content,memory_type,confirmation_state,created_at,updated_at
      from private.memory_units
      where owner_id=u.owner_id and scope_type='personal'
        and content is not null and confirmation_state in ('confirmed','candidate') and lifecycle_state='active'
        and (relationship_id is null or relationship_id=batch.scope_id)
    ), head as materialized (
      -- Let the existing portrait cursor index stop after the first page.
      select * from history order by updated_at desc,id limit 25
    ), visible as materialized (
      select * from head m where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
    ), recent as materialized (
      -- Fall through to the original ordered validation walk only when a
      -- full page contained invalid entries. Never truncate before refilling.
      select * from visible
      union all
      (select m.* from (select * from history order by updated_at desc,id offset 25) m
       where private.memory_unit_valid(m.id)
         and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
       order by m.updated_at desc,m.id
       limit (case when (select count(*) from head)=25 then 25-(select count(*) from visible) else 0 end))
    ), corrections as materialized (
      -- One short window per authorized item. Never concatenate unrelated
      -- notes to construct a topic or to supply a missing change signal.
      select fragment[1] body,max(item->>'created_at') newest
      from jsonb_array_elements(case when (select count(*) from recent)=25
        then batch.memos||batch.emotions else '[]'::jsonb end) item
      cross join lateral regexp_matches(item->>'content',
        '(.{0,32}(?:不再|再也不|不喜欢|不想|不爱|不喝|不吃|不去|而是|取消|停止|戒掉|改为|改成|改到|改在|换成|换到|变成|变为|更正|调整为|调整到|推迟|提前|减少到|增加到).{0,40})') fragment
      group by fragment[1] order by newest desc,body limit 3
    ), topics as materialized (
      select regexp_replace(body,
        '之前|以前|原来|现在|最近|以后|不再|喜欢|习惯|每天|每周|每月|早上|上午|中午|下午|晚上|调整|改为|改成|变成|改到|换成|更正|还是|开始|已经|一起|自己|真的|一个|这个|第[0-9]+', ' ', 'g') cleaned,
        substring(body from '(喜欢|习惯|偏爱|偏好|喜爱|爱好)') verb,
        case when body ~ '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])' then '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])'
          else '[0-9一二三四五六七八九十百两零]+ *'||
            substring(body from '[0-9一二三四五六七八九十百两零]+ *(次|杯|份|圈|元|块|斤|公里|千米|分钟|小时|毫升|公斤|克)') end unit_pattern
      from corrections
    ), hints as materialized (
      -- Compare topic bigrams and, for a time/quantity correction, the
      -- attribute (not its old value). Only literal characters form patterns.
      select array_agg(distinct term) terms, array_agg(distinct '%'||term||'%') patterns, unit_pattern,verb
      from topics
      cross join lateral generate_series(1,length(cleaned)-1) i
      cross join lateral (select substr(cleaned,i,2) term) t
      where term collate "C" ~ '^[一-龥a-zA-Z]{2}$' and term !~ '[我的你了是在把将不想个]'
      group by cleaned,unit_pattern,verb
    ), scored as (
      select h.id,h.updated_at,max(h.score) score
      from hints c cross join lateral (
        select m.id,m.updated_at,
          -- Prefer “喜欢慢跑” to “慢跑时喜欢穿白鞋” on the same topic.
          (select count(*) + coalesce(bool_or(strpos(split_part(m.content,c.verb,2),t)>0)::int,0)
             from unnest(c.terms) t where strpos(m.content,t)>0) score
        from history m
        where m.confirmation_state='confirmed'
          and m.id not in (select id from recent order by updated_at desc,id limit 22)
          and m.content like any (c.patterns)
          and (c.unit_pattern is null or m.content ~ c.unit_pattern)
        offset 0
      ) h
      where h.score>=case when c.unit_pattern is not null or cardinality(c.terms)=1 then 1 else 2 end
      group by h.id,h.updated_at
    ), compared as materialized (
      -- Sort cheap in-owner hints before tracing the full graph. Only valid,
      -- in-scope results can consume a slot, including on indirect dependencies.
      select m.id from (select * from scored order by score desc,updated_at desc,id offset 0) m
      where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id,u.owner_id,batch.scope_id,'personal_chat')
      order by m.score desc,m.updated_at desc,m.id limit 3
    ), chosen as (
      select id,version,content,memory_type,confirmation_state,created_at,updated_at
      from private.memory_units where id in (select id from compared)
      union all
      (select * from recent where id not in (select id from compared)
       order by updated_at desc,id limit (25-(select count(*) from compared)))
    )
    select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'content',m.content,
              'type',m.memory_type,'state',m.confirmation_state,
              'created_at',m.created_at,'updated_at',m.updated_at) order by m.updated_at desc,m.id),'[]') memories,
           coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)
              order by m.updated_at desc,m.id),'[]') refs
    from chosen m
  ) existing;
$$;

create or replace function public.extend_chat_recall(
  p_owner uuid, p_relationship uuid, p_request uuid, p_token uuid, p_candidates jsonb
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  s private.chat_input_snapshots;
  m private.memory_units;
  prior jsonb;
  additions jsonb := '[]';
  result jsonb := '[]';
  personal_enabled boolean;
  chat_enabled boolean := false;
  shared_enabled boolean;
  seen_personal int := 0;
  seen_shared int := 0;
  kept_personal int := 0;
  kept_shared int := 0;
  body text;
  ref jsonb;
begin
  if p_owner is null or (p_request is null) <> (p_token is null)
    or (p_request is not null and p_relationship is null)
    then raise exception 'FORBIDDEN'; end if;
  if jsonb_typeof(p_candidates) is distinct from 'array' or jsonb_array_length(p_candidates) > 24
    then raise exception 'INVALID_INPUT'; end if;

  if p_request is null then
    -- The standalone recall endpoint does not persist an assistant answer.
    -- When p_relationship is null (solo personal mode), strictly restrict to
    -- global personal memories owned by p_owner.
    perform private.lock_chat_owner(p_owner);
    if exists (select from public.deletion_requests where user_id = p_owner)
      then raise exception 'FORBIDDEN'; end if;
    if p_relationship is null then
      if not exists (select from auth.users where id = p_owner)
        then raise exception 'FORBIDDEN'; end if;
    elsif not exists (select from public.relationships r join public.relationship_members rm on rm.relationship_id = r.id
                      where r.id = p_relationship and r.status = 'active' and rm.user_id = p_owner)
      then raise exception 'FORBIDDEN'; end if;
  else
    -- Serializes parallel recalls and commits for this account. Recheck every
    -- existing source, epoch, history entry, lease and version before extending.
    s := private.checked_chat_input(p_owner, p_request, p_token);
    if s.relationship_id is distinct from p_relationship or s.owner_id is distinct from p_owner
      then raise exception 'FORBIDDEN'; end if;
    if s.memory_snapshot is null then return result; end if;
    select items into prior from private.memory_context_snapshots
      where id = s.memory_snapshot and owner_id = p_owner and relationship_id = p_relationship
        and scene = 'personal_chat' and expires_at > clock_timestamp()
      for update;
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;

  personal_enabled := exists (select from private.memory_consents
    where owner_id = p_owner and relationship_id is null and purpose = 'source_memory' and enabled);
  shared_enabled := p_relationship is not null and (select count(*) = 2
    from private.memory_consents c
    join private.membership_epochs e on e.relationship_id = c.relationship_id and e.epoch = c.membership_epoch
    join public.relationship_members rm on rm.relationship_id = c.relationship_id and rm.user_id = c.owner_id
    where c.relationship_id = p_relationship and c.purpose = 'space_memory' and c.enabled
      and not exists (select from public.deletion_requests d where d.user_id = c.owner_id));

  if p_request is not null then
    personal_enabled := personal_enabled and s.allow_personal_recall;
    chat_enabled := s.allow_personal_recall and s.chat_memory_version is not null and exists(
      select from private.chat_memory_settings where owner_id=p_owner and enabled and version=s.chat_memory_version
    );
    shared_enabled := shared_enabled and s.allow_shared_recall;
  end if;

  for m in
    with hints as materialized (
      select (x->>'id')::uuid as id, (x->>'version')::bigint as ver, min(ord) as pos
      from jsonb_array_elements(p_candidates) with ordinality h(x, ord)
      group by 1, 2
    )
    select u.* from hints h join private.memory_units u on u.id = h.id and u.version = h.ver
    where u.confirmation_state = 'confirmed' and u.lifecycle_state = 'active' and u.content is not null
      and (p_request is null or (u.created_at <= s.created_at and u.updated_at <= s.created_at))
      and ((u.scope_type = 'personal' and (personal_enabled or (chat_enabled and u.context_tag='chat')) and u.owner_id = p_owner
            and (u.relationship_id is null or (p_relationship is not null and u.relationship_id = p_relationship)))
        or (u.scope_type = 'shared' and shared_enabled and p_relationship is not null and u.relationship_id = p_relationship))
    order by h.pos
  loop
    if m.scope_type = 'personal' then
      seen_personal := seen_personal + 1;
      continue when seen_personal > 12 or kept_personal >= 6;
    else
      seen_shared := seen_shared + 1;
      continue when seen_shared > 12 or kept_shared >= 6;
    end if;
    ref := jsonb_build_object('id',m.id,'version',m.version);
    if p_request is not null and not prior @> jsonb_build_array(ref)
       and jsonb_array_length(prior) + jsonb_array_length(additions) >= (case when chat_enabled then 149 else 117 end) then continue; end if;

    -- Match chat_recall_ledger, including indirect source scopes. Explicit
    -- profile answers are carried separately and cannot enter via a vector.
    continue when exists (select from private.memory_sources ms where ms.memory_id = m.id and ms.source_table = 'profile_entries');
    continue when private.memory_unit_valid(m.id) is not true;
    if m.scope_type = 'personal' then
      if m.context_tag='chat' and exists(
         select from private.memory_sources where memory_id=m.id and source_table='agent_messages'
      ) then
        continue when chat_enabled is not true
          or p_relationship is null
          or private.chat_memory_allowed(m.id,p_owner,p_relationship) is not true;
      else
        continue when personal_enabled is not true
          or private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat') is not true;
      end if;
      body := m.content;
      kept_personal := kept_personal + 1;
    else
      body := private.format_validated_shared_memory(m);
      continue when body is null;
      kept_shared := kept_shared + 1;
    end if;
    if p_request is not null and not prior @> jsonb_build_array(ref) then
      additions := additions || jsonb_build_array(ref);
    end if;
    result := result || jsonb_build_array(private.with_chat_links(jsonb_build_object(
      'id',m.id, 'version',m.version, 'updated_at',m.updated_at, 'scope_type',m.scope_type,
      'owner_id',m.owner_id, 'relationship_id',m.relationship_id, 'content',body,
      'field',case when m.scope_type = 'shared' then 'shared'
          when chat_enabled and m.context_tag='chat'
            and p_relationship is not null
            and private.chat_memory_allowed(m.id,p_owner,p_relationship) then 'chat'
          else 'inferred' end
    )));
  end loop;

  if p_request is not null and additions <> '[]'::jsonb then
    update private.memory_context_snapshots set items = prior || additions
      where id = s.memory_snapshot and owner_id = p_owner and relationship_id = p_relationship
        and items = prior and expires_at > clock_timestamp();
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;
  return result;
end $$;

revoke all on function
  public.list_cross_source_candidates(integer, integer, integer, integer, integer),
  public.extend_chat_recall(uuid, uuid, uuid, uuid, jsonb)
from public, anon, authenticated;
grant execute on function
  public.list_cross_source_candidates(integer, integer, integer, integer, integer),
  public.extend_chat_recall(uuid, uuid, uuid, uuid, jsonb)
to service_role;

commit;
