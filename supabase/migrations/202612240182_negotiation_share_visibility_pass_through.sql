-- Pass owner-confirmed peer sharing visibility (`share_with_peer`, `share_original`)
-- from `private.generation_action` into the mediator claim payload, and enforce
-- `STALE_CONTEXT` on `finish` if an owner revokes `share_original` mid-generation.

create or replace function private.generation_action(
  action text,
  actor uuid,
  nid uuid,
  version integer,
  request_id uuid,
  result jsonb default null::jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  use_context boolean;
  n public.negotiations;
  s private.negotiation_memory_snapshots;
  data jsonb;
  u uuid;
  m record;
  pair record;
  idx integer;
  signal text;
  signals jsonb;
  briefs jsonb := '[]';
  refs jsonb := '[]';
  epochs jsonb := '{}';
  brief_refs jsonb := '[]';
  shared jsonb := '[]';
  pid uuid;
  x jsonb;
begin
  perform private.lock_ai_state();

  if action = 'finish' and exists (
    select from private.negotiation_memory_snapshots snap
      cross join lateral jsonb_array_elements(snap.briefs) ref
    where snap.request_id = $5 and snap.owner_id = $2 and snap.negotiation_id = $3 and snap.version = $4
      and ref ? 'original_hash'
      and not exists (
        select from public.contribution_versions h
        where h.negotiation_id = $3
          and h.user_id = (ref->>'user_id')::uuid
          and h.version = $4
          and h.reference_original
          and encode(sha256(convert_to(h.brief, 'UTF8')), 'hex') = ref->>'hash'
          and encode(sha256(convert_to(h.original_brief, 'UTF8')), 'hex') = ref->>'original_hash'
      )
  ) then
    raise exception 'STALE_CONTEXT';
  end if;

  select * into n from public.negotiations where id = nid for update;
  if not found
    or not exists (select 1 from public.relationship_members where relationship_id = n.relationship_id and user_id = actor)
    or exists (
      select 1 from public.relationship_members r
      join public.deletion_requests d on d.user_id = r.user_id
      where r.relationship_id = n.relationship_id
    )
  then
    raise exception 'FORBIDDEN';
  end if;

  select * into s from private.negotiation_memory_snapshots where negotiation_memory_snapshots.request_id = $5;
  if found and (s.owner_id <> actor or s.negotiation_id <> nid or s.version <> version) then
    raise exception 'CONFLICT';
  end if;

  if action = 'claim' and found and n.status = 'GENERATING' and n.generation_id = request_id
    and s.owner_id = actor and s.negotiation_id = nid and s.version = version
    and s.expires_at > clock_timestamp()
  then
    return jsonb_build_object('existing', true);
  end if;

  if action = 'finish' then
    if n.current_version <> version or n.status <> 'GENERATING' or n.generation_id <> request_id then
      raise exception 'CONFLICT';
    end if;
    if s.request_id is null or s.negotiation_id <> nid or s.owner_id <> actor or s.version <> version
      or s.expires_at <= clock_timestamp()
      or s.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id = n.relationship_id)
      or exists (
        select 1 from jsonb_each_text(s.processing_epochs) p
        where p.value::bigint <> coalesce((select epoch from private.processing_epochs where user_id = p.key::uuid), 0)
      )
      or exists (
        select 1 from jsonb_array_elements(s.briefs) b
        where not exists (
          select 1 from public.negotiation_contributions c
          where c.negotiation_id = nid and c.user_id = (b->>'user_id')::uuid
            and c.consent_version = version and c.approved_at is not null and c.revoked_at is null
            and encode(sha256(convert_to(c.approved_brief, 'UTF8')), 'hex') = b->>'hash'
            and (
              coalesce((b->>'shared_original')::boolean, false) = false
              or (c.share_with_peer and c.share_original)
            )
        )
      )
      or exists (
        select 1 from jsonb_array_elements(s.memories) r
        where not exists (
          select 1 from private.memory_units mem
          where id = (r->>'id')::uuid and mem.version = (r->>'version')::bigint
            and confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        )
      )
    then
      raise exception 'STALE_CONTEXT';
    end if;
  end if;

  -- Core negotiation state transition
  if not exists (
    select 1 from public.relationship_members rm
    join public.relationships r on r.id = rm.relationship_id
    where rm.relationship_id = n.relationship_id and rm.user_id = actor and r.status = 'active'
  ) then
    raise exception 'FORBIDDEN';
  end if;
  if n.expires_at <= now() or n.current_version <> version then
    raise exception 'CONFLICT';
  end if;

  if action = 'claim' then
    if n.status = 'PROPOSAL_PENDING' then
      return jsonb_build_object('existing', true);
    end if;
    if n.status = 'GENERATING' and n.generation_started_at < now() - interval '2 minutes' then
      update public.negotiations set status = 'READY', generation_id = null where id = nid;
      n.status := 'READY';
    end if;
    if n.status <> 'READY' then
      raise exception 'CONFLICT';
    end if;
  elsif action in ('finish', 'fail') then
    if n.status <> 'GENERATING' or n.generation_id <> request_id then
      raise exception 'CONFLICT';
    end if;
  else
    raise exception 'INVALID_ACTION';
  end if;

  if (select count(*) from public.relationship_members where relationship_id = n.relationship_id) <> 2 then
    raise exception 'FORBIDDEN';
  end if;
  if (
    select count(*) from public.negotiation_contributions c
    join public.relationship_members rm
      on rm.user_id = c.user_id and rm.relationship_id = n.relationship_id
    where c.negotiation_id = nid and c.approved_at is not null and c.revoked_at is null
      and c.consent_version = version and c.approved_brief is not null
  ) <> 2 then
    raise exception 'FORBIDDEN';
  end if;

  if action = 'fail' then
    update public.negotiations set status = 'READY', generation_id = null where id = nid;
    return '{}'::jsonb;
  end if;

  if action = 'claim' then
    update public.negotiations
    set status = 'GENERATING', generation_id = request_id, generation_started_at = now()
    where id = nid;

    use_context := coalesce(result->'reference_context' = 'true'::jsonb, true) and not exists (
      select from public.contribution_versions h
      join public.negotiation_contributions c using (negotiation_id, user_id)
      where h.negotiation_id = $3 and h.version = $4 and c.consent_version = $4
        and c.approved_at is not null and c.revoked_at is null
        and h.brief = c.approved_brief and not h.reference_context
    );

    for u in select user_id from public.relationship_members where relationship_id = n.relationship_id order by user_id loop
      signals := '[]';
      if use_context and exists (
        select 1 from private.memory_consents
        where owner_id = u and relationship_id is null and purpose = 'profile_memory'
          and enabled and 'profile_entries' = any(source_tables)
      ) then
        for m in
          select mem.id, mem.version, e.field, e.value
          from private.memory_units mem
          join private.memory_sources src on src.memory_id = mem.id and src.source_table = 'profile_entries'
          join private.profile_entries e on e.id = src.source_id
          where mem.owner_id = u and e.owner_id = u
            and mem.confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        loop
          signal := private.communication_signal(m.field, m.value);
          if signal is not null then
            signals := signals || jsonb_build_array(signal);
            refs := refs || jsonb_build_array(jsonb_build_object('id', m.id, 'version', m.version));
          end if;
        end loop;
      end if;

      select
        briefs || jsonb_build_array(
          jsonb_build_object('approved_brief', approved_brief)
          || case when share_with_peer then jsonb_build_object('share_with_peer', true, 'share_original', share_original) else '{}'::jsonb end
          || case when use_context then '{}'::jsonb else jsonb_build_object('reference_context', false) end
          || case when jsonb_array_length(signals) > 0 then jsonb_build_object('communication_signals', signals) else '{}'::jsonb end
        ),
        brief_refs || jsonb_build_array(
          jsonb_build_object('user_id', u, 'hash', encode(sha256(convert_to(approved_brief, 'UTF8')), 'hex'))
          || case when share_with_peer and share_original then jsonb_build_object('shared_original', true) else '{}'::jsonb end
        )
      into briefs, brief_refs
      from public.negotiation_contributions
      where negotiation_id = nid and user_id = u and consent_version = version
        and approved_at is not null and revoked_at is null;

      epochs := epochs || jsonb_build_object(
        u::text,
        coalesce((select epoch from private.processing_epochs where user_id = u), 0)
      );
    end loop;

    if use_context and (
      select count(*) from private.memory_consents c
      join private.membership_epochs e on e.relationship_id = c.relationship_id
      where c.relationship_id = n.relationship_id and purpose = 'space_memory'
        and enabled and c.membership_epoch = e.epoch
    ) = 2 then
      for m in
        select mem.id, mem.version, private.shared_memory_text(mem.id) content
        from private.memory_units mem
        where mem.scope_type = 'shared' and mem.relationship_id = n.relationship_id
          and mem.confirmation_state = 'confirmed' and private.memory_unit_valid(mem.id)
        order by mem.updated_at desc, mem.id limit 3
      loop
        shared := shared || jsonb_build_array(jsonb_build_object('content', m.content));
        refs := refs || jsonb_build_array(jsonb_build_object('id', m.id, 'version', m.version));
      end loop;
    end if;

    data := jsonb_build_object('briefs', briefs, 'shared_facts', shared);

    -- Attach private original_briefs opted into mediator context and record hashes.
    for pair in
      select r.pos, h.original_brief, h.brief
      from jsonb_array_elements(brief_refs) with ordinality r(item, pos)
      join public.contribution_versions h
        on h.user_id = (r.item->>'user_id')::uuid
       and h.negotiation_id = $3 and h.version = $4
       and h.reference_original and h.original_brief is not null
       and encode(sha256(convert_to(h.brief, 'UTF8')), 'hex') = r.item->>'hash'
    loop
      idx := pair.pos - 1;
      if data->'briefs'->idx->>'approved_brief' is distinct from pair.brief then
        raise exception 'STALE_CONTEXT';
      end if;
      data := jsonb_set(data, array['briefs', idx::text, 'original_brief'], to_jsonb(pair.original_brief));
      brief_refs := jsonb_set(
        brief_refs,
        array[idx::text, 'original_hash'],
        to_jsonb(encode(sha256(convert_to(pair.original_brief, 'UTF8')), 'hex'))
      );
    end loop;

    insert into private.negotiation_memory_snapshots(
      request_id, negotiation_id, owner_id, version, membership_epoch,
      processing_epochs, briefs, memories, expires_at, created_at
    )
    values (
      request_id, nid, actor, version,
      (select epoch from private.membership_epochs where relationship_id = n.relationship_id),
      epochs, brief_refs, refs, clock_timestamp() + interval '2 minutes', clock_timestamp()
    )
    on conflict on constraint negotiation_memory_snapshots_pkey do update
      set negotiation_id = excluded.negotiation_id,
          owner_id = excluded.owner_id,
          version = excluded.version,
          membership_epoch = excluded.membership_epoch,
          processing_epochs = excluded.processing_epochs,
          briefs = excluded.briefs,
          memories = excluded.memories,
          expires_at = excluded.expires_at;

    return data;
  end if;

  -- action = 'finish'
  if result is null
    or (result->'tasks' is not null and (jsonb_typeof(result->'tasks') <> 'array' or jsonb_array_length(result->'tasks') > 5))
    or (result->>'privacy_risk_flag')::boolean is distinct from false
  then
    raise exception 'INVALID_INPUT';
  end if;

  insert into public.proposals(
    negotiation_id, relationship_id, version, title, description, rationale_public, tasks_json
  )
  values (
    nid, n.relationship_id, version,
    result->>'title', result->>'description', result->>'rationale_public',
    coalesce(result->'tasks', '[]'::jsonb)
  )
  returning id into pid;

  update public.negotiations
  set status = 'PROPOSAL_PENDING', generation_id = null
  where id = nid;

  update private.negotiation_memory_snapshots
  set result_id = pid
  where negotiation_memory_snapshots.request_id = $5;

  perform private.record_context('proposal', pid, actor, n.relationship_id, '[]');
  for x in select * from jsonb_array_elements(s.memories) loop
    insert into private.context_dependencies(
      artifact_kind, artifact_id, dependency_kind, dependency_table, dependency_id, dependency_version
    )
    values ('proposal', pid, 'memory', 'memory_units', (x->>'id')::uuid, (x->>'version')::bigint);
  end loop;

  return jsonb_build_object('proposalId', pid);
end;
$$;

revoke all on function private.generation_action(text, uuid, uuid, integer, uuid, jsonb) from public, anon, authenticated;
grant execute on function private.generation_action(text, uuid, uuid, integer, uuid, jsonb) to service_role;
