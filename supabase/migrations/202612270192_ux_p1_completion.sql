-- P1-C: Sequential UX & functional completion migration (0192).
--
-- Atomic changes:
-- 1. public.resolve_agent_draft: support confirmable 'memo' and 'todo_complete'
--    draft cards alongside 'todo', 'todo_update', 'wish_card', 'invitation', 'dismiss'.
-- 2. private.related_item_candidates + public.chat_related_items: backwards-compatible
--    SQL pushdown for status ('all'|'open'|'done'|'overdue') and date bounds
--    ('created'|'due'|'completed', p_start, p_end) before LIMIT 12, plus 1-char CJK terms.
-- 3. private.apply_chat_memory + public.finish_chat_request: atomic multi-op array
--    support (1..3 ops in order inside one transaction) preserving exact returns void
--    signature from 0189, lock ordering, and direct record_chat_memory guards.
-- 4. public.list_cross_source_candidates + private.insert_cross_source_memory_candidates
--    + public.finish_cross_source_memory_batch: read-only semantic chat dedup (up to 8,
--    marked read_only=true, never conflict-linked/superseded) + multi-space 72h rotation.
-- 5. public.claim_review_job: 28-day rollover over prior skipped windows containing
--    unreviewed entries (clamped by processing_since and 28 days).
-- 6. Explicit Mango proactive care toggle (private.user_worker_state.mango_care_enabled,
--    public.get_mango_care_setting, public.set_mango_care_setting, private.mango_care_batch)
--    + public.delete_advice_playbook_rule user-JWT RPC.
-- 7. public.chat_request_context: expose owner-isolated 'style_playbook' (up to 4 active
--    high-utility rows from private.personal_style_playbooks) when is_companion is true.

begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- ============================================================================
-- 0. Additive columns on private.user_worker_state
-- ============================================================================
alter table private.user_worker_state
  add column if not exists mango_care_enabled boolean not null default true,
  add column if not exists space_consolidated_at jsonb not null default '{}'::jsonb;

do $$
begin
  if not exists (
    select 1 from pg_constraint
     where conrelid = 'private.user_worker_state'::regclass
       and conname = 'user_worker_state_space_consolidated_at_object_check'
  ) then
    alter table private.user_worker_state
      add constraint user_worker_state_space_consolidated_at_object_check
      check (jsonb_typeof(space_consolidated_at) = 'object');
  end if;
end $$;

-- ============================================================================
-- 1. public.resolve_agent_draft: add confirmable 'memo' and 'todo_complete'
-- ============================================================================
create or replace function public.resolve_agent_draft(
  p_message uuid, p_index int, p_action text, p_card jsonb default null
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  msg public.agent_messages;
  draft jsonb;
  previous text;
  result_id uuid;
  result jsonb;
  body text;
  detail text;
  due_raw text;
  due date;
  prev_title text;
  prev_due_raw text;
  prev_due date;
  prev_created_raw text;
  prev_created timestamptz;
  target_id uuid;
  want_done boolean;
  had_dep boolean;
  item public.personal_items;
  next_state text;
begin
  if uid is null or p_index is null or p_index < 0 or p_action is null
     or p_action not in ('todo', 'todo_update', 'todo_complete', 'memo', 'wish_card', 'invitation', 'dismiss') then
    raise exception 'INVALID_INPUT';
  end if;
  perform private.lock_ai_state();
  select * into msg from public.agent_messages
    where id = p_message and owner_id = uid and role = 'assistant' for update;
  if not found or not private.is_member(msg.relationship_id)
     or exists (select from public.deletion_requests where user_id = uid)
  then
    raise exception 'FORBIDDEN';
  end if;
  draft := msg.metadata->'draftActions'->p_index;
  if draft is null or (draft->'requires_confirmation') is distinct from 'true'::jsonb
     or (p_action <> 'dismiss' and draft->>'kind' is distinct from p_action)
  then
    raise exception 'INVALID_INPUT';
  end if;
  next_state := case when p_action = 'dismiss' then 'dismissed' else 'saved' end;
  previous := msg.metadata->'draftStates'->>p_index::text;
  if previous is not null then
    if previous <> next_state then
      raise exception 'CONFLICT';
    end if;
    return jsonb_build_object(
      'state', previous,
      'id', msg.metadata->'draftResultIds'->p_index::text,
      'existing', true
    );
  end if;

  if p_action <> 'dismiss' and private.chat_history_valid(array[msg.id], uid, msg.relationship_id) is not true then
    raise exception 'STALE_CONTEXT';
  end if;

  if p_action = 'memo' then
    detail := btrim(coalesce(draft->>'detail', ''));
    body := case when detail <> '' then detail else btrim(coalesce(draft->>'title', '')) end;
    if body = '' or body !~ '[^[:space:]]' or char_length(body) > 500 then
      raise exception 'INVALID_INPUT';
    end if;
    insert into public.personal_items(owner_id, kind, content)
      values (uid, 'memo', body)
      returning id into result_id;
  elsif p_action = 'todo_complete' then
    if draft ? 'done' and jsonb_typeof(draft->'done') not in ('boolean', 'null') then
      raise exception 'INVALID_INPUT';
    end if;
    want_done := coalesce((draft->>'done')::boolean, true);

    if nullif(btrim(coalesce(draft->>'targetId', '')), '') is not null then
      begin
        target_id := btrim(draft->>'targetId')::uuid;
      exception when invalid_text_representation then
        raise exception 'INVALID_INPUT';
      end;
      select i.* into item from public.personal_items i
       where i.id = target_id and i.owner_id = uid and i.kind = 'todo'
         for update;
      if not found then
        raise exception 'STALE_CONTEXT';
      end if;
    else
      -- Fallback for ID-free chat read rows: match exact verified todo read on this turn.
      prev_title := draft->>'previousTitle';
      prev_created_raw := nullif(btrim(coalesce(draft->>'previousCreatedAt', '')), '');
      prev_due_raw := nullif(btrim(coalesce(draft->>'previousDueDate', '')), '');
      if prev_title is null or btrim(prev_title) = '' or prev_created_raw is null then
        raise exception 'INVALID_INPUT';
      end if;
      begin
        prev_created := prev_created_raw::timestamptz;
      exception when datetime_field_overflow or invalid_datetime_format then
        raise exception 'INVALID_INPUT';
      end;
      if prev_due_raw is not null then
        if prev_due_raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then
          raise exception 'INVALID_INPUT';
        end if;
        begin
          prev_due := prev_due_raw::date;
        exception when datetime_field_overflow or invalid_datetime_format then
          raise exception 'INVALID_INPUT';
        end;
      end if;
      begin
        select i.* into strict item from public.personal_items i
         where i.owner_id = uid and i.kind = 'todo'
           and i.content = prev_title
           and i.due_at is not distinct from prev_due
           and date_trunc('second', i.created_at) = prev_created
           and exists (
             select from private.context_dependencies d
              where d.artifact_kind = 'agent_message' and d.artifact_id = msg.id
                and d.dependency_kind = 'source' and d.dependency_table = 'personal_items'
                and d.dependency_id = i.id and d.dependency_version = i.revision
           )
         for update;
      exception when no_data_found or too_many_rows then
        raise exception 'STALE_CONTEXT';
      end;
    end if;

    had_dep := exists (
      select 1 from private.context_dependencies d
       where d.artifact_kind = 'agent_message'
         and d.artifact_id = msg.id
         and d.dependency_kind = 'source'
         and d.dependency_table = 'personal_items'
         and d.dependency_id = item.id
    );
    if had_dep then
      delete from private.context_dependencies
       where artifact_kind = 'agent_message'
         and artifact_id = msg.id
         and dependency_kind = 'source'
         and dependency_table = 'personal_items'
         and dependency_id = item.id;
    end if;

    update public.personal_items
       set completed_at = case when want_done then now() else null end,
           updated_at = now()
     where id = item.id and owner_id = uid
     returning * into item;

    if had_dep then
      insert into private.context_dependencies(
        artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
      ) values ('agent_message', msg.id, 'source', 'personal_items', item.id, item.revision);
    end if;
    result_id := item.id;
  elsif p_action in ('todo', 'todo_update') then
    body := btrim(coalesce(draft->>'title', ''));
    detail := btrim(coalesce(draft->>'detail', ''));
    if detail <> '' then
      body := concat_ws(E'\n', nullif(body, ''), detail);
    end if;
    if body = '' or length(body) > 520 then
      raise exception 'INVALID_INPUT';
    end if;
    due_raw := nullif(btrim(coalesce(draft->>'dueDate', '')), '');
    if due_raw is not null then
      if due_raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then
        raise exception 'INVALID_INPUT';
      end if;
      begin
        due := due_raw::date;
      exception when datetime_field_overflow or invalid_datetime_format then
        raise exception 'INVALID_INPUT';
      end;
    end if;

    if p_action = 'todo' then
      insert into public.personal_items(owner_id, kind, content, due_at)
        values (uid, 'todo', body, due) returning id into result_id;
    else
      prev_title := draft->>'previousTitle';
      prev_created_raw := nullif(btrim(coalesce(draft->>'previousCreatedAt', '')), '');
      prev_due_raw := nullif(btrim(coalesce(draft->>'previousDueDate', '')), '');
      if prev_title is null or btrim(prev_title) = '' or prev_created_raw is null then
        raise exception 'INVALID_INPUT';
      end if;
      begin
        prev_created := prev_created_raw::timestamptz;
      exception when datetime_field_overflow or invalid_datetime_format then
        raise exception 'INVALID_INPUT';
      end;
      if prev_due_raw is not null then
        if prev_due_raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then
          raise exception 'INVALID_INPUT';
        end if;
        begin
          prev_due := prev_due_raw::date;
        exception when datetime_field_overflow or invalid_datetime_format then
          raise exception 'INVALID_INPUT';
        end;
      end if;
      -- Match only an open todo read on this turn at its exact verified revision.
      begin
        select i.* into strict item from public.personal_items i
         where i.owner_id = uid and i.kind = 'todo' and i.completed_at is null
           and i.content = prev_title
           and i.due_at is not distinct from prev_due
           and date_trunc('second', i.created_at) = prev_created
           and exists (
             select from private.context_dependencies d
              where d.artifact_kind = 'agent_message' and d.artifact_id = msg.id
                and d.dependency_kind = 'source' and d.dependency_table = 'personal_items'
                and d.dependency_id = i.id and d.dependency_version = i.revision
           )
         for update;
      exception when no_data_found or too_many_rows then
        raise exception 'STALE_CONTEXT';
      end;
      delete from private.context_dependencies
       where artifact_kind = 'agent_message' and artifact_id = msg.id
         and dependency_kind = 'source' and dependency_table = 'personal_items'
         and dependency_id = item.id;
      update public.personal_items set content = body, due_at = due
       where id = item.id and owner_id = uid
       returning * into item;
      insert into private.context_dependencies(
        artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
      ) values ('agent_message', msg.id, 'source', 'personal_items', item.id, item.revision);
      result_id := item.id;
    end if;
  elsif p_action in ('wish_card', 'invitation') then
    if p_card->>'kind' is distinct from (case p_action when 'invitation' then 'invitation' else 'message' end) then
      raise exception 'INVALID_INPUT';
    end if;
    if (p_card->>'relationshipId')::uuid is distinct from msg.relationship_id
       or p_card->'confirm' is distinct from 'true'::jsonb
       or (p_card->>'requestId') is null or length(btrim(coalesce(p_card->>'content', ''))) not between 1 and 600
    then
      raise exception 'INVALID_INPUT';
    end if;
    result := public.wish_card_action('send', p_card);
    result_id := (result->>'id')::uuid;
    if result_id is null then
      raise exception 'CONFLICT';
    end if;
  end if;

  update public.agent_messages set metadata = msg.metadata || jsonb_build_object(
    'draftStates', coalesce(msg.metadata->'draftStates', '{}') || jsonb_build_object(p_index::text, next_state),
    'draftResultIds', coalesce(msg.metadata->'draftResultIds', '{}') || jsonb_build_object(p_index::text, result_id)
  ) where id = msg.id;
  return coalesce(result, '{}'::jsonb) || jsonb_build_object('state', next_state, 'id', result_id, 'existing', false);
end $$;

revoke all on function public.resolve_agent_draft(uuid, int, text, jsonb)
  from public, anon, service_role;
grant execute on function public.resolve_agent_draft(uuid, int, text, jsonb)
  to authenticated;

-- ============================================================================
-- 2. Related-items SQL pushdown (status + date bounds before LIMIT 12) &
--    1-char CJK keyword support.
--    Keep exact 4-arg / 5-arg overloads delegating to the 8-arg / 9-arg
--    implementations (with non-defaulted p_status on the extended overload so
--    calls never hit PostgreSQL overload ambiguity) for 100% compatibility with
--    legacy callers and privilege checks.
-- ============================================================================
create or replace function private.related_item_candidates(
  p_owner uuid,
  p_terms text[],
  p_kind text,
  p_limit integer,
  p_status text,
  p_date_field text default 'created',
  p_start timestamptz default null,
  p_end timestamptz default null
)
returns table(id uuid, revision bigint, body jsonb)
language sql
stable
set search_path = ''
set plan_cache_mode = force_custom_plan
as $$
  with opts as materialized (
    select
      coalesce(nullif(btrim(p_status), ''), 'all') as status_filter,
      coalesce(nullif(btrim(p_date_field), ''), 'created') as date_field,
      case
        when coalesce(nullif(btrim(p_status), ''), 'all') <> 'all'
          or coalesce(nullif(btrim(p_date_field), ''), 'created') <> 'created'
        then coalesce(p_kind, 'todo')
        else p_kind
      end as eff_kind,
      (statement_timestamp() at time zone 'Asia/Shanghai')::date as today
  ), terms as materialized (
    select distinct
      lower(btrim(t) collate "C") as term,
      private.item_search_fragments(btrim(t)) as parts,
      btrim(t) collate "C" ~ '^[a-zA-Z0-9_-]*[0-9][a-zA-Z0-9_-]*$' as is_code,
      (char_length(btrim(t)) = 1 and btrim(t) collate "C" ~ '^[㐀-䶿一-鿿]$') as is_single_cjk
    from unnest(p_terms) t
    where char_length(btrim(t)) between 2 and 32
       or (char_length(btrim(t)) = 1 and btrim(t) collate "C" ~ '^[㐀-䶿一-鿿]$')
  ), needles as materialized (
    select coalesce(array(select distinct unnest(parts) from terms), '{}'::text[]) as parts
  ), scoped_items as not materialized (
    select i.*
    from public.personal_items i
    cross join opts o
    where i.owner_id = p_owner
      and (o.eff_kind is null or i.kind = o.eff_kind)
      and (
        o.status_filter = 'all'
        or (o.status_filter = 'open' and i.completed_at is null)
        or (o.status_filter = 'done' and i.completed_at is not null)
        or (o.status_filter = 'overdue' and i.completed_at is null and i.due_at < o.today)
      )
      and case o.date_field
        when 'due' then i.due_at is not null
          and (p_start is null or i.due_at >= (p_start at time zone 'Asia/Shanghai')::date)
          and (
            p_end is null
            or case
                 when p_start is not null and p_end = p_start
                   then (i.due_at::timestamp at time zone 'Asia/Shanghai') <= p_end
                 else (i.due_at::timestamp at time zone 'Asia/Shanghai') < p_end
               end
          )
        when 'completed' then i.completed_at is not null
          and (p_start is null or i.completed_at >= p_start)
          and (
            p_end is null
            or case
                 when p_start is not null and p_end = p_start then i.completed_at <= p_end
                 else i.completed_at < p_end
               end
          )
        else
          (p_start is null or i.created_at >= p_start)
          and (
            p_end is null
            or case
                 when p_start is not null and p_end = p_start then i.created_at <= p_end
                 else i.created_at < p_end
               end
          )
      end
  ), seeds as materialized (
    select i.id, i.created_at, i.content, rank.score
    from scoped_items i
    cross join lateral (
      -- A broad term may admit a row whose identifier only contains a
      -- shorter requested code. Score the code as a whole token, not a
      -- prefix. Only inspect identifiers after the cheap substring check.
      select max(case when exact then 1.0 when is_code then 0
                   else (select count(*)::real from unnest(parts) f
                         where strpos(lower(i.content collate "C"), f) > 0) / nullif(cardinality(parts), 0) end)
             + 0.2 * greatest(0, count(*) filter (where exact) - 1) as score
      from (
        select t.*, case when strpos(lower(i.content collate "C"), t.term) = 0 then false
                         when t.is_code then exists (
                           select from regexp_matches(lower(i.content collate "C"),
                             '([a-z0-9]+(?:[-_][a-z0-9]+)*)', 'g') m where m[1] = t.term)
                         else true end as exact
        from terms t
        offset 0 -- Evaluate each exact match once for scoring and the multi-term bonus.
      ) hits
    ) rank
    where (
        (cardinality((select parts from needles)) > 0
          and private.item_search_fragments(i.content) && (select parts from needles))
        or exists (
          select 1 from terms st
           where st.is_single_cjk and strpos(i.content, st.term) > 0
        )
      )
      and rank.score >= 0.5
    order by rank.score desc, i.created_at desc, i.id desc
    limit 12
  ), direct as materialized (
    select s.id, s.content, row_number() over (order by score desc, created_at desc, id desc) as pos
    from seeds s
  ), anchors as materialized (
    -- Probe at most 64 distinct anchors. Full identifiers come first.
    -- Ignore short numbers (often quantities) and the original query.
    select f, min(s.pos) as seed_pos, length(f) >= 4 and f ~ '[0-9]' as is_code
    from direct s cross join lateral unnest(private.item_search_fragments(s.content)) f
    where not (f = any((select parts from needles)::text[])) and f !~ '^[0-9]{1,3}$'
    group by f order by is_code desc, seed_pos, length(f) desc, f limit 64
  ), links as (
    -- Frequency is local to the authorized & filtered scope. Stop counting when
    -- there are already too many matches to justify using an anchor.
    select b.id, coalesce(min(a.seed_pos) filter (where a.is_code), min(a.seed_pos)) as seed_pos,
           bool_or(a.is_code) as code,
           sum((case when a.is_code then 3 else 1 end)::real / b.freq) as score
    from anchors a cross join lateral (
      select hit.id, count(*) over () as freq from (
        select i.id from scoped_items i
        where private.item_search_fragments(i.content) @> array[a.f]
        limit 13
      ) hit
    ) b where b.freq between 2 and 12 and not exists (select from direct d where d.id = b.id)
    group by b.id having bool_or(a.is_code) or count(*) >= 2 or min(b.freq) = 2
    order by code desc, score desc, seed_pos, b.id desc limit 18
  ), neighbors as (
    select l.*, row_number() over (order by code desc, score desc, seed_pos, i.created_at desc, i.id desc) as pos
    from links l join scoped_items i on i.id = l.id
  ), chosen as (
    -- Keep the originating seed ahead of the linked evidence. Up to
    -- two strong identifier matches can displace lower-ranked direct
    -- hits. A lone shared pair is a weak clue and comes last.
    select d.id, d.pos from direct d
    union all
    select n.id, case when n.code and n.pos <= 2 then n.seed_pos + 0.5 else 12 + n.pos end
    from neighbors n where n.score > 0.5 or n.pos <= 2
  )
  select i.id, i.revision, jsonb_build_object(
    'kind', i.kind, 'content', i.content, 'created_at', i.created_at,
    'due_at', i.due_at, 'completed_at', i.completed_at
  )
  from chosen c join scoped_items i on i.id = c.id
  order by c.pos, i.created_at desc, i.id desc
  limit greatest(1, least(coalesce(p_limit, 10), 12))
$$;

revoke all on function private.related_item_candidates(uuid, text[], text, integer, text, text, timestamptz, timestamptz)
  from public, anon, authenticated, service_role;

create or replace function private.related_item_candidates(
  p_owner uuid,
  p_terms text[],
  p_kind text,
  p_limit integer
)
returns table(id uuid, revision bigint, body jsonb)
language sql
stable
set search_path = ''
set plan_cache_mode = force_custom_plan
as $$
  select id, revision, body
    from private.related_item_candidates(p_owner, p_terms, p_kind, p_limit, 'all', 'created', null, null)
$$;

revoke all on function private.related_item_candidates(uuid, text[], text, integer)
  from public, anon, authenticated, service_role;

create or replace function public.chat_related_items(
  p_request uuid,
  p_token uuid,
  p_tool text,
  p_terms text[],
  p_limit integer,
  p_status text,
  p_date_field text default 'created',
  p_start timestamptz default null,
  p_end timestamptz default null
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  snap private.chat_input_snapshots;
  lim integer := greatest(1, least(coalesce(p_limit, 10), 12));
  eff_status text := coalesce(nullif(btrim(p_status), ''), 'all');
  eff_date_field text := coalesce(nullif(btrim(p_date_field), ''), 'created');
  eff_kind text;
  records jsonb;
  refs jsonb;
begin
  if uid is null or p_request is null or p_token is null then
    raise exception 'FORBIDDEN';
  end if;
  snap := private.checked_chat_input(uid, p_request, p_token);
  if p_tool is null or p_tool not in ('personal_items', 'personal_items_memo', 'personal_items_todo')
     or p_terms is null or cardinality(p_terms) not between 1 and 5 or array_ndims(p_terms) <> 1
     or exists (
       select from unnest(p_terms) t
        where t is null
           or not (
             char_length(btrim(t)) between 2 and 32
             or (char_length(btrim(t)) = 1 and btrim(t) collate "C" ~ '^[㐀-䶿一-鿿]$')
           )
     )
  then
    raise exception 'INVALID_INPUT';
  end if;

  eff_kind := nullif(split_part(p_tool, '_', 3), '');
  if eff_status not in ('all', 'open', 'done', 'overdue')
     or eff_date_field not in ('created', 'due', 'completed')
     or (p_start is not null and p_end is not null and p_start > p_end)
     or (eff_date_field = 'completed' and eff_status in ('open', 'overdue'))
     or (eff_kind = 'memo' and (eff_status <> 'all' or eff_date_field <> 'created'))
  then
    raise exception 'INVALID_INPUT';
  end if;
  if eff_kind is null and (eff_status <> 'all' or eff_date_field <> 'created') then
    eff_kind := 'todo';
  end if;

  select coalesce(jsonb_agg(body order by pos), '[]'),
         coalesce(jsonb_agg(jsonb_build_object('table', 'personal_items', 'id', id, 'revision', revision)), '[]')
    into records, refs
    from private.related_item_candidates(
      uid, p_terms, eff_kind, lim, eff_status, eff_date_field, p_start, p_end
    ) with ordinality as x(id, revision, body, pos);
  if records <> '[]'::jsonb then
    update private.chat_input_snapshots set tool_sources = tool_sources || refs
     where id = snap.id and jsonb_array_length(tool_sources) + jsonb_array_length(refs) <= 240;
    if not found then
      raise exception 'RATE_LIMITED';
    end if;
  end if;
  -- Mark this as the last read even when empty. No cursor or terms carry
  -- over to an unrelated follow-up.
  perform private.track_chat_page(snap.id, p_tool, '{}'::jsonb, lim, false);
  update private.chat_requests set mode = 'buffered' where owner_id = uid and request_id = p_request;
  return jsonb_build_object('rows', records, 'has_more', false, 'page', 1, 'limit', lim, 'mode', 'list');
end $$;

revoke all on function public.chat_related_items(uuid, uuid, text, text[], integer, text, text, timestamptz, timestamptz)
  from public, anon, service_role;
grant execute on function public.chat_related_items(uuid, uuid, text, text[], integer, text, text, timestamptz, timestamptz)
  to authenticated;

create or replace function public.chat_related_items(
  p_request uuid,
  p_token uuid,
  p_tool text,
  p_terms text[],
  p_limit integer
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  return public.chat_related_items(p_request, p_token, p_tool, p_terms, p_limit, 'all', 'created', null, null);
end $$;

revoke all on function public.chat_related_items(uuid, uuid, text, text[], integer)
  from public, anon, service_role;
grant execute on function public.chat_related_items(uuid, uuid, text, text[], integer)
  to authenticated;

-- ============================================================================
-- 3. Multi-op chat memory apply (private.apply_chat_memory + finish_chat_request)
--    Preserves direct private.record_chat_memory(uuid,uuid,uuid,text) guards!
-- ============================================================================
create or replace function private.record_chat_memory_item(
  p_owner uuid,
  p_relationship uuid,
  p_user_message uuid,
  p_content text,
  p_allow_existing_source boolean default false
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  a jsonb;
  mid uuid;
  memory_text text := btrim(p_content);
  source_excerpt text;
  msg_created_at timestamptz;
begin
  if not p_allow_existing_source then
    return private.record_chat_memory(p_owner, p_relationship, p_user_message, p_content);
  end if;

  if memory_text is null
     or length(memory_text) not between 2 and 300
     or memory_text !~ '[^[:space:]]'
     or memory_text ~ '[[:cntrl:]]'
  then
    raise exception 'FORBIDDEN';
  end if;

  select left(btrim(m.content), 300), m.created_at
    into source_excerpt, msg_created_at
    from public.agent_messages m
    join private.context_artifacts c
      on c.artifact_kind = 'agent_message'
     and c.artifact_id = m.id
     and c.owner_id = m.owner_id
     and c.context_allowed
   where m.id = p_user_message
     and m.owner_id = p_owner
     and m.relationship_id = p_relationship
     and m.role = 'user';
  if not found or source_excerpt is null or source_excerpt = '' then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.source_revisions(
    source_table, source_id, owner_id, relationship_id, revision, origin_at
  )
  select 'agent_messages', m.id, m.owner_id, m.relationship_id, 1, m.created_at
    from public.agent_messages m
   where m.id = p_user_message
     and m.owner_id = p_owner
     and m.relationship_id = p_relationship
     and m.role = 'user'
  on conflict do nothing;

  if not exists (
    select 1 from private.source_revisions v
     where v.source_table = 'agent_messages'
       and v.source_id = p_user_message
       and v.owner_id = p_owner
       and v.relationship_id = p_relationship
       and v.revision = 1
       and not v.deleted
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  a := private.chat_source_authorization(p_user_message);
  if a is null then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.chat_memory_keys
  values (
    p_owner,
    p_relationship,
    private.chat_fingerprint(p_owner, p_relationship, memory_text)
  )
  on conflict do nothing;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into private.memory_units(
    scope_type, owner_id, relationship_id, memory_type, context_tag, content,
    confirmation_state, authorization_snapshot, operation, factual_basis,
    valid_from, valid_until, source_occurred_at, memory_tier, importance_category
  ) values (
    'personal', p_owner, p_relationship, 'episode', 'chat', memory_text,
    'confirmed', a, 'ADD',
    jsonb_build_array(jsonb_build_object('source_id', p_user_message, 'quote', source_excerpt)),
    clock_timestamp(), null, msg_created_at, 'semantic', 'default'
  ) returning id into mid;

  insert into private.memory_sources(
    memory_id, source_table, source_id, source_version, source_authorization
  ) values (
    mid, 'agent_messages', p_user_message, 1, a
  );
  return mid;
end $$;

revoke all on function private.record_chat_memory_item(uuid, uuid, uuid, text, boolean)
  from public, anon, authenticated, service_role;

create or replace function private.apply_chat_memory(
  s private.chat_input_snapshots,
  p_message text,
  p_action jsonb
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  actions jsonb;
  action_item jsonb;
  op text;
  horizon text;
  raw_body jsonb;
  body text;
  target uuid;
  prior_version bigint;
  matching uuid;
  link private.chat_memory_links;
  raw_targets jsonb;
  elem jsonb;
  elem_id uuid;
  elem_ver bigint;
  forget_ids uuid[];
  forget_versions bigint[];
  ordered_target record;
  m private.memory_units;
  is_chat_source boolean;
  wrote_this_turn boolean := false;
  had_forget boolean := false;
begin
  if jsonb_typeof(p_action) = 'object' then
    actions := jsonb_build_array(p_action);
  elsif jsonb_typeof(p_action) = 'array' then
    if jsonb_array_length(p_action) not between 1 and 3 then
      raise exception 'INVALID_INPUT';
    end if;
    actions := p_action;
  else
    raise exception 'INVALID_INPUT';
  end if;

  if not s.allow_personal_recall or s.result_user is null then
    raise exception 'STALE_CONTEXT';
  end if;

  for action_item in select * from jsonb_array_elements(actions) loop
    op := action_item->>'op';
    horizon := 'long_term';
    raw_body := null;
    body := null;
    target := null;
    prior_version := null;
    matching := null;
    link := null;
    raw_targets := null;
    forget_ids := '{}';
    forget_versions := '{}';
    is_chat_source := false;

    if jsonb_typeof(action_item) is distinct from 'object'
       or op is null
       or op not in ('remember', 'update', 'forget', 'forget_batch')
       or action_item - array['op', 'content', 'quote', 'target', 'version', 'targets', 'grantVersion', 'subject', 'horizon'] <> '{}'::jsonb
    then
      raise exception 'INVALID_INPUT';
    end if;

    if action_item ? 'horizon' then
      if op <> 'remember' then
        raise exception 'INVALID_INPUT';
      end if;
      if jsonb_typeof(action_item->'horizon') <> 'null' then
        if jsonb_typeof(action_item->'horizon') is distinct from 'string'
           or action_item->>'horizon' not in ('long_term', 'recent')
        then
          raise exception 'INVALID_INPUT';
        end if;
        horizon := action_item->>'horizon';
      end if;
    end if;

    if op in ('remember', 'update') then
      if s.chat_memory_version is null
         or not exists (
           select from private.chat_memory_settings g
            where g.owner_id = s.owner_id
              and g.enabled
              and g.version = s.chat_memory_version
         )
         or action_item->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
      then
        raise exception 'STALE_CONTEXT';
      end if;
    else
      if s.chat_memory_version is not null then
        if not exists (
             select from private.chat_memory_settings g
              where g.owner_id = s.owner_id
                and g.enabled
                and g.version = s.chat_memory_version
           )
           or action_item->'grantVersion' is distinct from to_jsonb(s.chat_memory_version)
        then
          raise exception 'STALE_CONTEXT';
        end if;
      elsif action_item ? 'grantVersion' and jsonb_typeof(action_item->'grantVersion') <> 'null' then
        raise exception 'STALE_CONTEXT';
      end if;
    end if;

    if action_item ? 'content' and action_item ? 'quote' then
      raise exception 'INVALID_INPUT';
    end if;
    raw_body := case when action_item ? 'content' then action_item->'content' else action_item->'quote' end;

    if op in ('forget', 'forget_batch') then
      if raw_body is not null and jsonb_typeof(raw_body) <> 'null' then
        if jsonb_typeof(raw_body) is distinct from 'string' then
          raise exception 'INVALID_INPUT';
        end if;
        body := btrim(raw_body #>> '{}');
        if length(body) not between 1 and 300
           or body !~ '[^[:space:]]'
           or body ~ '[[:cntrl:]]'
        then
          raise exception 'INVALID_INPUT';
        end if;
      end if;
      if action_item ? 'subject' then
        raise exception 'INVALID_INPUT';
      end if;
    else
      if raw_body is null or jsonb_typeof(raw_body) is distinct from 'string' then
        raise exception 'INVALID_INPUT';
      end if;
      body := btrim(raw_body #>> '{}');
      if length(body) not between 2 and 300
         or body !~ '[^[:space:]]'
         or body ~ '[[:cntrl:]]'
      then
        raise exception 'INVALID_INPUT';
      end if;
    end if;

    if op = 'remember' then
      if action_item->>'target' is not null
         or action_item->>'version' is not null
         or (action_item ? 'targets' and jsonb_typeof(action_item->'targets') <> 'null')
         or action_item ? 'subject'
      then
        raise exception 'INVALID_INPUT';
      end if;
    elsif op = 'update' then
      if (action_item ? 'targets' and jsonb_typeof(action_item->'targets') <> 'null')
         or jsonb_typeof(action_item->'target') is distinct from 'string'
         or jsonb_typeof(action_item->'version') is distinct from 'number'
         or action_item->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
         or action_item->>'version' !~ '^[1-9][0-9]{0,17}$'
      then
        raise exception 'INVALID_INPUT';
      end if;
      target := (action_item->>'target')::uuid;
      prior_version := (action_item->>'version')::bigint;
      if not exists (
           select from private.memory_context_snapshots snap
            where snap.id = s.memory_snapshot
              and snap.scene = 'personal_chat'
              and snap.owner_id = s.owner_id
              and snap.relationship_id = s.relationship_id
              and snap.expires_at > clock_timestamp()
              and snap.items @> jsonb_build_array(jsonb_build_object('id', target, 'version', prior_version))
         )
         or not exists (
           select from private.memory_units u
            where u.id = target
              and u.version = prior_version
              and u.context_tag = 'chat'
              and u.owner_id = s.owner_id
              and u.relationship_id = s.relationship_id
              and u.scope_type = 'personal'
              and u.lifecycle_state = 'active'
              and u.confirmation_state = 'confirmed'
              and private.chat_memory_allowed(u.id, s.owner_id, s.relationship_id)
              and private.memory_unit_valid(u.id)
         )
      then
        raise exception 'STALE_CONTEXT';
      end if;
      link := private.prepare_chat_link(s.owner_id, s.relationship_id, target, prior_version, action_item);
    elsif op = 'forget' then
      if (action_item ? 'targets' and jsonb_typeof(action_item->'targets') <> 'null')
         or jsonb_typeof(action_item->'target') is distinct from 'string'
         or jsonb_typeof(action_item->'version') is distinct from 'number'
         or action_item->>'target' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
         or action_item->>'version' !~ '^[1-9][0-9]{0,17}$'
      then
        raise exception 'INVALID_INPUT';
      end if;
      target := (action_item->>'target')::uuid;
      prior_version := (action_item->>'version')::bigint;
      forget_ids := array[target];
      forget_versions := array[prior_version];
    else
      if action_item->>'target' is not null or action_item->>'version' is not null then
        raise exception 'INVALID_INPUT';
      end if;
      raw_targets := action_item->'targets';
      if raw_targets is null
         or jsonb_typeof(raw_targets) is distinct from 'array'
         or jsonb_array_length(raw_targets) not between 1 and 6
      then
        raise exception 'INVALID_INPUT';
      end if;
      for elem in select * from jsonb_array_elements(raw_targets) loop
        if jsonb_typeof(elem) is distinct from 'object'
           or elem - array['id', 'version'] <> '{}'::jsonb
           or jsonb_typeof(elem->'id') is distinct from 'string'
           or jsonb_typeof(elem->'version') is distinct from 'number'
           or elem->>'id' !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
           or elem->>'version' !~ '^[1-9][0-9]{0,17}$'
        then
          raise exception 'INVALID_INPUT';
        end if;
        elem_id := (elem->>'id')::uuid;
        elem_ver := (elem->>'version')::bigint;
        if elem_id = any(forget_ids) then
          raise exception 'INVALID_INPUT';
        end if;
        forget_ids := array_append(forget_ids, elem_id);
        forget_versions := array_append(forget_versions, elem_ver);
      end loop;
    end if;

    if op in ('forget', 'forget_batch') then
      if s.memory_snapshot is null then
        raise exception 'STALE_CONTEXT';
      end if;

      for ordered_target in
        select t.id as tgt_id, t.ver as tgt_ver
          from unnest(forget_ids, forget_versions) as t(id, ver)
         order by t.id
      loop
        if not exists (
             select from private.memory_context_snapshots snap
              where snap.id = s.memory_snapshot
                and snap.scene = 'personal_chat'
                and snap.owner_id = s.owner_id
                and snap.relationship_id = s.relationship_id
                and snap.expires_at > clock_timestamp()
                and snap.items @> jsonb_build_array(
                  jsonb_build_object('id', ordered_target.tgt_id, 'version', ordered_target.tgt_ver)
                )
           )
        then
          raise exception 'STALE_CONTEXT';
        end if;

        select * into m
          from private.memory_units u
         where u.id = ordered_target.tgt_id
           for update;

        if not found
           or m.version is distinct from ordered_target.tgt_ver
           or m.owner_id is distinct from s.owner_id
           or m.scope_type <> 'personal'
           or m.lifecycle_state <> 'active'
           or m.confirmation_state <> 'confirmed'
           or (
             m.relationship_id is not null
             and m.relationship_id is distinct from s.relationship_id
             and not (
               m.context_tag = 'chat'
               and private.is_companion_space_member(s.owner_id, m.relationship_id)
             )
           )
           or exists (
             select from private.memory_sources ms
              where ms.memory_id = m.id
                and ms.source_table = 'profile_entries'
           )
           or private.memory_unit_valid(m.id) is not true
        then
          raise exception 'STALE_CONTEXT';
        end if;

        is_chat_source := (m.context_tag = 'chat')
          or exists (
            select from private.memory_sources ms
             where ms.memory_id = m.id
               and ms.source_table = 'agent_messages'
          );

        if is_chat_source then
          if s.chat_memory_version is null
             or private.chat_memory_allowed(m.id, s.owner_id, s.relationship_id) is not true
          then
            raise exception 'STALE_CONTEXT';
          end if;
        else
          if private.portrait_in_scope(m.id, s.owner_id, s.relationship_id, 'personal_chat') is not true then
            raise exception 'STALE_CONTEXT';
          end if;
        end if;
      end loop;

      for ordered_target in
        select t.id as tgt_id
          from unnest(forget_ids) as t(id)
         order by t.id
      loop
        select * into strict m
          from private.memory_units u
         where u.id = ordered_target.tgt_id;

        is_chat_source := (m.context_tag = 'chat')
          or exists (
            select from private.memory_sources ms
             where ms.memory_id = m.id
               and ms.source_table = 'agent_messages'
          );

        if is_chat_source then
          with recursive affected(kind, id) as (
            select 'agent_message'::text, ms.source_id
              from private.memory_sources ms
             where ms.memory_id = m.id
               and ms.source_table = 'agent_messages'
            union
            select d.artifact_kind, d.artifact_id
              from private.context_dependencies d
             where d.dependency_kind = 'memory'
               and d.dependency_table = 'memory_units'
               and d.dependency_id = m.id
            union
            select d.artifact_kind, d.artifact_id
              from affected a
              join private.context_dependencies d
                on d.dependency_kind = 'artifact'
               and d.dependency_table = a.kind
               and d.dependency_id = a.id
          )
          update private.context_artifacts c
             set context_allowed = false
            from affected a
           where c.artifact_kind = a.kind
             and c.artifact_id = a.id
             and c.owner_id = s.owner_id
             and c.context_allowed;
        end if;

        -- Preserve shared multi-op agent_messages provenance while another active
        -- confirmed chat memory from the same turn (not also being forgotten in this
        -- batch) still lives; suppress & bump forget_epoch BEFORE updating
        -- memory_units so the source_revisions trigger does not overwrite 'archived'.
        insert into private.memory_suppressions(owner_id, source_table, source_id)
        select s.owner_id, ms.source_table, ms.source_id
          from private.memory_sources ms
         where ms.memory_id = m.id
           and not (
             ms.source_table = 'agent_messages'
             and exists (
               select 1
                 from private.memory_sources ms2
                 join private.memory_units u2 on u2.id = ms2.memory_id
                where ms2.source_table = 'agent_messages'
                  and ms2.source_id = ms.source_id
                  and u2.id <> m.id
                  and not (u2.id = any(forget_ids))
                  and u2.context_tag = 'chat'
                  and u2.lifecycle_state = 'active'
                  and u2.confirmation_state = 'confirmed'
             )
           )
        on conflict do nothing;

        update private.source_revisions v
           set forget_epoch = v.forget_epoch + 1
          from private.memory_sources ms
         where ms.memory_id = m.id
           and ms.source_table = v.source_table
           and ms.source_id = v.source_id
           and not (
             ms.source_table = 'agent_messages'
             and exists (
               select 1
                 from private.memory_sources ms2
                 join private.memory_units u2 on u2.id = ms2.memory_id
                where ms2.source_table = 'agent_messages'
                  and ms2.source_id = ms.source_id
                  and u2.id <> m.id
                  and not (u2.id = any(forget_ids))
                  and u2.context_tag = 'chat'
                  and u2.lifecycle_state = 'active'
                  and u2.confirmation_state = 'confirmed'
             )
           );

        update private.memory_units
           set lifecycle_state = 'archived',
               operation = 'FORGET',
               version = version + 1,
               updated_at = clock_timestamp()
         where id = m.id;

        perform private.invalidate_context('memory', 'memory_units', m.id);

        insert into private.memory_outbox(event_type, memory_id, generation_key)
        values ('purge', m.id, m.id::text)
        on conflict do nothing;

        insert into private.vector_changes(memory_id, route_id, available_at)
        values (m.id, s.owner_id, clock_timestamp())
        on conflict (memory_id) do update
           set ticket = gen_random_uuid(),
               available_at = clock_timestamp(),
               route_id = excluded.route_id;
      end loop;

      had_forget := true;

      insert into private.memory_audit(
        actor_id, operation, memory_id, purpose, status,
        scope_type, relationship_id, layer, decision, reason_code, detail
      ) values (
        s.owner_id,
        op,
        case when op = 'forget' or array_length(forget_ids, 1) = 1 then forget_ids[1] end,
        'personal_chat',
        'done',
        'personal',
        s.relationship_id,
        'chat',
        'allow',
        case when op = 'forget_batch' then 'chat_forget_batch' else 'chat_forget' end,
        case when op = 'forget_batch' then
          jsonb_build_object(
            'op', op,
            'count', array_length(forget_ids, 1),
            'target_ids', to_jsonb(forget_ids)
          )
        else
          jsonb_build_object('op', op, 'count', 1)
        end
      );
      continue;
    end if;

    -- op in ('remember', 'update')
    if private.chat_memory_duplicate(s.owner_id, s.relationship_id, body) then
      select u.id into matching
        from private.memory_units u
       where u.owner_id = s.owner_id
         and u.relationship_id = s.relationship_id
         and u.context_tag = 'chat'
         and u.scope_type = 'personal'
         and u.lifecycle_state = 'active'
         and u.confirmation_state = 'confirmed'
         and lower(btrim(u.content)) = lower(body)
         and private.chat_memory_allowed(u.id, s.owner_id, s.relationship_id)
         and private.memory_unit_valid(u.id)
       limit 1;
      if matching is null then
        raise exception 'STALE_CONTEXT';
      end if;
    end if;

    if target is not null and target is distinct from matching then
      perform private.retire_chat_memory(s.owner_id, target, prior_version, false);
    end if;

    if matching is not null then
      insert into private.context_dependencies(
        artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
      )
      select 'agent_message', s.result_user, 'memory', 'memory_units', id, version
        from private.memory_units
       where id = matching;
    else
      matching := private.record_chat_memory_item(
        s.owner_id, s.relationship_id, s.result_user, body, wrote_this_turn
      );
      wrote_this_turn := true;
      if op = 'remember' and horizon = 'recent' then
        update private.memory_units
           set memory_tier = 'episodic',
               importance_category = 'transient',
               valid_until = clock_timestamp() + interval '21 days'
         where id = matching;
      elsif op = 'remember' then
        update private.memory_units
           set memory_tier = 'semantic',
               importance_category = 'default',
               valid_until = null
         where id = matching;
      elsif op = 'update' and target is not null and target is distinct from matching then
        update private.memory_units
           set supersedes_id = target
         where id = matching;
      end if;

      if matching is null
         or private.chat_memory_allowed(matching, s.owner_id, s.relationship_id) is not true
         or private.memory_unit_valid(matching) is not true
      then
        raise exception 'STALE_CONTEXT';
      end if;
      if link.subject_key is not null and private.chat_link_valid(link, s.owner_id, s.relationship_id) then
        insert into private.chat_memory_links(memory_id, memory_version, anchor_id, anchor_version, subject_key)
        select id, version, link.anchor_id, link.anchor_version, link.subject_key
          from private.memory_units
         where id = matching;
      end if;
    end if;

    insert into private.memory_audit(
      actor_id, operation, memory_id, purpose, status,
      scope_type, relationship_id, layer, decision, reason_code, detail
    ) values (
      s.owner_id,
      op,
      matching,
      'personal_chat',
      'done',
      'personal',
      s.relationship_id,
      'chat',
      'allow',
      case when op = 'update' then 'chat_update' else 'chat_remember' end,
      jsonb_strip_nulls(
        jsonb_build_object(
          'op', op,
          'horizon', case when op = 'remember' then horizon end,
          'superseded_id', case when target is distinct from matching then target end
        )
      )
    );
  end loop;

  if had_forget then
    update private.context_artifacts
       set context_allowed = false
     where artifact_kind = 'agent_message'
       and owner_id = s.owner_id
       and artifact_id in (s.result_user, s.result_assistant);
  end if;
end $$;

revoke all on function private.apply_chat_memory(private.chat_input_snapshots, text, jsonb)
  from public, anon, authenticated, service_role;

create or replace function public.finish_chat_request(
  p_owner uuid,
  p_request uuid,
  p_token uuid,
  p_message text,
  p_answer text,
  p_metadata jsonb default null
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  r private.chat_requests;
  s private.chat_input_snapshots;
  tid uuid;
  action jsonb := p_metadata->'memoryAction';
begin
  -- Retirement/forgetting can fire the exclusive comparison gate. Take it before
  -- the shared chat lock to prevent lock upgrades (for single objects and arrays).
  if action->>'op' in ('update', 'forget', 'forget_batch')
     or (
       jsonb_typeof(action) = 'array'
       and exists (
         select 1 from jsonb_array_elements(action) elem
          where elem->>'op' in ('update', 'forget', 'forget_batch')
       )
     )
  then
    perform private.lock_ai_state();
  end if;
  perform private.lock_chat_owner(p_owner);
  select * into r
    from private.chat_requests
   where owner_id = p_owner
     and request_id = p_request
     for update;
  if not found or r.token is distinct from p_token then
    raise exception 'FORBIDDEN';
  end if;
  if r.status = 'completed' then
    return private.chat_request_result(p_owner, p_request);
  end if;
  if r.status <> 'running'
     or r.lease_until <= clock_timestamp()
     or r.input_hash <> private.chat_input_hash(r.relationship_id, r.input_thread, p_message)
  then
    raise exception 'STALE_CONTEXT';
  end if;
  if p_metadata is not null
     and (jsonb_typeof(p_metadata) <> 'object' or p_metadata ?| array['draftStates', 'draftResultIds'])
  then
    raise exception 'INVALID_INPUT';
  end if;
  -- This is a private service instruction, never part of public metadata.
  if action is not null then
    p_metadata := nullif(p_metadata - 'memoryAction', '{}'::jsonb);
  end if;
  tid := private.save_chat_turn(r.snapshot_id, p_message, p_answer, p_metadata);
  select * into s from private.chat_input_snapshots where id = r.snapshot_id;
  if action is not null then
    perform private.apply_chat_memory(s, p_message, action);
  end if;
  update private.chat_requests
     set status = 'completed',
         result_thread = tid,
         result_user = s.result_user,
         result_assistant = s.result_assistant
   where owner_id = p_owner
     and request_id = p_request;
  return private.chat_request_result(p_owner, p_request);
end $$;

revoke all on function public.finish_chat_request(uuid, uuid, uuid, text, text, jsonb)
  from public, anon, authenticated;
grant execute on function public.finish_chat_request(uuid, uuid, uuid, text, text, jsonb)
  to service_role;
alter function public.finish_chat_request(uuid, uuid, uuid, text, text, jsonb)
  set plan_cache_mode = force_generic_plan;

-- ============================================================================
-- 4. Consolidation semantic-chat read-only dedup + multi-space 72h rotation
-- ============================================================================
create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15,
  p_min_items integer default 3,
  p_min_chars integer default 60,
  p_max_pending_candidates integer default 6
) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  with grouped as materialized (
    select q.owner_id, q.relationship_id, count(*) n, sum(q.chars) chars,
           min(q.queued_at) oldest, bool_or(q.continuation) continuation
      from private.portrait_changes q
     where q.relationship_id is null or exists (
       select from public.relationship_members rm
       join public.relationships r on r.id = rm.relationship_id
       where rm.relationship_id = q.relationship_id and rm.user_id = q.owner_id and r.status = 'active'
     )
     group by q.owner_id, q.relationship_id
  ), choice as (
    select distinct on (g.owner_id) g.owner_id, g.relationship_id,
           w.last_memory_consolidated_at, w.last_memory_source_at,
           w.last_memory_source_table, w.last_memory_source_id,
           least(g.oldest, m.oldest) oldest
      from grouped g
      left join grouped m on m.owner_id = g.owner_id
        and g.relationship_id is not null and m.relationship_id is null
      left join private.user_worker_state w on w.user_id = g.owner_id
      left join private.source_revisions last_sr
        on last_sr.source_table = w.last_memory_source_table
       and last_sr.source_id = w.last_memory_source_id
      cross join lateral (
        select
          case
            when g.relationship_id is null then w.last_memory_consolidated_at
            when w.space_consolidated_at ? g.relationship_id::text
              then least((w.space_consolidated_at->>(g.relationship_id::text))::timestamptz, w.last_memory_consolidated_at)
            when last_sr.relationship_id is not null and g.relationship_id is distinct from last_sr.relationship_id
              then null::timestamptz
            when w.space_consolidated_at is not null and w.space_consolidated_at <> '{}'::jsonb
              then null::timestamptz
            else w.last_memory_consolidated_at
          end as eff_consolidated_at
      ) rot
     where (w.memory_retry_at is null or w.memory_retry_at <= now())
       and not exists (select from public.deletion_requests d where d.user_id = g.owner_id)
       and (
         g.continuation
         or m.continuation
         or (
           (
             rot.eff_consolidated_at is null
             or rot.eff_consolidated_at <= now() -
               make_interval(hours => least(greatest(coalesce(p_hours, 72), 1), 720))
           )
           and g.n + coalesce(m.n, 0) >= least(greatest(coalesce(p_min_items, 3), 1), 50)
           and g.chars + coalesce(m.chars, 0) >= least(greatest(coalesce(p_min_chars, 60), 0), 5000)
         )
       )
     order by g.owner_id, g.continuation desc, g.oldest, g.relationship_id nulls first
  ), ordered as (
    select * from choice
     order by last_memory_consolidated_at asc nulls first, oldest, owner_id
     offset 0
  ), activity as materialized (
    select * from ordered c
     where (select count(*) from (select 1 from private.memory_units m
            where m.owner_id = c.owner_id and m.scope_type = 'personal' and m.content is not null
              and m.confirmation_state = 'candidate' and m.lifecycle_state = 'active'
              and private.memory_unit_valid(m.id)
            limit least(greatest(coalesce(p_max_pending_candidates, 6), 1), 50)) capped)
            < least(greatest(coalesce(p_max_pending_candidates, 6), 1), 50)
     order by last_memory_consolidated_at asc nulls first, oldest, owner_id
     limit least(greatest(coalesce(p_limit, 15), 1), 50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id', u.owner_id,
    'new_item_count', batch.n, 'new_total_chars', batch.chars,
    'memos', batch.memos, 'emotions', batch.emotions, 'chat_messages', chat_episodic.messages,
    'source_refs', batch.refs, 'existing_memories', existing.memories, 'existing_memory_refs', existing.refs,
    'checkpoint', jsonb_build_object(
      'previous_at', u.last_memory_source_at, 'previous_table', u.last_memory_source_table,
      'previous_id', u.last_memory_source_id, 'has_more', batch.n > 15,
      'pending_through', case when batch.n > 15 then batch.through end,
      'scope', batch.scope_id, 'pending_scope', u.relationship_id,
      'inputs_hash', md5(jsonb_build_array(batch.refs, existing.refs, batch.scope_id, u.relationship_id,
        batch.n > 15, case when batch.n > 15 then extract(epoch from batch.through) end)::text)
    )
  ) order by u.last_memory_consolidated_at asc nulls first, u.oldest, u.owner_id), '[]')
  from activity u
  cross join lateral (
    with authorized as materialized (
      select q.*, private.memory_source_authorization(q.source_table, q.source_id) as auth
        from private.portrait_changes q
       where q.owner_id = u.owner_id and (q.relationship_id is null or q.relationship_id = u.relationship_id)
    ), ranked as (
      select a.*, count(*) over () n, sum(a.chars) over () total,
             max(a.queued_at) over () through, bool_or(a.continuation) over () carry
        from authorized a where a.auth is not null
       order by a.continuation desc, a.origin_at, a.source_table, a.source_id limit 15
    )
    select max(q.n) n, max(q.total) chars, max(q.through) through,
      (array_agg(q.relationship_id) filter (where q.relationship_id is not null))[1] scope_id,
      coalesce(jsonb_agg(jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content,
        'created_at', p.created_at, 'updated_at', p.updated_at, 'revision', q.revision) order by q.origin_at, q.source_id)
        filter (where p.id is not null), '[]') memos,
      coalesce(jsonb_agg(jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content,
        'created_at', n.created_at, 'updated_at', n.updated_at, 'revision', q.revision) order by q.origin_at, q.source_id)
        filter (where n.id is not null), '[]') emotions,
      jsonb_agg(jsonb_build_object('table', q.source_table, 'id', q.source_id,
        'revision', q.revision, 'authorization', q.auth, 'ticket', q.ticket)
        order by q.origin_at, q.source_table, q.source_id) refs
      from ranked q
      left join public.personal_items p on q.source_table = 'personal_items' and p.id = q.source_id
      left join public.private_notes n on q.source_table = 'private_notes' and n.id = q.source_id
     having bool_or(q.carry) or (max(q.n) >= least(greatest(coalesce(p_min_items, 3), 1), 50)
         and max(q.total) >= least(greatest(coalesce(p_min_chars, 60), 0), 5000))
  ) batch
  cross join lateral (
    -- 2A privacy guard: global memo batches (batch.scope_id is null) only admit
    -- solo companion-space episodic chats, never two-person space chat memories.
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', cm.id,
          'version', cm.version,
          'role', 'user',
          'content', cm.content,
          'created_at', cm.created_at,
          'updated_at', cm.updated_at,
          'valid_until', cm.valid_until
        )
        order by cm.created_at asc, cm.id asc
      ),
      '[]'::jsonb
    ) as messages
      from (
        select m.id, m.version, m.content, m.created_at, m.updated_at, m.valid_until
          from (
            select m0.id, m0.version, m0.content, m0.created_at, m0.updated_at,
                   m0.valid_until, m0.relationship_id
              from private.memory_units m0
             where m0.owner_id = u.owner_id
               and m0.scope_type = 'personal'
               and m0.context_tag = 'chat'
               and m0.memory_tier = 'episodic'
               and m0.confirmation_state = 'confirmed'
               and m0.lifecycle_state = 'active'
               and m0.content is not null
               and (m0.valid_until is null or m0.valid_until > clock_timestamp())
               and (
                 (batch.scope_id is null and private.is_companion_space_member(u.owner_id, m0.relationship_id))
                 or (batch.scope_id is not null and (
                   m0.relationship_id = batch.scope_id
                   or private.is_companion_space_member(u.owner_id, m0.relationship_id)
                 ))
               )
               and exists (
                 select 1 from private.chat_memory_settings g
                  where g.owner_id = u.owner_id and g.enabled
               )
               and exists (
                 select 1 from private.memory_consents c
                  where c.owner_id = u.owner_id
                    and c.relationship_id is null
                    and c.purpose = 'source_memory'
                    and c.enabled
               )
               and exists (
                 select 1 from public.relationships r
                 join public.relationship_members rm on rm.relationship_id = r.id
                  where r.id = m0.relationship_id
                    and r.status = 'active'
                    and rm.user_id = u.owner_id
               )
               and not exists (
                 select 1 from private.memory_suppressions sup
                  where sup.owner_id = u.owner_id
                    and sup.source_table = 'memory_units'
                    and sup.source_id = m0.id
               )
             order by m0.updated_at desc, m0.id desc
             limit 12
          ) m
         where private.chat_memory_allowed(m.id, u.owner_id, m.relationship_id) is true
           and private.memory_unit_valid(m.id) is true
         order by m.updated_at desc, m.id desc
         limit 6
      ) cm
  ) chat_episodic
  cross join lateral (
    with history as not materialized (
      select id, version, content, memory_type, confirmation_state, created_at, updated_at,
             source_occurred_at, user_authored
        from private.memory_units
       where owner_id = u.owner_id and scope_type = 'personal'
         and context_tag is distinct from 'chat'
         and content is not null and confirmation_state in ('confirmed', 'candidate') and lifecycle_state = 'active'
         and (relationship_id is null or relationship_id = batch.scope_id)
    ), head as materialized (
      select * from history order by updated_at desc, id limit 25
    ), visible as materialized (
      select * from head m where private.memory_unit_valid(m.id)
        and private.portrait_in_scope(m.id, u.owner_id, batch.scope_id, 'personal_chat')
    ), recent as materialized (
      select * from visible
      union all
      (select m.* from (select * from history order by updated_at desc, id offset 25) m
       where private.memory_unit_valid(m.id)
         and private.portrait_in_scope(m.id, u.owner_id, batch.scope_id, 'personal_chat')
       order by m.updated_at desc, m.id
       limit (case when (select count(*) from head) = 25 then 25 - (select count(*) from visible) else 0 end))
    ), corrections as materialized (
      select fragment[1] body, max(item->>'created_at') newest
        from jsonb_array_elements(case when (select count(*) from recent) = 25
          then batch.memos || batch.emotions else '[]'::jsonb end) item
       cross join lateral regexp_matches(item->>'content',
         '(.{0,32}(?:不再|再也不|不喜欢|不想|不爱|不喝|不吃|不去|而是|取消|停止|戒掉|改为|改成|改到|改在|换成|换到|变成|变为|更正|调整为|调整到|推迟|提前|减少到|增加到).{0,40})') fragment
       group by fragment[1] order by newest desc, body limit 3
    ), topics as materialized (
      select regexp_replace(body,
        '之前|以前|原来|现在|最近|以后|不再|喜欢|习惯|每天|每周|每月|早上|上午|中午|下午|晚上|调整|改为|改成|变成|改到|换成|更正|还是|开始|已经|一起|自己|真的|一个|这个|第[0-9]+', ' ', 'g') cleaned,
        substring(body from '(喜欢|习惯|偏爱|偏好|喜爱|爱好)') verb,
        case when body ~ '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])' then '[0-9一二三四五六七八九十百两零]+ *(点|时|[:：][0-9])'
          else '[0-9一二三四五六七八九十百两零]+ *' ||
            substring(body from '[0-9一二三四五六七八九十百两零]+ *(次|杯|份|圈|元|块|斤|公里|千米|分钟|小时|毫升|公斤|克)') end unit_pattern
        from corrections
    ), hints as materialized (
      select array_agg(distinct term) terms, array_agg(distinct '%' || term || '%') patterns, unit_pattern, verb
        from topics
       cross join lateral generate_series(1, length(cleaned) - 1) i
       cross join lateral (select substr(cleaned, i, 2) term) t
       where term collate "C" ~ '^[一-龥a-zA-Z]{2}$' and term !~ '[我的你了是在把将不想个]'
       group by cleaned, unit_pattern, verb
    ), scored as (
      select h.id, h.updated_at, max(h.score) score
        from hints c cross join lateral (
          select m.id, m.updated_at,
            (select count(*) + coalesce(bool_or(strpos(split_part(m.content, c.verb, 2), t) > 0)::int, 0)
               from unnest(c.terms) t where strpos(m.content, t) > 0) score
            from history m
           where m.confirmation_state = 'confirmed'
             and m.id not in (select id from recent order by updated_at desc, id limit 22)
             and m.content like any (c.patterns)
             and (c.unit_pattern is null or m.content ~ c.unit_pattern)
           offset 0
        ) h
       where h.score >= case when c.unit_pattern is not null or cardinality(c.terms) = 1 then 1 else 2 end
       group by h.id, h.updated_at
    ), compared as materialized (
      select m.id from (select * from scored order by score desc, updated_at desc, id offset 0) m
       where private.memory_unit_valid(m.id)
         and private.portrait_in_scope(m.id, u.owner_id, batch.scope_id, 'personal_chat')
       order by m.score desc, m.updated_at desc, m.id limit 3
    ), chosen as materialized (
      select id, version, content, memory_type, confirmation_state, created_at, updated_at,
             source_occurred_at, user_authored
        from private.memory_units where id in (select id from compared)
      union all
      (select * from recent where id not in (select id from compared)
       order by updated_at desc, id limit (25 - (select count(*) from compared)))
    ), chat_semantic as materialized (
      -- Read-only confirmed semantic chat memories (up to 8) for offline dedup only.
      -- Never included in existing_memory_refs and never eligible for replace/conflict links.
      select m.id, m.version, m.content, m.memory_type, m.confirmation_state,
             m.created_at, m.updated_at, m.source_occurred_at, m.user_authored
        from (
          select m0.id, m0.version, m0.content, m0.memory_type, m0.confirmation_state,
                 m0.created_at, m0.updated_at, m0.source_occurred_at, m0.user_authored,
                 m0.relationship_id
            from private.memory_units m0
           where m0.owner_id = u.owner_id
             and m0.scope_type = 'personal'
             and m0.context_tag = 'chat'
             and m0.memory_tier = 'semantic'
             and m0.confirmation_state = 'confirmed'
             and m0.lifecycle_state = 'active'
             and m0.content is not null
             and (m0.valid_until is null or m0.valid_until > clock_timestamp())
             and (
               (batch.scope_id is null and private.is_companion_space_member(u.owner_id, m0.relationship_id))
               or (batch.scope_id is not null and (
                 m0.relationship_id = batch.scope_id
                 or private.is_companion_space_member(u.owner_id, m0.relationship_id)
               ))
             )
             and exists (
               select 1 from private.chat_memory_settings g
                where g.owner_id = u.owner_id and g.enabled
             )
             and exists (
               select 1 from public.relationships r
               join public.relationship_members rm on rm.relationship_id = r.id
                where r.id = m0.relationship_id
                  and r.status = 'active'
                  and rm.user_id = u.owner_id
             )
             and not exists (
               select 1 from private.memory_suppressions sup
                where sup.owner_id = u.owner_id
                  and sup.source_table = 'memory_units'
                  and sup.source_id = m0.id
             )
           order by m0.updated_at desc, m0.id desc
           limit 16
        ) m
       where private.chat_memory_allowed(m.id, u.owner_id, m.relationship_id) is true
         and private.memory_unit_valid(m.id) is true
       order by m.updated_at desc, m.id desc
       limit 8
    ), portrait_json as (
      select coalesce(jsonb_agg(jsonb_build_object(
        'id', m.id, 'version', m.version, 'content', m.content,
        'type', m.memory_type, 'state', m.confirmation_state,
        'created_at', m.created_at, 'updated_at', m.updated_at,
        'source_occurred_at', m.source_occurred_at,
        'user_authored', m.user_authored
      ) order by m.updated_at desc, m.id), '[]'::jsonb) as memories,
      coalesce(jsonb_agg(jsonb_build_object(
        'id', m.id, 'version', m.version
      ) order by m.updated_at desc, m.id), '[]'::jsonb) as refs
      from chosen m
    ), chat_json as (
      select coalesce(jsonb_agg(jsonb_build_object(
        'id', c.id, 'version', c.version, 'content', c.content,
        'type', c.memory_type, 'state', c.confirmation_state,
        'created_at', c.created_at, 'updated_at', c.updated_at,
        'source_occurred_at', c.source_occurred_at,
        'user_authored', c.user_authored,
        'read_only', true
      ) order by c.updated_at desc, c.id), '[]'::jsonb) as memories
      from chat_semantic c
    )
    select (p.memories || cj.memories) as memories, p.refs as refs
      from portrait_json p
      cross join chat_json cj
  ) existing;
$$;

revoke all on function public.list_cross_source_candidates(integer, integer, integer, integer, integer)
  from public, anon, authenticated;
grant execute on function public.list_cross_source_candidates(integer, integer, integer, integer, integer)
  to service_role;

create or replace function private.insert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb,
  p_existing_memory_refs jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_verified_refs jsonb := '[]'::jsonb;
  v_primary_auth jsonb := null;
  v_all_consents jsonb := '[]'::jsonb;
  v_ref jsonb;
  v_ref_table text;
  v_ref_id uuid;
  v_ref_rev bigint;
  v_cur_rev bigint;
  v_cur_auth jsonb;
  v_mem_ref jsonb;
  v_mem_id uuid;
  v_mem_ver bigint;
  v_cur_mem_ver bigint;
  x jsonb;
  c jsonb;
  raw_type text;
  mapped_type text;
  mapped_tag text;
  cand_event_at timestamptz;
  cand_valid_from timestamptz;
  cand_source_occurred_at timestamptz;
  inferred_occurred_at timestamptz;
  cand_tier text;
  cand_importance text;
  cand_l0 text;
  cand_l1 text;
  ev_origin_at timestamptz;
  body text;
  basis jsonb;
  ev jsonb;
  evidence_content text;
  chat_mem_rel uuid;
  chat_mem_created timestamptz;
  chat_src_id uuid;
  chat_src_ver bigint;
  chat_src_auth jsonb;
  matched_ref jsonb;
  cand_cited_refs jsonb;
  cand_refs jsonb;
  cand_auth jsonb;
  cand_relationship uuid;
  linked_id uuid;
  linked_version bigint;
  req_rel_id uuid;
  req_rel_ver bigint;
  in_existing_refs boolean;
  cand_conflict_kind text;
  cand_conflict_reason text;
  op text;
  mid uuid;
  inserted_count integer := 0;
  valid_duplicate boolean := false;
  skipped_sensitive boolean := false;
  relevant_relationship uuid;
begin
  if p_owner is null or jsonb_typeof(p_candidates) is distinct from 'array' then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_owner) then
    raise exception 'STALE_CONTEXT';
  end if;

  if p_source_refs is null or jsonb_typeof(p_source_refs) is distinct from 'array' or jsonb_array_length(p_source_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  for v_ref in select * from jsonb_array_elements(p_source_refs) loop
    v_ref_table := v_ref->>'table';
    begin
      v_ref_id := (v_ref->>'id')::uuid;
      v_ref_rev := (v_ref->>'revision')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_ref_table not in ('personal_items', 'private_notes') or v_ref_id is null or v_ref_rev is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select s.revision, private.memory_source_authorization(s.source_table, s.source_id)
      into v_cur_rev, v_cur_auth
      from private.source_revisions s
     where s.owner_id = p_owner
       and s.source_table = v_ref_table
       and s.source_id = v_ref_id
       and s.deleted is false;

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null
       or v_cur_auth is distinct from v_ref->'authorization' then
      raise exception 'STALE_CONTEXT';
    end if;

    if v_primary_auth is null then
      v_primary_auth := v_cur_auth;
    end if;
    v_all_consents := v_all_consents || coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := v_verified_refs || jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev, 'authorization', v_cur_auth)
    );
  end loop;

  if jsonb_typeof(p_existing_memory_refs) is distinct from 'array' then
    raise exception 'STALE_CONTEXT';
  end if;
  for v_mem_ref in select * from jsonb_array_elements(p_existing_memory_refs) loop
    begin
      v_mem_id := (v_mem_ref->>'id')::uuid;
      v_mem_ver := (v_mem_ref->>'version')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_mem_id is null or v_mem_ver is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select m.version
      into v_cur_mem_ver
      from private.memory_units m
     where m.id = v_mem_id
       and m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state in ('confirmed', 'candidate')
       and private.memory_unit_valid(m.id) is true;

    if not found or v_cur_mem_ver is distinct from v_mem_ver then
      raise exception 'STALE_CONTEXT';
    end if;
  end loop;

  if v_primary_auth is null or jsonb_array_length(v_verified_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  select case when count(distinct r) = 1 then (array_agg(r) filter (where r is not null))[1] end
    into relevant_relationship
    from (select (ref->'authorization'->>'relationship_id')::uuid r
          from jsonb_array_elements(v_verified_refs) ref) a;

  if jsonb_array_length(p_candidates) > 5 then
    raise exception 'INVALID_MEMORY';
  end if;

  for x in select * from jsonb_array_elements(p_candidates) loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      raise exception 'INVALID_MEMORY';
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      skipped_sensitive := true;
      continue;
    end if;

    raw_type := coalesce(x->>'memory_type', 'habit_pattern');
    mapped_type := case raw_type
      when 'life_goal' then 'goal'
      when 'preference' then 'preference'
      else 'pattern'
    end;
    mapped_tag := case raw_type
      when 'life_goal' then 'goal'
      when 'emotional_trigger' then 'emotion_pattern'
      when 'relationship_style' then 'communication'
      when 'preference' then 'care'
      else 'event'
    end;

    cand_event_at := null;
    if x ? 'event_at' and jsonb_typeof(x->'event_at') <> 'null' then
      if jsonb_typeof(x->'event_at') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      begin
        cand_event_at := nullif(btrim(x->>'event_at'), '')::timestamptz;
      exception when others then
        raise exception 'INVALID_MEMORY';
      end;
    end if;

    cand_valid_from := clock_timestamp();
    if x ? 'valid_from' and jsonb_typeof(x->'valid_from') <> 'null' then
      if jsonb_typeof(x->'valid_from') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      begin
        cand_valid_from := coalesce(nullif(btrim(x->>'valid_from'), '')::timestamptz, cand_valid_from);
      exception when others then
        raise exception 'INVALID_MEMORY';
      end;
    end if;

    cand_source_occurred_at := null;
    inferred_occurred_at := null;
    if x ? 'source_occurred_at' and jsonb_typeof(x->'source_occurred_at') <> 'null' then
      if jsonb_typeof(x->'source_occurred_at') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      begin
        cand_source_occurred_at := nullif(btrim(x->>'source_occurred_at'), '')::timestamptz;
      exception when others then
        raise exception 'INVALID_MEMORY';
      end;
    end if;

    cand_tier := case raw_type
      when 'preference' then 'core'
      when 'habit_pattern' then 'procedural'
      when 'emotional_trigger' then 'episodic'
      else 'semantic'
    end;
    if x ? 'memory_tier' and jsonb_typeof(x->'memory_tier') <> 'null' then
      if jsonb_typeof(x->'memory_tier') is distinct from 'string'
         or x->>'memory_tier' not in ('core', 'episodic', 'semantic', 'procedural')
      then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_tier := x->>'memory_tier';
    end if;

    cand_importance := case raw_type
      when 'preference' then 'preference'
      when 'habit_pattern' then 'preference'
      when 'relationship_style' then 'relation'
      when 'life_goal' then 'knowledge'
      else 'default'
    end;
    if x ? 'importance_category' and jsonb_typeof(x->'importance_category') <> 'null' then
      if jsonb_typeof(x->'importance_category') is distinct from 'string'
         or x->>'importance_category' not in (
           'identity', 'rule', 'preference', 'knowledge', 'relation', 'default', 'transient'
         )
      then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_importance := x->>'importance_category';
    end if;

    cand_l0 := null;
    if x ? 'summary_l0' and jsonb_typeof(x->'summary_l0') <> 'null' then
      if jsonb_typeof(x->'summary_l0') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_l0 := nullif(btrim(x->>'summary_l0'), '');
      if cand_l0 is not null and (length(cand_l0) > 240 or cand_l0 ~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]') then
        raise exception 'INVALID_MEMORY';
      end if;
    end if;

    cand_l1 := null;
    if x ? 'summary_l1' and jsonb_typeof(x->'summary_l1') <> 'null' then
      if jsonb_typeof(x->'summary_l1') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_l1 := nullif(btrim(x->>'summary_l1'), '');
      if cand_l1 is not null and (length(cand_l1) > 600 or cand_l1 ~ E'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]') then
        raise exception 'INVALID_MEMORY';
      end if;
    end if;

    basis := '[]'::jsonb;
    cand_cited_refs := '[]'::jsonb;
    if x ? 'evidence' then
      if jsonb_typeof(x->'evidence') is distinct from 'array'
         or jsonb_array_length(x->'evidence') not between 1 and 3 then
        raise exception 'INVALID_MEMORY';
      end if;
      for ev in select * from jsonb_array_elements(x->'evidence') loop
        if jsonb_typeof(ev->'quote') is distinct from 'string'
           or length(btrim(ev->>'quote')) not between 2 and 80
        then
          raise exception 'INVALID_MEMORY';
        end if;

        if ev->>'table' = 'chat_memory' then
          -- Live verify authorized, unexpired, unsuppressed episodic chat fragment
          -- under 2A layered scope, and resolve its underlying agent_messages row
          -- so chat deletion/editing/forgetting/opt-out invalidates the portrait.
          if not exists (
            select 1 from private.chat_memory_settings g
             where g.owner_id = p_owner and g.enabled
          ) then
            raise exception 'STALE_CONTEXT';
          end if;
          begin
            select m.content, m.relationship_id, m.created_at,
                   ms.source_id, ms.source_version, ms.source_authorization
              into evidence_content, chat_mem_rel, chat_mem_created,
                   chat_src_id, chat_src_ver, chat_src_auth
              from private.memory_units m
              join private.memory_sources ms
                on ms.memory_id = m.id and ms.source_table = 'agent_messages'
             where m.id = (ev->>'id')::uuid
               and m.owner_id = p_owner
               and m.scope_type = 'personal'
               and m.context_tag = 'chat'
               and m.memory_tier = 'episodic'
               and m.confirmation_state = 'confirmed'
               and m.lifecycle_state = 'active'
               and (m.valid_until is null or m.valid_until > clock_timestamp())
               and (
                 (relevant_relationship is null and private.is_companion_space_member(p_owner, m.relationship_id))
                 or (relevant_relationship is not null and (
                   m.relationship_id = relevant_relationship
                   or private.is_companion_space_member(p_owner, m.relationship_id)
                 ))
               )
               and private.chat_memory_allowed(m.id, p_owner, m.relationship_id) is true
               and private.memory_unit_valid(m.id) is true
             limit 1;
          exception when others then
            raise exception 'INVALID_MEMORY';
          end;
          if not found or coalesce(strpos(evidence_content, ev->>'quote'), 0) = 0 then
            raise exception 'INVALID_MEMORY';
          end if;
          if chat_mem_created is not null then
            inferred_occurred_at := greatest(coalesce(inferred_occurred_at, chat_mem_created), chat_mem_created);
          end if;
          if not exists (
            select 1 from jsonb_array_elements(cand_cited_refs) cr
             where cr->>'table' = 'agent_messages' and cr->>'id' = chat_src_id::text
          ) then
            cand_cited_refs := cand_cited_refs || jsonb_build_array(
              jsonb_build_object(
                'table', 'agent_messages',
                'id', chat_src_id,
                'revision', chat_src_ver,
                'authorization', chat_src_auth
              )
            );
          end if;
        else
          select ref into matched_ref
            from jsonb_array_elements(v_verified_refs) ref
           where ref->>'table' = ev->>'table' and ref->>'id' = ev->>'id'
           limit 1;
          if not found then
            raise exception 'INVALID_MEMORY';
          end if;
          if ev->>'table' = 'personal_items' then
            select content into evidence_content from public.personal_items
              where id = (ev->>'id')::uuid and owner_id = p_owner;
          else
            select content into evidence_content from public.private_notes
              where id = (ev->>'id')::uuid and owner_id = p_owner;
          end if;
          if coalesce(strpos(evidence_content, ev->>'quote'), 0) = 0 then
            raise exception 'INVALID_MEMORY';
          end if;
          select origin_at into ev_origin_at
            from private.source_revisions
           where source_table = ev->>'table'
             and source_id = (ev->>'id')::uuid;
          if ev_origin_at is not null then
            inferred_occurred_at := greatest(coalesce(inferred_occurred_at, ev_origin_at), ev_origin_at);
          end if;
          if not exists (
            select 1 from jsonb_array_elements(cand_cited_refs) cr
             where cr->>'table' = matched_ref->>'table' and cr->>'id' = matched_ref->>'id'
          ) then
            cand_cited_refs := cand_cited_refs || jsonb_build_array(matched_ref);
          end if;
        end if;
        basis := basis || jsonb_build_object('source_id', ev->>'id', 'quote', ev->>'quote');
      end loop;
    end if;

    cand_source_occurred_at := coalesce(cand_source_occurred_at, inferred_occurred_at);

    -- Direct evidence mounting: bind only directly cited sources (falling back
    -- to the verified batch refs only when no evidence array was supplied).
    if jsonb_array_length(cand_cited_refs) > 0 then
      cand_refs := cand_cited_refs;
    else
      cand_refs := v_verified_refs;
    end if;

    -- Derive candidate relationship scope strictly from its mounted sources
    -- (companion-space chat sources are 2A global for the owner).
    select case when count(distinct r) = 1 then (array_agg(r) filter (where r is not null))[1] end
      into cand_relationship
      from (
        select case
                 when ref->>'table' = 'agent_messages'
                      and private.is_companion_space_member(p_owner, (ref->'authorization'->>'relationship_id')::uuid)
                   then null::uuid
                 else (ref->'authorization'->>'relationship_id')::uuid
               end as r
          from jsonb_array_elements(cand_refs) ref
      ) a;
    cand_auth := coalesce(cand_refs->0->'authorization', v_primary_auth);

    cand_conflict_kind := null;
    cand_conflict_reason := null;
    if x ? 'conflict_kind' and jsonb_typeof(x->'conflict_kind') <> 'null' then
      if jsonb_typeof(x->'conflict_kind') is distinct from 'string'
         or x->>'conflict_kind' not in (
           'temporal_correction', 'factual_conflict', 'both_valid_different_scope', 'complementary'
         )
      then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_conflict_kind := x->>'conflict_kind';
    end if;
    if x ? 'conflict_reason' and jsonb_typeof(x->'conflict_reason') <> 'null' then
      if jsonb_typeof(x->'conflict_reason') is distinct from 'string' then
        raise exception 'INVALID_MEMORY';
      end if;
      cand_conflict_reason := btrim(x->>'conflict_reason');
      if length(cand_conflict_reason) not between 1 and 200
         or cand_conflict_reason !~ '[^[:space:]]'
         or cand_conflict_reason ~ '[[:cntrl:]]'
      then
        raise exception 'INVALID_MEMORY';
      end if;
    end if;

    op := 'ADD';
    linked_id := null;
    linked_version := null;
    if x ? 'related_memory' or x ? 'related_memory_version' then
      if basis = '[]'::jsonb then
        raise exception 'STALE_CONTEXT';
      end if;
      begin
        req_rel_id := (x->>'related_memory')::uuid;
        req_rel_ver := (x->>'related_memory_version')::bigint;
      exception when others then
        raise exception 'STALE_CONTEXT';
      end;
      if req_rel_id is null or req_rel_ver is null then
        raise exception 'STALE_CONTEXT';
      end if;

      -- Strictly refuse replace/conflict-linking against read-only chat memories:
      -- leave linked_id = null so offline consolidation never supersedes direct chat memories.
      if exists (
        select 1 from private.memory_units m
         where m.id = req_rel_id
           and m.owner_id = p_owner
           and m.scope_type = 'personal'
           and m.context_tag = 'chat'
      ) then
        op := 'ADD';
        linked_id := null;
        linked_version := null;
      else
        in_existing_refs := exists (
          select 1 from jsonb_array_elements(p_existing_memory_refs) ref
           where ref->>'id' = req_rel_id::text
             and ref->>'version' = req_rel_ver::text
        );

        if not in_existing_refs then
          if not exists (
            select 1 from private.memory_units m
             where m.id = req_rel_id
               and m.version = req_rel_ver
               and m.owner_id = p_owner
               and m.scope_type = 'personal'
               and m.lifecycle_state = 'active'
               and m.confirmation_state = 'confirmed'
               and m.context_tag is distinct from 'chat'
               and private.memory_unit_valid(m.id) is true
               and private.portrait_in_scope(m.id, p_owner, cand_relationship, 'personal_chat') is true
               and not exists (
                 select 1 from private.memory_sources ms
                  where ms.memory_id = m.id
                    and ms.source_table = 'profile_entries'
               )
          ) then
            raise exception 'STALE_CONTEXT';
          end if;
        end if;

        op := 'REVIEW_REQUIRED';
        select m.id, m.version into linked_id, linked_version
          from private.memory_units m
         where m.id = req_rel_id
           and m.version = req_rel_ver
           and m.owner_id = p_owner
           and m.scope_type = 'personal'
           and m.context_tag is distinct from 'chat'
           and m.relationship_id is not distinct from cand_relationship
           and not exists (
             select 1 from private.memory_sources ms
              where ms.memory_id = m.id
                and ms.source_table = 'profile_entries'
           );
      end if;
    end if;

    if linked_id is null then
      cand_conflict_kind := null;
      cand_conflict_reason := null;
    end if;

    if exists (
      select 1
        from private.memory_units m
       where m.scope_type = 'personal'
         and m.owner_id = p_owner
         and m.lifecycle_state = 'active'
         and m.confirmation_state in ('confirmed', 'candidate')
         and m.content is not null
         and lower(btrim(m.content)) = lower(body)
         and private.memory_unit_valid(m.id)
         and (
           (
             m.context_tag is distinct from 'chat'
             and m.relationship_id is not distinct from cand_relationship
             and private.portrait_in_scope(m.id, p_owner, cand_relationship, 'personal_chat')
           )
           or (
             m.context_tag = 'chat'
             and m.memory_tier = 'semantic'
             and m.confirmation_state = 'confirmed'
             and (
               (cand_relationship is null and private.is_companion_space_member(p_owner, m.relationship_id))
               or (cand_relationship is not null and (
                 m.relationship_id = cand_relationship
                 or private.is_companion_space_member(p_owner, m.relationship_id)
               ))
             )
             and private.chat_memory_allowed(m.id, p_owner, m.relationship_id) is true
           )
         )
    ) then
      valid_duplicate := true;
      continue;
    end if;

    insert into private.memory_units (
      scope_type, owner_id, relationship_id, memory_type, content,
      summary_l0, summary_l1,
      authorization_snapshot, factual_basis, context_tag, confidence,
      event_at, valid_from, valid_until, source_occurred_at,
      memory_tier, importance_category,
      operation, related_memory, related_memory_version,
      conflict_kind, conflict_reason,
      confirmation_state, lifecycle_state
    ) values (
      'personal', p_owner, cand_relationship, mapped_type, body,
      cand_l0, cand_l1,
      cand_auth, basis, mapped_tag, 0.85,
      cand_event_at, cand_valid_from, clock_timestamp() + interval '180 days', cand_source_occurred_at,
      cand_tier, cand_importance,
      op, linked_id, linked_version,
      cand_conflict_kind, cand_conflict_reason,
      'candidate', 'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(cand_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version, source_authorization)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint, v_ref->'authorization')
      on conflict do nothing;

      for c in select * from jsonb_array_elements(coalesce(v_ref->'authorization'->'consents', '[]'::jsonb)) loop
        insert into private.memory_dependencies (memory_id, consent_id, dependency_version)
        values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
        on conflict do nothing;
      end loop;
    end loop;

    -- Attach only comparison dependencies that remain within `cand_relationship`
    -- so a global memo-only candidate in a mixed batch is never tainted by
    -- space-scoped comparison entries.
    insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
    select mid, ref.id, ref.version
      from jsonb_to_recordset(p_existing_memory_refs) as ref(id uuid, version bigint)
     where private.portrait_in_scope(ref.id, p_owner, cand_relationship, 'personal_chat')
    on conflict do nothing;

    if linked_id is not null and linked_version is not null then
      insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
      values (mid, linked_id, linked_version)
      on conflict do nothing;
    end if;

    insert into private.memory_audit (operation, memory_id, status)
    values (op, mid, 'done');

    if private.memory_unit_valid(mid) is not true then
      raise exception 'STALE_CONTEXT';
    end if;
    inserted_count := inserted_count + 1;
  end loop;

  if inserted_count = 0 and not valid_duplicate and not skipped_sensitive and jsonb_array_length(p_candidates) > 0 then
    raise exception 'INVALID_MEMORY';
  end if;
  return inserted_count;
end $$;

revoke all on function private.insert_cross_source_memory_candidates(uuid, jsonb, jsonb, jsonb)
  from public, anon, authenticated, service_role;

create or replace function public.finish_cross_source_memory_batch(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb,
  p_existing_memory_refs jsonb,
  p_checkpoint jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  last_source private.source_revisions;
  pending_through timestamptz;
  inserted_count integer;
  consumed int;
  scope_key text;
  now_ts timestamptz := now();
begin
  perform private.lock_ai_state();
  if not private.portrait_batch_current(p_owner, p_source_refs, p_existing_memory_refs, p_checkpoint) then
    raise exception 'STALE_CONTEXT';
  end if;
  inserted_count := private.insert_cross_source_memory_candidates(
    p_owner, p_candidates, p_source_refs, p_existing_memory_refs
  );
  select s.* into last_source
    from jsonb_to_recordset(p_source_refs) as ref("table" text, id uuid)
    join private.source_revisions s on s.source_table = ref."table" and s.source_id = ref.id
   order by s.origin_at desc, s.source_table desc, s.source_id desc
   limit 1;
  pending_through := (p_checkpoint->>'pending_through')::timestamptz;
  if not found or (p_checkpoint->>'has_more')::boolean is distinct from (pending_through is not null) then
    raise exception 'STALE_CONTEXT';
  end if;
  delete from private.portrait_changes q using jsonb_to_recordset(p_source_refs)
    as r("table" text, id uuid, ticket uuid)
    where q.owner_id = p_owner and q.source_table = r."table" and q.source_id = r.id and q.ticket = r.ticket;
  get diagnostics consumed = row_count;
  if consumed <> jsonb_array_length(p_source_refs) then
    raise exception 'STALE_CONTEXT';
  end if;
  if pending_through is not null then
    update private.portrait_changes set continuation = true
      where owner_id = p_owner and queued_at <= pending_through and not continuation
        and (relationship_id is null or relationship_id = (p_checkpoint->>'pending_scope')::uuid);
  end if;
  scope_key := coalesce(
    nullif(btrim(coalesce(p_checkpoint->>'scope', '')), ''),
    nullif(btrim(coalesce(p_checkpoint->>'pending_scope', '')), ''),
    'global'
  );
  insert into private.user_worker_state(
    user_id, last_memory_consolidated_at, last_memory_source_at,
    last_memory_source_table, last_memory_source_id,
    memory_consolidation_pending_through, space_consolidated_at, updated_at
  )
  values (
    p_owner, now_ts, last_source.origin_at,
    last_source.source_table, last_source.source_id,
    pending_through, jsonb_build_object(scope_key, now_ts), now_ts
  )
  on conflict (user_id) do update set
    last_memory_consolidated_at = excluded.last_memory_consolidated_at,
    last_memory_source_at = excluded.last_memory_source_at,
    last_memory_source_table = excluded.last_memory_source_table,
    last_memory_source_id = excluded.last_memory_source_id,
    memory_consolidation_pending_through = excluded.memory_consolidation_pending_through,
    space_consolidated_at = coalesce(private.user_worker_state.space_consolidated_at, '{}'::jsonb)
      || excluded.space_consolidated_at,
    updated_at = excluded.updated_at,
    memory_retry_at = null,
    memory_failures = 0;
  return inserted_count;
end $$;

revoke all on function public.finish_cross_source_memory_batch(uuid, jsonb, jsonb, jsonb, jsonb)
  from public, anon, authenticated;
grant execute on function public.finish_cross_source_memory_batch(uuid, jsonb, jsonb, jsonb, jsonb)
  to service_role;

-- ============================================================================
-- 5. public.claim_review_job: 28-day rollover over prior skipped cycles
-- ============================================================================
create or replace function public.claim_review_job()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  p public.ai_permissions;
  j public.review_jobs;
  cutoff timestamptz;
  next_at timestamptz;
  prev_status text;
  prev_start timestamptz;
  prev_end timestamptz;
  previous_end timestamptz;
  roll_start timestamptz;
  window_start timestamptz;
  since_at timestamptz;
begin
  perform private.lock_ai_state();
  if not exists (select 1 from public.review_runtime where ready) then
    return null;
  end if;

  for p in
    select *
    from public.ai_permissions
    where enabled
      and auto_enabled
      and next_run_at <= now()
      and not exists (select 1 from public.deletion_requests d where d.user_id = ai_permissions.owner_id)
    order by next_run_at
    for update skip locked
    limit 20
  loop
    cutoff := ((p.next_run_at at time zone 'Asia/Shanghai')::date + time '08:00') at time zone 'Asia/Shanghai';
    if cutoff > p.next_run_at then
      cutoff := cutoff - interval '1 day';
    end if;

    prev_status := null;
    prev_start := null;
    prev_end := null;
    select jobs.status, jobs.period_start, jobs.period_end
      into prev_status, prev_start, prev_end
      from public.review_jobs jobs
     where jobs.owner_id = p.owner_id
       and jobs.scope = p.scope
       and jobs.permission_version = p.version
       and jobs.status <> 'cancelled'
     order by jobs.period_end desc, jobs.created_at desc, jobs.id desc
     limit 1;

    previous_end := greatest(
      coalesce(prev_end, p.processing_since, cutoff - make_interval(days => p.cadence_days)),
      p.processing_since
    );

    if previous_end < cutoff then
      window_start := previous_end;
      if prev_status = 'skipped' and prev_start is not null and prev_end is not null then
        roll_start := greatest(prev_start, cutoff - interval '28 days', p.processing_since);
        if roll_start < previous_end then
          -- Carry over unreviewed entries from a prior skipped cycle up to 28 days
          -- (clamped by consent since), while keeping empty catch-up windows contiguous.
          if (
            p.scope = 'memo'
            and exists (
              select 1 from public.personal_items pi
               where pi.owner_id = p.owner_id
                 and pi.updated_at >= roll_start
                 and pi.updated_at < previous_end
                 and pi.created_at >= coalesce(p.processing_since, '-infinity'::timestamptz)
            )
          ) or (
            p.scope = 'emotion'
            and exists (
              select 1 from public.private_notes pn
              join public.relationships rel on rel.id = pn.relationship_id and rel.status = 'active'
              join public.relationship_members rm on rm.relationship_id = rel.id and rm.user_id = p.owner_id
               where pn.owner_id = p.owner_id
                 and pn.updated_at >= roll_start
                 and pn.updated_at < previous_end
                 and pn.created_at >= coalesce(p.processing_since, '-infinity'::timestamptz)
            )
          ) then
            window_start := roll_start;
          end if;
        end if;
      end if;

      insert into public.review_jobs(owner_id, scope, permission_version, period_start, period_end)
      values (p.owner_id, p.scope, p.version, window_start, cutoff)
      on conflict (owner_id, scope, period_end) do nothing;
    end if;

    if extract(isodow from (cutoff at time zone 'Asia/Shanghai'))::int =
       (case when p.scope = 'memo' then 6 else 7 end)
    then
      next_at := cutoff + make_interval(days => p.cadence_days);
    else
      next_at := private.next_biweekly_review_at(p.scope, cutoff);
    end if;

    update public.ai_permissions
    set next_run_at = next_at
    where owner_id = p.owner_id and scope = p.scope;
  end loop;

  update public.review_jobs
  set status = case when attempts >= 3 then 'failed' else 'pending' end,
      retry_at = now(),
      lease_token = null,
      error_code = 'WORKER_TIMEOUT'
  where status = 'running' and lease_until < now();

  for i in 1..20 loop
    select * into j
    from public.review_jobs
    where status = 'pending'
      and retry_at <= now()
      and not exists (select 1 from public.deletion_requests d where d.user_id = review_jobs.owner_id)
    order by created_at, period_end, id
    for update skip locked
    limit 1;

    if not found then
      return null;
    end if;

    update public.review_jobs
    set status = 'running',
        attempts = attempts + 1,
        lease_token = gen_random_uuid(),
        lease_until = now() + interval '5 minutes'
    where id = j.id
    returning * into j;

    select processing_since into since_at
    from public.ai_permissions
    where owner_id = j.owner_id and scope = j.scope;

    if since_at >= j.period_end then
      update public.review_jobs
      set status = 'skipped', lease_token = null, lease_until = null
      where id = j.id;
      continue;
    end if;

    if since_at > j.period_start then
      update public.review_jobs set period_start = since_at where id = j.id;
    end if;

    return jsonb_build_object('id', j.id, 'token', j.lease_token);
  end loop;

  return null;
end;
$$;

revoke all on function public.claim_review_job() from public, anon, authenticated;
grant execute on function public.claim_review_job() to service_role;

-- ============================================================================
-- 6. Explicit Mango proactive care toggle + Advice preference delete RPC
-- ============================================================================
create or replace function public.get_mango_care_setting()
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  enabled_flag boolean;
begin
  if uid is null or exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  select ws.mango_care_enabled
    into enabled_flag
    from private.user_worker_state ws
   where ws.user_id = uid;
  return jsonb_build_object('enabled', coalesce(enabled_flag, true));
end $$;

revoke all on function public.get_mango_care_setting()
  from public, anon, service_role;
grant execute on function public.get_mango_care_setting()
  to authenticated;

create or replace function public.set_mango_care_setting(p_enabled boolean)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
begin
  if uid is null or exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  if p_enabled is null then
    raise exception 'INVALID_INPUT';
  end if;
  perform private.lock_ai_state();
  insert into private.user_worker_state(user_id, mango_care_enabled, updated_at)
  values (uid, p_enabled, clock_timestamp())
  on conflict (user_id) do update
     set mango_care_enabled = excluded.mango_care_enabled,
         updated_at = excluded.updated_at;
  return jsonb_build_object('enabled', p_enabled);
end $$;

revoke all on function public.set_mango_care_setting(boolean)
  from public, anon, service_role;
grant execute on function public.set_mango_care_setting(boolean)
  to authenticated;

create or replace function private.mango_care_batch(
  p_owner uuid,
  p_cooldown_hours integer,
  p_eval_cooldown_hours integer,
  p_limit integer
) returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
with opts as (
  select private.mango_companion_id() as mango,
    now() - interval '72 hours' as window_since,
    now() - make_interval(hours => least(greatest(coalesce(p_cooldown_hours, 72), 1), 720)) as card_since,
    now() - make_interval(hours => least(greatest(coalesce(p_eval_cooldown_hours, 24), 1), 720)) as eval_since
), eligible as materialized (
  select m.user_id, r.id as relationship_id, o.window_since,
    greatest(coalesce(ws.last_mango_source_at, '-infinity'::timestamptz), o.window_since) as signal_after,
    ws.last_mango_evaluated_at,
    (ws.last_mango_evaluated_at is null or ws.last_mango_evaluated_at <= o.eval_since) as eval_cooled
  from opts o
  cross join public.relationships r
  join public.relationship_members m on m.relationship_id = r.id
  left join private.user_worker_state ws on ws.user_id = m.user_id
  where r.is_companion and r.status = 'active' and m.user_id <> o.mango
    and (p_owner is null or m.user_id = p_owner)
    and coalesce(ws.mango_care_enabled, true) is true
    and not exists (select 1 from public.deletion_requests d where d.user_id = m.user_id)
    and exists (
      select 1 from private.memory_consents mc
       where mc.owner_id = m.user_id
         and mc.purpose = 'source_memory'
         and mc.relationship_id is null
         and mc.enabled
    )
    and not exists (
      select 1 from public.relationship_wish_cards c
       where c.relationship_id = r.id
         and c.sender_id = o.mango
         and (
           c.created_at >= o.card_since
           or (
             c.kind = 'invitation'
             and c.status in ('sent', 'pending')
             and c.created_at >= now() - interval '7 days'
           )
         )
    )
), window_notes as materialized (
  select e.user_id, n.id, n.created_at, n.mood, n.content, sr.revision,
    case when sr.revision > 1 then greatest(n.created_at, n.updated_at) else n.created_at end as intent_at
  from eligible e
  join public.private_notes n on n.owner_id = e.user_id and n.created_at > e.window_since
  join private.source_revisions sr on sr.source_table = 'private_notes' and sr.source_id = n.id and not sr.deleted
  where private.memory_source_authorization('private_notes', n.id) is not null
), intents as (
  select user_id, intent_at, case
    when content !~ '[?？]' and compact ~ '^(我|现在|请|帮我|你|已经|从现在开始|想|希望|可以|麻烦){0,5}((解除|取消|关闭|退出)(免打扰|勿扰)(模式)?|(重新|继续|恢复|开启|打开|允许)(主动)?(关怀|关心我|关怀卡|给我发消息|给我发卡片)|(欢迎|可以)(再|继续|主动|来){0,4}(关心我|打扰我|给我发消息|给我发卡片|发消息给我))[了吧啦啊呀]*$' then 'resume'
    when compact ~ '(免打扰|勿扰|不(想|希望|愿意)(再)?被打扰|想(自己|一个人)静静|(不用|不必|不要|别|不想|不希望|不需要|不愿意|请勿|禁止|不允许|不可以|暂停|停止|关闭|取消|关掉|停掉)(你|再|来|主动|继续|给我|向我|对我|收到|接受|被|恢复|开启|重新|任何|推送|总是|一直|每天|进行|发送|发){0,6}(关心我|关怀|找我|打扰|消息|卡片|关怀卡|私信|提醒|推送|联系我|发卡))'
      and (
        compact ~* '(关怀|关怀卡|关心我|发卡|卡片|mango|猫狗)'
        or compact !~* '((老板|领导|主管|同事|客户|甲方|中介|推销|广告|营销|商家|物业|快递|外卖|前任|他|她|手机|微信|qq|钉钉|飞书|工作群|群里?|工作|公司|邮箱|邮件|短信|电话|闹钟|app|系统).{0,8}(消息|提醒|推送|私信|打扰|联系|免打扰|勿扰)|(看|回|回复|点开|理|接)(手机|微信|钉钉|飞书|工作群|群里?|工作|任何)?(消息|私信|提醒|电话))'
      )
      then 'quiet'
    end as intent
  from window_notes
  cross join lateral (select regexp_replace(content, '[[:space:]，。！？、：；…,.!?:;　—-]+', '', 'g') compact) x
), boundaries as (
  select user_id,
    max(intent_at) filter (where intent = 'quiet') as pause_at,
    max(intent_at) filter (where intent = 'resume') as resume_at
  from intents group by user_id
), active as materialized (
  select e.user_id, e.relationship_id,
    greatest(e.signal_after, b.resume_at) as signal_after,
    e.last_mango_evaluated_at,
    e.eval_cooled
  from eligible e
  left join boundaries b on b.user_id = e.user_id
  where b.pause_at is null or b.resume_at > b.pause_at
), notes as materialized (
  select n.* from active e join window_notes n on n.user_id = e.user_id and n.created_at > e.signal_after
), note_stats as (
  select n.user_id,
    max(n.created_at) as latest,
    bool_or(
      n.mood in ('疲倦', '哭泣', '纠结', '生气', '愤怒', 'CPU烧了', '做错事')
      or coalesce(n.content, '') ~* '(好累|太累|心累|有点累|很累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁|孤单|孤独|丧|emo|沮丧|失落|迷茫|无力|不开心|郁闷|难受|憋屈|心烦|头大|想哭)'
    ) as distress,
    bool_or(
      e.last_mango_evaluated_at is not null
      and n.created_at > e.last_mango_evaluated_at
      and (
        n.mood in ('疲倦', '哭泣', '纠结', '生气', '愤怒', 'CPU烧了', '做错事')
        or coalesce(n.content, '') ~* '(好累|太累|心累|有点累|很累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁|孤单|孤独|丧|emo|沮丧|失落|迷茫|无力|不开心|郁闷|难受|憋屈|心烦|头大|想哭)'
      )
    ) as fresh_distress
  from notes n
  join active e on e.user_id = n.user_id
  group by n.user_id
), todos as materialized (
  select e.user_id, p.id, p.created_at, p.content, sr.revision
  from active e
  join public.personal_items p on p.owner_id = e.user_id and p.kind = 'todo'
    and p.completed_at is null and p.created_at > e.signal_after
  join private.source_revisions sr on sr.source_table = 'personal_items' and sr.source_id = p.id and not sr.deleted
  where private.memory_source_authorization('personal_items', p.id) is not null
), qualified as (
  select e.user_id, e.relationship_id, greatest(n.latest, t.latest) as source_watermark
  from active e
  left join note_stats n on n.user_id = e.user_id
  left join (select user_id, max(created_at) as latest, count(*) as total from todos group by user_id) t on t.user_id = e.user_id
  where (e.eval_cooled and (coalesce(n.distress, false) or coalesce(t.total, 0) >= 3))
     or (not e.eval_cooled and coalesce(n.fresh_distress, false))
  order by source_watermark desc, e.user_id
  limit least(greatest(coalesce(p_limit, 5), 1), 30)
)
select coalesce(jsonb_agg(
  jsonb_build_object(
    'user_id', q.user_id,
    'relationship_id', q.relationship_id,
    'source_watermark', q.source_watermark,
    'source_refs', coalesce(n.refs, '[]'::jsonb) || coalesce(t.refs, '[]'::jsonb)
  )
  || case when p_owner is null then '{}'::jsonb else jsonb_build_object(
    'recent_emotions', coalesce(n.body, '[]'::jsonb),
    'open_todos', coalesce(t.body, '[]'::jsonb),
    'recent_cards', coalesce((
      select jsonb_agg(jsonb_build_object('kind', c.kind, 'status', c.status, 'content', c.public_content)
                       order by c.created_at desc, c.id)
      from (
        select w.id, w.kind, w.status, w.public_content, w.created_at
          from public.relationship_wish_cards w
         where w.relationship_id = q.relationship_id
           and w.recipient_id = q.user_id
           and w.sender_id = private.mango_companion_id()
           and w.status <> 'withdrawn'
         order by w.created_at desc, w.id
         limit 3
      ) c
    ), '[]'::jsonb),
    'personal_preferences', coalesce((
      select jsonb_agg(
        jsonb_build_object('field', pe.field, 'value', left(pe.value, 160))
        order by pe.field
      )
      from private.profile_entries pe
      where pe.owner_id = q.user_id
        and exists (
          select 1 from private.memory_consents mc
           where mc.owner_id = q.user_id
             and mc.relationship_id is null
             and mc.purpose = 'profile_memory'
             and mc.enabled
             and 'profile_entries' = any(mc.source_tables)
        )
        and not exists (
          select 1 from private.memory_suppressions sup
           where sup.owner_id = q.user_id
             and sup.source_table = 'profile_entries'
             and sup.source_id = pe.id
        )
    ), '[]'::jsonb),
    'confirmed_memories', coalesce((
      select jsonb_agg(
        jsonb_build_object('content', left(cm.content, 180), 'field', cm.field)
        order by cm.updated_at desc, cm.id
      )
      from (
        select m.id, m.content, m.updated_at,
               case when m.context_tag = 'chat' then 'chat' else 'inferred' end as field
          from private.memory_units m
         where m.owner_id = q.user_id
           and m.scope_type = 'personal'
           and m.confirmation_state = 'confirmed'
           and m.lifecycle_state = 'active'
           and m.content is not null
           and (m.valid_until is null or m.valid_until > clock_timestamp())
           and (m.relationship_id is null or m.relationship_id = q.relationship_id)
           and not exists (
             select 1 from private.memory_sources ps
              where ps.memory_id = m.id and ps.source_table = 'profile_entries'
           )
           and (
             (
               m.context_tag = 'chat'
               and exists (select 1 from private.chat_memory_settings g where g.owner_id = q.user_id and g.enabled)
               and private.chat_memory_allowed(m.id, q.user_id, q.relationship_id)
             )
             or (
               m.context_tag is distinct from 'chat'
               and private.memory_unit_valid(m.id)
               and private.portrait_in_scope(m.id, q.user_id, q.relationship_id, 'personal_chat')
             )
           )
         order by m.updated_at desc, m.id
         limit 5
      ) cm
    ), '[]'::jsonb)
  ) end
  order by q.source_watermark desc, q.user_id), '[]'::jsonb)
from qualified q
cross join lateral (
  select jsonb_agg(jsonb_build_object('table', 'private_notes', 'id', id, 'revision', revision,
    'authorization', private.memory_source_authorization('private_notes', id)) order by created_at desc, id) refs,
    jsonb_agg(jsonb_build_object('id', id, 'mood', mood, 'content', left(content, 200), 'created_at', created_at,
      'revision', revision) order by created_at desc, id) filter (where p_owner is not null) body
  from (select * from notes where user_id = q.user_id order by created_at desc, id limit 8) x
) n
cross join lateral (
  select jsonb_agg(jsonb_build_object('table', 'personal_items', 'id', id, 'revision', revision,
    'authorization', private.memory_source_authorization('personal_items', id)) order by created_at desc, id) refs,
    jsonb_agg(jsonb_build_object('id', id, 'content', left(content, 120), 'created_at', created_at,
      'revision', revision) order by created_at desc, id) filter (where p_owner is not null) body
  from (select * from todos where user_id = q.user_id order by created_at desc, id limit 8) x
) t;
$$;

revoke all on function private.mango_care_batch(uuid, integer, integer, integer)
  from public, anon, authenticated, service_role;

create or replace function public.delete_advice_playbook_rule(
  p_relationship uuid,
  p_rule_id text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  clean_rule_id text := btrim(coalesce(p_rule_id, ''));
begin
  if uid is null or p_relationship is null
     or not private.is_member(p_relationship)
     or exists (select 1 from public.deletion_requests where user_id = uid)
  then
    raise exception 'FORBIDDEN';
  end if;
  if clean_rule_id = '' or char_length(clean_rule_id) > 64 then
    raise exception 'INVALID_INPUT';
  end if;
  perform private.lock_ai_state();
  delete from private.ace_advice_playbooks
   where relationship_id = p_relationship
     and recipient_id = uid
     and rule_id = clean_rule_id;
  return jsonb_build_object('deleted', found);
end $$;

revoke all on function public.delete_advice_playbook_rule(uuid, text)
  from public, anon, service_role;
grant execute on function public.delete_advice_playbook_rule(uuid, text)
  to authenticated;

-- ============================================================================
-- 7. public.chat_request_context: include owner-isolated 'style_playbook'
--    when is_companion is true
-- ============================================================================
create or replace function public.chat_request_context(
  p_owner uuid,
  p_request uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
set plan_cache_mode to 'force_generic_plan'
as $$
declare
  r private.chat_requests;
  s private.chat_input_snapshots;
  history jsonb;
  memories jsonb;
  is_comp boolean;
  style_rules jsonb := '[]'::jsonb;
begin
  s := private.checked_chat_input(p_owner, p_request, p_token);
  if s.chat_memory_version is not null and not exists (
    select 1 from private.chat_memory_settings
     where owner_id = p_owner and enabled and version = s.chat_memory_version
  ) then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into strict r
    from private.chat_requests
   where owner_id = p_owner and request_id = p_request;
  select coalesce(jsonb_agg(case when id = any(s.digest_ids)
      then jsonb_build_object('role', role, 'content', private.chat_history_excerpt(content), 'earlier', true)
      else jsonb_build_object('role', role, 'content', content) end order by created_at, id), '[]') into history
    from public.agent_messages
   where id = any(s.history_ids)
     and owner_id = p_owner
     and relationship_id = r.relationship_id
     and thread_id = s.thread_id;
  memories := '[]';
  if s.memory_snapshot is not null then
    select coalesce(jsonb_agg(private.with_chat_links(jsonb_build_object(
      'id', m.id,
      'version', m.version,
      'updated_at', m.updated_at,
      'event_at', m.event_at,
      'valid_from', m.valid_from,
      'valid_until', m.valid_until,
      'supersedes_id', m.supersedes_id,
      'memory_tier', m.memory_tier,
      'importance_category', m.importance_category,
      'summary_l0', m.summary_l0,
      'summary_l1', m.summary_l1,
      'scope_type', m.scope_type,
      'owner_id', m.owner_id,
      'relationship_id', m.relationship_id,
      'companion_global', (
        m.scope_type = 'personal'
        and m.context_tag = 'chat'
        and private.is_companion_space_member(p_owner, m.relationship_id)
      ),
      'field', coalesce(e.field, case when m.scope_type = 'shared' then 'shared'
        when m.context_tag = 'chat' and s.chat_memory_version is not null
          and private.chat_memory_allowed(m.id, p_owner, s.relationship_id) then 'chat'
        else 'inferred' end),
      'content', case when m.scope_type = 'shared' then private.shared_memory_text(m.id) else m.content end
    ))), '[]') into memories
      from private.memory_context_snapshots snap
      cross join jsonb_array_elements(snap.items) x
      join private.memory_units m on m.id = (x->>'id')::uuid
      left join private.memory_sources ms on ms.memory_id = m.id and ms.source_table = 'profile_entries'
      left join private.profile_entries e on e.id = ms.source_id
     where snap.id = s.memory_snapshot and snap.owner_id = p_owner;
  end if;

  is_comp := coalesce((select rel.is_companion from public.relationships rel where rel.id = r.relationship_id), false);
  if is_comp and not exists (select 1 from public.deletion_requests d where d.user_id = r.owner_id) then
    with scored as (
      select
        p.dimension,
        p.option_key,
        p.utility_meta,
        p.updated_at,
        coalesce(
          case when coalesce(p.utility_meta->>'weighted_pos', '') ~ '^[0-9]+(\.[0-9]+)?$'
            then (p.utility_meta->>'weighted_pos')::numeric end,
          case when coalesce(p.utility_meta->>'helpful', '') ~ '^[0-9]+(\.[0-9]+)?$'
            then (p.utility_meta->>'helpful')::numeric end,
          0::numeric
        ) as helpful,
        coalesce(
          case when coalesce(p.utility_meta->>'weighted_neg', '') ~ '^[0-9]+(\.[0-9]+)?$'
            then (p.utility_meta->>'weighted_neg')::numeric end,
          case when coalesce(p.utility_meta->>'harmful', '') ~ '^[0-9]+(\.[0-9]+)?$'
            then (p.utility_meta->>'harmful')::numeric end,
          0::numeric
        ) as harmful,
        coalesce(
          case when jsonb_typeof(p.utility_meta->'content') = 'string'
            then nullif(btrim(p.utility_meta->>'content'), '') end,
          case p.dimension || ':' || p.option_key
            when 'verbosity:concise' then '表达篇幅偏精简凝练，重点直截了当，不铺陈长段。'
            when 'verbosity:balanced' then '表达篇幅保持适中自然，有温度也不过度冗长。'
            when 'verbosity:detailed' then '表达可适当多展开细节与具体建议，温柔耐心回应。'
            when 'empathy_ratio:empathy_first' then '先承接情绪和感受，再轻轻给出一句可选的小建议。'
            when 'empathy_ratio:balanced' then '情绪共情与轻巧建议兼顾，自然平和不说教。'
            when 'empathy_ratio:solution_first' then '简短共情后直接给出一两条务实、低压力的小做法。'
            when 'recap_tone:gentle_postcard' then '复盘语气像朋友寄来的温暖明信片，舒缓柔和。'
            when 'recap_tone:calm_reflective' then '复盘语气克制沉静、留白自然，帮用户温和照见节奏。'
            when 'recap_tone:structured_brief' then '复盘表达条理清晰、精练好读，少抒情多凝练观察。'
            when 'proactive_timing:morning_gentle' then '主动关怀偏爱早间轻柔开启，节奏清爽不催促。'
            when 'proactive_timing:evening_unwind' then '主动关怀偏爱傍晚或晚间收尾安抚，陪伴慢下来。'
            when 'proactive_timing:low_frequency' then '主动关怀保持低频克制，只在明显需要时轻轻问候。'
            else p.option_key
          end
        ) as content
      from private.personal_style_playbooks p
      where p.owner_id = r.owner_id
    ), per_dim as (
      select distinct on (s0.dimension)
        s0.dimension, s0.option_key, s0.content, s0.helpful, s0.harmful, s0.utility_meta, s0.updated_at
      from scored s0
      where s0.helpful >= s0.harmful
      order by s0.dimension, (s0.helpful - s0.harmful) desc, s0.helpful desc, s0.updated_at desc, s0.option_key
    ), top4 as (
      select * from per_dim
      order by (helpful - harmful) desc, helpful desc, updated_at desc, dimension
      limit 4
    )
    select coalesce(jsonb_agg(jsonb_build_object(
      'dimension', t.dimension,
      'option_key', t.option_key,
      'content', t.content,
      'helpful', t.helpful,
      'harmful', t.harmful,
      'utility_meta', t.utility_meta,
      'updated_at', t.updated_at
    ) order by (t.helpful - t.harmful) desc, t.helpful desc, t.updated_at desc, t.dimension), '[]'::jsonb)
    into style_rules
    from top4 t;
  end if;

  return jsonb_build_object(
    'history', history,
    'expanded_history', s.expanded_history,
    'chat_memory_version', s.chat_memory_version,
    'confirmed_memories', memories,
    'mode', r.mode,
    'is_companion', is_comp,
    'style_playbook', style_rules
  );
end $$;

revoke all on function public.chat_request_context(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.chat_request_context(uuid, uuid, uuid)
  to service_role;

notify pgrst, 'reload schema';
commit;
