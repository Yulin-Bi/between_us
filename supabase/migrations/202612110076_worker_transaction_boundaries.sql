begin;

alter table private.user_worker_state
  add column last_memory_source_table text,
  add column last_memory_source_id uuid,
  add column memory_consolidation_pending_through timestamptz,
  add column last_mango_card_id uuid,
  add column last_mango_card_source_at timestamptz;

create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15,
  p_min_items integer default 3,
  p_min_chars integer default 60,
  p_max_pending_candidates integer default 6
) returns jsonb
language sql stable security definer set search_path = '' as $$
  with eligible_users as (
    select c.owner_id as user_id, w.last_memory_source_at, w.last_memory_source_table,
           w.last_memory_source_id, w.memory_consolidation_pending_through,
           (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at <= now() -
             make_interval(hours => least(greatest(coalesce(p_hours,72),1),720))) as cooldown_elapsed,
           case when w.memory_consolidation_pending_through is not null then w.last_memory_source_at
                else greatest(w.last_memory_source_at, now() - interval '14 days') end as source_after
    from private.memory_consents c
    left join private.user_worker_state w on w.user_id = c.owner_id
    where c.purpose = 'source_memory' and c.relationship_id is null and c.enabled
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
      and (w.memory_consolidation_pending_through is not null or w.last_memory_consolidated_at is null
           or w.last_memory_consolidated_at <= now() - make_interval(hours => least(greatest(coalesce(p_hours,72),1),720)))
      and (select count(*) from private.memory_units m
           where m.owner_id = c.owner_id and m.scope_type = 'personal'
             and m.confirmation_state = 'candidate' and m.lifecycle_state = 'active'
             and private.memory_unit_valid(m.id)) < least(greatest(coalesce(p_max_pending_candidates,6),1),50)
  ), authorized_records as materialized (
    select u.user_id, s.source_table, s.source_id, s.origin_at, s.revision,
           a.authorization,
           case s.source_table when 'personal_items' then
             jsonb_build_object('id', p.id, 'kind', p.kind, 'content', p.content, 'created_at', p.created_at, 'revision', s.revision)
           else
             jsonb_build_object('id', n.id, 'mood', n.mood, 'content', n.content, 'created_at', n.created_at, 'revision', s.revision)
           end as record,
           coalesce(p.content, n.content, '') as content
    from eligible_users u
    join private.source_revisions s on s.owner_id = u.user_id and not s.deleted
    left join public.personal_items p on s.source_table = 'personal_items' and p.id = s.source_id
    left join public.private_notes n on s.source_table = 'private_notes' and n.id = s.source_id
    cross join lateral (select private.memory_source_authorization(s.source_table, s.source_id) as authorization) a
    where (p.id is not null or n.id is not null) and a.authorization is not null
      and (s.origin_at > u.source_after or (
        s.origin_at = u.source_after and s.origin_at = u.last_memory_source_at
        and (s.source_table, s.source_id) > (u.last_memory_source_table, u.last_memory_source_id)
      ))
  ), activity as (
    select u.*, a.item_count, a.char_count, a.latest_at
    from eligible_users u
    cross join lateral (
      select count(*) as item_count, sum(length(btrim(r.content))) as char_count, max(r.origin_at) as latest_at,
             bool_or(r.origin_at <= u.memory_consolidation_pending_through) as continuation
      from authorized_records r where r.user_id = u.user_id
    ) a
    where a.item_count > 0 and (a.continuation or (
      u.cooldown_elapsed and a.item_count >= least(greatest(coalesce(p_min_items,3),1),50)
      and a.char_count >= least(greatest(coalesce(p_min_chars,60),0),5000)
    ))
    order by coalesce(a.continuation, false) desc, a.latest_at desc, u.user_id
    limit least(greatest(coalesce(p_limit,15),1),50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id', u.user_id,
    'new_item_count', u.item_count,
    'new_total_chars', u.char_count,
    'memos', batch.memos,
    'emotions', batch.emotions,
    'chat_messages', '[]'::jsonb,
    'source_refs', batch.refs,
    'checkpoint', jsonb_build_object(
      'previous_at', u.last_memory_source_at, 'previous_table', u.last_memory_source_table,
      'previous_id', u.last_memory_source_id, 'has_more', u.item_count > jsonb_array_length(batch.refs),
      'pending_through', case when u.item_count > jsonb_array_length(batch.refs) then u.latest_at end
    ),
    'existing_memories', existing.memories,
    'existing_memory_refs', existing.refs
  )), '[]'::jsonb)
  from activity u
  cross join lateral (
    select
      coalesce(jsonb_agg(r.record order by r.origin_at, r.source_id)
        filter (where r.source_table = 'personal_items'), '[]'::jsonb) as memos,
      coalesce(jsonb_agg(r.record order by r.origin_at, r.source_id)
        filter (where r.source_table = 'private_notes'), '[]'::jsonb) as emotions,
      jsonb_agg(jsonb_build_object('table', r.source_table, 'id', r.source_id,
        'revision', r.revision, 'authorization', r.authorization)
        order by r.origin_at, r.source_table, r.source_id) as refs
    from (
      -- Take a contiguous prefix of the joint source stream. The checkpoint is the last actual row.
      select * from authorized_records where user_id = u.user_id
      order by origin_at, source_table, source_id limit 15
    ) r
  ) batch
  cross join lateral (
    select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version, 'content', m.content,
             'type', m.memory_type, 'state', m.confirmation_state) order by m.updated_at desc, m.id), '[]'::jsonb) as memories,
           coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version)
             order by m.updated_at desc, m.id), '[]'::jsonb) as refs
    from (
      select * from private.memory_units m where m.owner_id = u.user_id and m.scope_type = 'personal'
        and m.confirmation_state in ('confirmed','candidate') and m.lifecycle_state = 'active'
        and private.memory_unit_valid(m.id)
      order by updated_at desc, id limit 25
    ) m
  ) existing;
$$;

drop function public.upsert_cross_source_memory_candidates(uuid, jsonb, jsonb, jsonb);
drop function public.mark_cross_source_consolidated(uuid, timestamptz);

create function private.insert_cross_source_memory_candidates(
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
  v_primary_src_id uuid := null;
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
  body text;
  quote text;
  mid uuid;
  inserted_count integer := 0;
begin
  if p_owner is null or jsonb_typeof(p_candidates) is distinct from 'array' then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_owner) then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Strictly require a non-empty source snapshot; NO legacy fallback allowed.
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
      v_primary_src_id := v_ref_id;
    end if;
    v_all_consents := v_all_consents || coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := v_verified_refs || jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev)
    );
  end loop;

  -- Re-verify EVERY existing memory that entered the LLM prompt (id + version + validity).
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

  for x in select * from jsonb_array_elements(p_candidates) limit 5 loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      continue;
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      continue;
    end if;

    if exists (
      select 1
      from private.memory_units m
      where m.scope_type = 'personal'
        and m.owner_id = p_owner
        and m.lifecycle_state = 'active'
        and m.confirmation_state in ('confirmed', 'candidate')
        and lower(btrim(m.content)) = lower(body)
    ) then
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
    quote := left(btrim(coalesce(x->>'evidence_quote', body)), 140);

    insert into private.memory_units (
      scope_type,
      owner_id,
      relationship_id,
      memory_type,
      content,
      authorization_snapshot,
      factual_basis,
      context_tag,
      confidence,
      valid_until,
      operation,
      confirmation_state,
      lifecycle_state
    )
    values (
      'personal',
      p_owner,
      null,
      mapped_type,
      body,
      v_primary_auth,
      jsonb_build_array(jsonb_build_object('source_id', v_primary_src_id, 'quote', quote)),
      mapped_tag,
      0.85,
      clock_timestamp() + interval '180 days',
      'ADD',
      'candidate',
      'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(v_verified_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint)
      on conflict do nothing;
    end loop;

    for c in select * from jsonb_array_elements(v_all_consents) loop
      insert into private.memory_dependencies (memory_id, consent_id, consent_version)
      values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
      on conflict do nothing;
    end loop;

    insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
    select mid, ref.id, ref.version
    from jsonb_to_recordset(p_existing_memory_refs) as ref(id uuid, version bigint)
    on conflict do nothing;

    insert into private.memory_audit (operation, memory_id, status)
    values ('ADD', mid, 'done');

    inserted_count := inserted_count + 1;
  end loop;

  return inserted_count;
end $$;

revoke all on function private.insert_cross_source_memory_candidates(uuid,jsonb,jsonb,jsonb) from public, anon, authenticated, service_role;

create function public.finish_cross_source_memory_batch(
  p_owner uuid, p_candidates jsonb, p_source_refs jsonb, p_existing_memory_refs jsonb, p_checkpoint jsonb
) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  old_state private.user_worker_state;
  last_source private.source_revisions;
  pending_through timestamptz;
  inserted_count integer;
begin
  perform private.lock_ai_state();
  select * into old_state from private.user_worker_state where user_id = p_owner;
  if jsonb_typeof(p_checkpoint) is distinct from 'object'
     or jsonb_typeof(p_checkpoint->'has_more') is distinct from 'boolean'
     or old_state.last_memory_source_at is distinct from (p_checkpoint->>'previous_at')::timestamptz
     or old_state.last_memory_source_table is distinct from p_checkpoint->>'previous_table'
     or old_state.last_memory_source_id is distinct from (p_checkpoint->>'previous_id')::uuid then
    raise exception 'STALE_CONTEXT';
  end if;

  inserted_count := private.insert_cross_source_memory_candidates(p_owner, p_candidates, p_source_refs, p_existing_memory_refs);
  select s.* into last_source
  from jsonb_to_recordset(p_source_refs) as ref("table" text, id uuid)
  join private.source_revisions s on s.source_table = ref."table" and s.source_id = ref.id
  order by s.origin_at desc, s.source_table desc, s.source_id desc limit 1;
  if not found or (old_state.last_memory_source_at is not null and not (
    last_source.origin_at > old_state.last_memory_source_at or (
      last_source.origin_at = old_state.last_memory_source_at and coalesce(
        (last_source.source_table, last_source.source_id) > (old_state.last_memory_source_table, old_state.last_memory_source_id), false
      )
    )
  )) then
    raise exception 'STALE_CONTEXT';
  end if;
  pending_through := (p_checkpoint->>'pending_through')::timestamptz;
  if (p_checkpoint->>'has_more')::boolean is distinct from (pending_through is not null)
     or pending_through < last_source.origin_at then
    raise exception 'STALE_CONTEXT';
  end if;
  insert into private.user_worker_state(user_id, last_memory_consolidated_at, last_memory_source_at,
    last_memory_source_table, last_memory_source_id, memory_consolidation_pending_through, updated_at)
  values (p_owner, now(), last_source.origin_at, last_source.source_table, last_source.source_id,
    pending_through, now())
  on conflict (user_id) do update set
    last_memory_consolidated_at = excluded.last_memory_consolidated_at,
    last_memory_source_at = excluded.last_memory_source_at,
    last_memory_source_table = excluded.last_memory_source_table,
    last_memory_source_id = excluded.last_memory_source_id,
    memory_consolidation_pending_through = excluded.memory_consolidation_pending_through,
    updated_at = excluded.updated_at;
  return inserted_count;
end $$;
revoke all on function public.finish_cross_source_memory_batch(uuid,jsonb,jsonb,jsonb,jsonb) from public, anon, authenticated;
grant execute on function public.finish_cross_source_memory_batch(uuid,jsonb,jsonb,jsonb,jsonb) to service_role;

create or replace function public.verify_confirmed_memory_versions(p_items jsonb) returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare valid_ids jsonb;
begin
  perform private.lock_ai_state();
  select coalesce(jsonb_agg(distinct m.id::text), '[]'::jsonb) into valid_ids
  from jsonb_to_recordset(coalesce(p_items, '[]'::jsonb)) as req(id uuid, version bigint)
  join private.memory_units m on m.id = req.id and (req.version is null or m.version = req.version)
  where m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active'
    and private.memory_unit_valid(m.id)
    and not exists (select 1 from private.memory_sources s where s.memory_id = m.id and s.source_table = 'profile_entries')
    and not exists (select 1 from public.deletion_requests d where d.user_id = m.owner_id);
  return valid_ids;
end $$;

create or replace function private.prune_memory_unit_vector() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if to_regclass('private.openjiuwen_memory_vectors') is not null and (
    tg_op = 'DELETE' or new.lifecycle_state is distinct from 'active'
    or new.confirmation_state is distinct from 'confirmed'
    or new.version is distinct from old.version or new.content is distinct from old.content
  ) then
    execute 'delete from private.openjiuwen_memory_vectors where doc_id = $1' using 'ledger:' || old.id::text;
  end if;
  return coalesce(new, old);
end $$;
drop trigger prune_memory_unit_vector_trg on private.memory_units;
create trigger prune_memory_unit_vector_trg after update of lifecycle_state, confirmation_state, version, content or delete
  on private.memory_units for each row execute function private.prune_memory_unit_vector();

alter function public.list_mango_care_candidates(integer,integer,integer) set schema private;
revoke all on function private.list_mango_care_candidates(integer,integer,integer) from public, anon, authenticated, service_role;
create function public.list_mango_care_candidates(
  p_cooldown_hours integer default 72, p_eval_cooldown_hours integer default 24, p_limit integer default 5
) returns jsonb
language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(candidate || jsonb_build_object('source_refs', (
    select coalesce(jsonb_agg(ref || jsonb_build_object('authorization',
      private.memory_source_authorization(ref->>'table', (ref->>'id')::uuid))), '[]'::jsonb)
    from jsonb_array_elements(candidate->'source_refs') ref
  )) order by ordinality), '[]'::jsonb)
  from jsonb_array_elements(private.list_mango_care_candidates(p_cooldown_hours,p_eval_cooldown_hours,p_limit))
    with ordinality as batch(candidate,ordinality);
$$;
revoke all on function public.list_mango_care_candidates(integer,integer,integer) from public, anon, authenticated;
grant execute on function public.list_mango_care_candidates(integer,integer,integer) to service_role;

alter function public.mark_mango_care_evaluated(uuid,timestamptz) set schema private;
revoke all on function private.mark_mango_care_evaluated(uuid,timestamptz) from public, anon, authenticated, service_role;
create function public.mark_mango_care_evaluated(p_owner uuid, p_source_watermark timestamptz default null)
returns void language plpgsql security definer set search_path = '' as $$
begin
  perform private.lock_ai_state();
  if not exists (select 1 from public.deletion_requests where user_id = p_owner) then
    perform private.mark_mango_care_evaluated(p_owner, p_source_watermark);
  end if;
end $$;
revoke all on function public.mark_mango_care_evaluated(uuid,timestamptz) from public, anon, authenticated;
grant execute on function public.mark_mango_care_evaluated(uuid,timestamptz) to service_role;

drop function public.send_mango_care_card(uuid,text,text,jsonb);
create function public.send_mango_care_card(
  p_user uuid,
  p_kind text,
  p_content text,
  p_source_refs jsonb,
  p_relationship uuid,
  p_source_watermark timestamptz,
  p_cooldown_hours integer default 72,
  p_eval_cooldown_hours integer default 24
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  mango uuid := private.mango_companion_id();
  worker_state private.user_worker_state;
  cid uuid := gen_random_uuid();
  v_ref jsonb;
  v_ref_table text;
  v_ref_id uuid;
  v_ref_rev bigint;
  v_cur_rev bigint;
  v_cur_auth jsonb;
begin
  perform private.lock_ai_state();
  if p_user is null or p_relationship is null or p_source_watermark is null
     or p_kind is null or p_kind not in ('message', 'invitation')
     or length(btrim(coalesce(p_content, ''))) not between 1 and 600 then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_user) then
    raise exception 'STALE_CONTEXT';
  end if;
  if not exists (
    select 1
    from private.memory_consents mc
    where mc.owner_id = p_user
      and mc.purpose = 'source_memory'
      and mc.relationship_id is null
      and mc.enabled is true
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Re-verify every input record snapshot that drove this proactive care card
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
     where s.owner_id = p_user
       and s.source_table = v_ref_table
       and s.source_id = v_ref_id
       and s.deleted is false;

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null
       or v_cur_auth is distinct from v_ref->'authorization' then
      raise exception 'STALE_CONTEXT';
    end if;
  end loop;

  if not exists (
    select 1 from public.relationships r
    join public.relationship_members rm on rm.relationship_id = r.id and rm.user_id = p_user
    where r.id = p_relationship and r.is_companion and r.status = 'active'
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  select * into worker_state from private.user_worker_state where user_id = p_user;
  if worker_state.last_mango_card_source_at = p_source_watermark and exists (
    select 1 from public.relationship_wish_cards c
    where c.id = worker_state.last_mango_card_id and c.relationship_id = p_relationship
  ) then
    return worker_state.last_mango_card_id;
  end if;
  if p_source_watermark <= worker_state.last_mango_source_at
     or worker_state.last_mango_evaluated_at > now() - make_interval(hours => least(greatest(coalesce(p_eval_cooldown_hours,24),1),720))
     or exists (
       select 1 from public.relationship_wish_cards c
       where c.relationship_id = p_relationship and c.sender_id = mango
         and (c.created_at >= now() - make_interval(hours => least(greatest(coalesce(p_cooldown_hours,72),1),720))
              or (c.kind = 'invitation' and c.status = 'sent'))
     ) then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into public.relationship_wish_cards (id, relationship_id, sender_id, recipient_id, public_content, kind)
  values (cid, p_relationship, mango, p_user, btrim(p_content), p_kind);
  perform public.mark_mango_care_evaluated(p_user, p_source_watermark);
  update private.user_worker_state set last_mango_card_id = cid, last_mango_card_source_at = p_source_watermark
  where user_id = p_user;
  return cid;
end;
$$;

revoke all on function public.send_mango_care_card(uuid,text,text,jsonb,uuid,timestamptz,integer,integer) from public, anon, authenticated;
grant execute on function public.send_mango_care_card(uuid,text,text,jsonb,uuid,timestamptz,integer,integer) to service_role;

-- Preserve completed markers from 075. New attempts only get a completion timestamp after the save.
alter table private.advice_feedback_evolutions
  add column status text not null default 'completed' check (status in ('pending','running','completed')),
  add column lease_token uuid,
  add column lease_expires_at timestamptz,
  alter column evolved_at drop not null,
  alter column evolved_at drop default;
alter table private.advice_feedback_evolutions alter column status set default 'pending';

create or replace function public.claim_advice_feedback_evolution(p_advice uuid, p_relationship uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
  a public.relationship_advice;
  f public.advice_feedback;
  e private.advice_feedback_evolutions;
  lease uuid := gen_random_uuid();
begin
  perform private.lock_ai_state();
  if uid is null or not private.is_member(p_relationship)
     or exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  select * into a from public.relationship_advice
  where id = p_advice and relationship_id = p_relationship and target_user_id = uid;
  if not found then raise exception 'FORBIDDEN'; end if;
  select * into f from public.advice_feedback where advice_id = p_advice and user_id = uid;
  if not found then raise exception 'FEEDBACK_NOT_FOUND'; end if;

  select * into e from private.advice_feedback_evolutions where advice_id = p_advice and user_id = uid;
  if e.status = 'completed' and e.feedback = f.feedback and e.reason = coalesce(f.reason, '') then
    return jsonb_build_object('claimed', false, 'duplicate', true, 'vote', f.feedback);
  end if;
  -- Replace the playbook at most once at a time per relationship, even for distinct advice IDs.
  if exists (
    select 1 from private.advice_feedback_evolutions job
    join public.relationship_advice advice on advice.id = job.advice_id
    where advice.relationship_id = p_relationship and job.status = 'running'
      and job.lease_expires_at > clock_timestamp()
  ) then
    return jsonb_build_object('claimed', false, 'duplicate', false, 'vote', f.feedback);
  end if;
  insert into private.advice_feedback_evolutions(advice_id,user_id,feedback,reason,status,lease_token,lease_expires_at)
  values (p_advice,uid,f.feedback,coalesce(f.reason,''),'running',lease,clock_timestamp() + interval '3 minutes')
  on conflict (advice_id,user_id) do update set
    feedback = excluded.feedback, reason = excluded.reason, status = excluded.status,
    lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at, evolved_at = null;
  return jsonb_build_object('claimed', true, 'duplicate', false, 'token', lease, 'vote', f.feedback,
    'reason', coalesce(f.reason,''), 'applied_rule_ids', coalesce(to_jsonb(a.applied_rule_ids),'[]'::jsonb),
    'suggestion_text', coalesce(a.advice,''));
end $$;

create function public.finish_advice_feedback_evolution(p_advice uuid, p_user uuid, p_token uuid, p_rules jsonb)
returns void language plpgsql security definer set search_path = '' as $$
declare job private.advice_feedback_evolutions; rid uuid;
begin
  perform private.lock_ai_state();
  select * into job from private.advice_feedback_evolutions where advice_id = p_advice and user_id = p_user;
  if not found or p_token is null or job.lease_token is distinct from p_token then
    raise exception 'STALE_CONTEXT';
  end if;
  if job.status = 'completed' then return; end if;
  if job.status <> 'running' or job.lease_expires_at <= clock_timestamp()
     or jsonb_typeof(p_rules) is distinct from 'array' then
    raise exception 'STALE_CONTEXT';
  end if;
  select a.relationship_id into rid
  from public.relationship_advice a
  join public.relationships r on r.id = a.relationship_id and r.status = 'active'
  join public.relationship_members m on m.relationship_id = r.id and m.user_id = p_user
  join public.advice_feedback f on f.advice_id = a.id and f.user_id = p_user
  where a.id = p_advice and a.target_user_id = p_user and f.feedback = job.feedback
    and coalesce(f.reason,'') = job.reason
    and not exists (select 1 from public.deletion_requests where user_id = p_user);
  if not found then raise exception 'STALE_CONTEXT'; end if;
  perform public.save_ace_playbook(rid, p_rules);
  update private.advice_feedback_evolutions set status = 'completed', lease_expires_at = null,
    evolved_at = clock_timestamp() where advice_id = p_advice and user_id = p_user;
end $$;

create function public.release_advice_feedback_evolution(p_advice uuid, p_user uuid, p_token uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
  perform private.lock_ai_state();
  update private.advice_feedback_evolutions set status = 'pending', lease_token = null, lease_expires_at = null
  where advice_id = p_advice and user_id = p_user and status = 'running' and lease_token = p_token;
end $$;
revoke all on function public.finish_advice_feedback_evolution(uuid,uuid,uuid,jsonb),
  public.release_advice_feedback_evolution(uuid,uuid,uuid) from public, anon, authenticated;
grant execute on function public.finish_advice_feedback_evolution(uuid,uuid,uuid,jsonb),
  public.release_advice_feedback_evolution(uuid,uuid,uuid) to service_role;

commit;
