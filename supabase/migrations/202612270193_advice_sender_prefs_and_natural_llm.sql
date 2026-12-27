-- 0193: Upgrade cross-user relationship advice enrichment & dispatch fencing
-- for Plan 2 (authorized sender preferences + confirmed personal memories +
-- recipient recent titles dedup) with full revocation/staleness enforcement.
--
-- Privacy & isolation invariants preserved:
-- 1. `public.advice_job_context` is intentionally unchanged (returns only
--    `allowed_actions`, `emotions`, `recipient_tone`, `relationship_type`).
-- 2. `sender_preferences` reads ONLY sender A's (`j.owner_id`) non-suppressed,
--    non-archived `care`/`conflict`/`tone`/`avoid` entries when A has active
--    global `profile_memory` consent including `profile_entries` and no
--    pending deletion request. Never reads `focus`, never reads recipient B.
-- 3. `sender_memories` reads ONLY sender A's confirmed active personal
--    preference/pattern portraits (excluding `profile_entries` & `goal`) and
--    chat memories within strict 2A scope (global portraits, current space, or
--    A's active solo companion space) — never another two-person space.
-- 4. Every selected `sender_memories` unit is merged into
--    `private.memory_context_snapshots.items` alongside `shared_memories` and
--    attached via `private.attach_memory_context` on publish.
-- 5. `j.sender_pref_hash` binds A's preference consent + entry snapshot; any
--    in-flight edit, delete, suppression, consent toggle, memory forget/edit,
--    or chat-memory revoke immediately causes `check_advice_dispatch` to return
--    false and `publish_evolved_relationship_advice` to raise `STALE_CONTEXT`.

begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- 1. Additive preference-snapshot hash column & complete-inputs constraint
alter table private.advice_jobs
  add column if not exists sender_pref_hash text;

alter table private.advice_jobs
  drop constraint if exists advice_job_inputs_complete,
  add constraint advice_job_inputs_complete check (
    (window_start is not null and window_end is not null and recipient_epoch is not null
      and policy_version is not null and runtime_snapshot is not null and policy_hash is not null)
    or (status <> 'running' and window_start is null and window_end is null and scope_since is null
      and recipient_epoch is null and policy_version is null and runtime_snapshot is null
      and policy_hash is null and memory_snapshot is null and sender_pref_hash is null)
  );

-- Release `sender_pref_hash` alongside the other window inputs when recycling a
-- failed window after backoff. All existing eligibility/claiming logic is kept.
create or replace function public.claim_advice_job(p_limit integer default 50)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  cfg private.advice_runtime;
  c record;
  j private.advice_jobs;
  t timestamptz;
begin
  perform private.lock_ai_state();
  t := clock_timestamp();
  with expired as (
    update private.advice_jobs set status = 'failed'
    where status = 'running' and lease_until <= t
    returning event_ids
  )
  update private.advice_source_events
     set attempts = attempts + 1, retry_at = t + interval '5 minutes' * (attempts + 1)
   where processed_at is null and id in (select unnest(event_ids) from expired);

  select * into c from private.next_advice_candidate(p_limit, t);
  if not found then return null; end if;
  select * into strict cfg from private.advice_runtime;

  -- Keep a failed window reserved throughout backoff. Release only this
  -- window after fresh eligibility checks, in the replacement transaction.
  update private.advice_jobs
     set window_start = null,
         window_end = null,
         scope_since = null,
         recipient_epoch = null,
         policy_version = null,
         runtime_snapshot = null,
         policy_hash = null,
         memory_snapshot = null,
         sender_pref_hash = null
   where owner_id = c.subject
     and relationship_id = c.space_id
     and window_start = c.window_at
     and status = 'failed';

  insert into private.advice_jobs(
    relationship_id, owner_id, target_id, setting_epoch, membership_epoch,
    source_epoch, target_epoch, sources, event_ids, window_start, window_end,
    scope_since, recipient_epoch, policy_version, runtime_snapshot, policy_hash
  ) values (
    c.space_id, c.subject, c.recipient,
    coalesce((select epoch from private.advice_setting_epochs
      where relationship_id = c.space_id and owner_id = c.subject), 0),
    (select epoch from private.membership_epochs where relationship_id = c.space_id),
    coalesce((select epoch from private.processing_epochs where user_id = c.subject), 0),
    coalesce((select epoch from private.processing_epochs where user_id = c.recipient), 0),
    c.sources, c.events, c.window_at, c.window_at + make_interval(mins => cfg.window_minutes),
    c.since_at, coalesce((select epoch from private.advice_recipient_state
      where user_id = c.recipient and relationship_id = c.space_id), 0),
    cfg.policy_version, to_jsonb(cfg),
    (select md5(templates::text) from private.advice_policies where version = cfg.policy_version)
  ) returning * into j;
  return jsonb_build_object('id', j.id, 'token', j.token, 'relationship_id', j.relationship_id);
end $$;

revoke all on function public.claim_advice_job(integer)
  from public, anon, authenticated;
grant execute on function public.claim_advice_job(integer)
  to service_role;

-- 2. Private fingerprint helper for sender A's preference consent + entries.
--    Note: account-level pause in Between Us is represented by
--    `public.deletion_requests`; per-entry suppression is stored in
--    `private.memory_suppressions` (and archived preference memory units).
--    When `profile_memory` is off or missing, preference bodies are not read.
create or replace function private.advice_sender_pref_hash(p_owner uuid)
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  is_paused boolean;
  c_enabled boolean := false;
  c_version bigint := 0;
  c_has_entries boolean := false;
  entries_snap jsonb := '[]'::jsonb;
begin
  if p_owner is null then
    return null;
  end if;

  select exists (
    select 1 from public.deletion_requests d where d.user_id = p_owner
  ) into is_paused;

  select mc.enabled,
         mc.version,
         ('profile_entries' = any(mc.source_tables))
    into c_enabled, c_version, c_has_entries
    from private.memory_consents mc
   where mc.owner_id = p_owner
     and mc.relationship_id is null
     and mc.purpose = 'profile_memory';

  c_enabled := coalesce(c_enabled, false);
  c_version := coalesce(c_version, 0);
  c_has_entries := coalesce(c_has_entries, false);

  if not is_paused and c_enabled and c_has_entries then
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', pe.id,
          'field', pe.field,
          'value', pe.value,
          'revision', pe.revision,
          'updated_at', pe.updated_at
        )
        order by pe.field
      ),
      '[]'::jsonb
    )
      into entries_snap
      from private.profile_entries pe
     where pe.owner_id = p_owner
       and pe.field in ('care', 'conflict', 'tone', 'avoid')
       and btrim(coalesce(pe.value, '')) <> ''
       and not exists (
         select 1
           from private.memory_suppressions sup
          where sup.owner_id = p_owner
            and sup.source_table = 'profile_entries'
            and sup.source_id = pe.id
       )
       and not exists (
         select 1
           from private.memory_sources ms
           join private.memory_units mu on mu.id = ms.memory_id
          where ms.source_table = 'profile_entries'
            and ms.source_id = pe.id
            and ms.source_version = pe.revision
            and mu.owner_id = p_owner
            and mu.lifecycle_state = 'archived'
       );
  end if;

  return md5(
    jsonb_build_object(
      'paused', is_paused,
      'enabled', c_enabled,
      'version', c_version,
      'has_entries', c_has_entries,
      'entries', entries_snap
    )::text
  );
end $$;

revoke all on function private.advice_sender_pref_hash(uuid)
  from public, anon, authenticated, service_role;

-- Internal validator shared by enrichment retry, dispatch fence, and publish.
-- Verifies every shared and personal memory item attached to `j.memory_snapshot`.
create or replace function private.advice_memory_snapshot_valid(
  p_snapshot uuid,
  p_owner uuid,
  p_relationship uuid
) returns boolean
language sql
volatile
security definer
set search_path = ''
as $$
  select p_snapshot is not null
     and exists (
       select 1
         from private.memory_context_snapshots s
        where s.id = p_snapshot
          and s.owner_id = p_owner
          and s.relationship_id = p_relationship
          and s.expires_at > clock_timestamp()
          and not exists (
            select 1
              from jsonb_array_elements(s.items) item
             where not exists (
               select 1
                 from private.memory_units m
                where m.id = (item->>'id')::uuid
                  and m.version = (item->>'version')::bigint
                  and m.confirmation_state = 'confirmed'
                  and m.lifecycle_state = 'active'
                  and m.content is not null
                  and (m.valid_until is null or m.valid_until > clock_timestamp())
                  and private.memory_unit_valid(m.id) is true
                  and (
                    (
                      m.scope_type = 'shared'
                      and m.relationship_id = p_relationship
                      and exists (
                        select 1
                          from public.relationship_members rm
                         where rm.relationship_id = m.relationship_id
                           and rm.user_id = p_owner
                      )
                    )
                    or (
                      m.scope_type = 'personal'
                      and m.owner_id = p_owner
                      and not exists (
                        select 1
                          from public.deletion_requests d
                         where d.user_id = p_owner
                      )
                      and (
                        (
                          m.context_tag = 'chat'
                          and exists (
                            select 1
                              from private.chat_memory_settings g
                             where g.owner_id = p_owner
                               and g.enabled
                          )
                          and (
                            m.relationship_id = p_relationship
                            or private.is_companion_space_member(p_owner, m.relationship_id)
                          )
                          and private.chat_memory_allowed(m.id, p_owner, p_relationship) is true
                        )
                        or (
                          m.context_tag is distinct from 'chat'
                          and private.portrait_in_scope(m.id, p_owner, p_relationship, 'personal_chat') is true
                        )
                      )
                    )
                  )
             )
          )
     );
$$;

revoke all on function private.advice_memory_snapshot_valid(uuid, uuid, uuid)
  from public, anon, authenticated, service_role;

-- 3. Upgrade public.advice_job_enrichment with sender_preferences,
--    sender_memories (2A-scoped & snapshotted), and recipient recent_titles.
create or replace function public.advice_job_enrichment(
  p_job uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
volatile
as $$
declare
  j private.advice_jobs;
  shared_refs jsonb := '[]'::jsonb;
  sender_mem_refs jsonb := '[]'::jsonb;
  sid uuid;
  pref_hash text;
  shared_mems jsonb := '[]'::jsonb;
  sender_prefs jsonb := '[]'::jsonb;
  sender_mems jsonb := '[]'::jsonb;
  recent_fb jsonb := '[]'::jsonb;
  recent_titles jsonb := '[]'::jsonb;
  sender_paused boolean := false;
begin
  perform private.lock_ai_state();
  if private.advice_input_valid(p_job, p_token) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into j from private.advice_jobs where id = p_job;

  sid := j.memory_snapshot;
  if sid is null
     or private.advice_memory_snapshot_valid(sid, j.owner_id, j.relationship_id) is not true
  then
    raise exception 'STALE_CONTEXT';
  end if;

  pref_hash := private.advice_sender_pref_hash(j.owner_id);
  if j.sender_pref_hash is not null and j.sender_pref_hash is distinct from pref_hash then
    raise exception 'STALE_CONTEXT';
  end if;

  update private.advice_jobs
     set sender_pref_hash = pref_hash
   where id = p_job;

  select exists (
    select 1 from public.deletion_requests d where d.user_id = j.owner_id
  ) into sender_paused;

  -- Shared memories for this relationship space (up to 6)
  select coalesce(jsonb_agg(left(m.mem_text, 160) order by m.updated_at desc, m.id), '[]'::jsonb),
         coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version)), '[]'::jsonb)
    into shared_mems, shared_refs
    from (
      select private.shared_memory_text(mu.id) as mem_text, mu.updated_at, mu.id, mu.version
        from private.memory_units mu
       where mu.scope_type = 'shared'
         and mu.relationship_id = j.relationship_id
         and mu.confirmation_state = 'confirmed'
         and mu.lifecycle_state = 'active'
         and private.memory_unit_valid(mu.id) is true
       order by mu.updated_at desc, mu.id
       limit 6
    ) m
   where m.mem_text is not null and btrim(m.mem_text) <> '';

  -- Sender A's authorized personal preferences (care/conflict/tone/avoid only;
  -- never `focus`, never recipient B).
  if not sender_paused and exists (
    select 1
      from private.memory_consents mc
     where mc.owner_id = j.owner_id
       and mc.relationship_id is null
       and mc.purpose = 'profile_memory'
       and mc.enabled
       and 'profile_entries' = any(mc.source_tables)
  ) then
    select coalesce(
      jsonb_agg(
        jsonb_build_object('field', pe.field, 'value', left(btrim(pe.value), 160))
        order by pe.field
      ),
      '[]'::jsonb
    )
      into sender_prefs
      from private.profile_entries pe
     where pe.owner_id = j.owner_id
       and pe.field in ('care', 'conflict', 'tone', 'avoid')
       and btrim(coalesce(pe.value, '')) <> ''
       and not exists (
         select 1
           from private.memory_suppressions sup
          where sup.owner_id = j.owner_id
            and sup.source_table = 'profile_entries'
            and sup.source_id = pe.id
       )
       and not exists (
         select 1
           from private.memory_sources ms
           join private.memory_units mu on mu.id = ms.memory_id
          where ms.source_table = 'profile_entries'
            and ms.source_id = pe.id
            and ms.source_version = pe.revision
            and mu.owner_id = j.owner_id
            and mu.lifecycle_state = 'archived'
       );
  end if;

  -- Sender A's confirmed active personal memories (up to 6, strict 2A scope):
  --   * preference / pattern portraits (excluding `profile_entries` & `goal`)
  --     whose scope is global (null) or current space (`j.relationship_id`),
  --     verified by `memory_unit_valid` and `portrait_in_scope`.
  --   * chat long-term memories (`context_tag = 'chat'`) from current space OR
  --     A's active solo companion space, verified by `chat_memory_settings`,
  --     `memory_unit_valid`, and `chat_memory_allowed`.
  -- Never reads another two-person space.
  if not sender_paused then
    select coalesce(
             jsonb_agg(left(btrim(sm.content), 140) order by sm.prio, sm.updated_at desc, sm.id),
             '[]'::jsonb
           ),
           coalesce(
             jsonb_agg(jsonb_build_object('id', sm.id, 'version', sm.version)),
             '[]'::jsonb
           )
      into sender_mems, sender_mem_refs
      from (
        select mu.id,
               mu.version,
               mu.content,
               mu.updated_at,
               case
                 when mu.memory_type = 'preference'
                   or (mu.memory_type = 'pattern' and mu.context_tag = 'communication')
                 then 0
                 else 1
               end as prio
          from private.memory_units mu
         where mu.owner_id = j.owner_id
           and mu.scope_type = 'personal'
           and mu.confirmation_state = 'confirmed'
           and mu.lifecycle_state = 'active'
           and mu.content is not null
           and btrim(mu.content) <> ''
           and (mu.valid_until is null or mu.valid_until > clock_timestamp())
           and not exists (
             select 1
               from private.memory_sources ps
              where ps.memory_id = mu.id
                and ps.source_table = 'profile_entries'
           )
           and (
             (
               mu.context_tag = 'chat'
               and exists (
                 select 1
                   from private.chat_memory_settings g
                  where g.owner_id = j.owner_id
                    and g.enabled
               )
               and (
                 mu.relationship_id = j.relationship_id
                 or private.is_companion_space_member(j.owner_id, mu.relationship_id)
               )
               and private.memory_unit_valid(mu.id) is true
               and private.chat_memory_allowed(mu.id, j.owner_id, j.relationship_id) is true
             )
             or (
               mu.context_tag is distinct from 'chat'
               and mu.memory_type in ('preference', 'pattern')
               and (
                 mu.relationship_id is null
                 or mu.relationship_id = j.relationship_id
               )
               and private.memory_unit_valid(mu.id) is true
               and private.portrait_in_scope(mu.id, j.owner_id, j.relationship_id, 'personal_chat') is true
             )
           )
         order by prio, mu.updated_at desc, mu.id
         limit 6
      ) sm;
  end if;

  -- Merge both shared and personal memory refs into the job's snapshot.
  -- Preserve earlier refs on repeated reads so a retry cannot drop a dependency.
  update private.memory_context_snapshots s
     set items = (
       select coalesce(jsonb_agg(distinct x), '[]'::jsonb)
         from jsonb_array_elements(s.items || shared_refs || sender_mem_refs) x
     )
   where s.id = sid
     and s.owner_id = j.owner_id
     and s.relationship_id = j.relationship_id;
  if not found then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Recipient B's recent feedback in this space (last 30 days, up to 5)
  select coalesce(
    jsonb_agg(
      jsonb_build_object('feedback', f.feedback, 'reason', f.reason)
      order by f.updated_at desc
    ),
    '[]'::jsonb
  )
    into recent_fb
    from (
      select af.feedback, af.reason, af.updated_at
        from public.advice_feedback af
        join public.relationship_advice ra on ra.id = af.advice_id
       where af.user_id = j.target_id
         and ra.target_user_id = j.target_id
         and ra.relationship_id = j.relationship_id
         and af.updated_at >= now() - interval '30 days'
       order by af.updated_at desc
       limit 5
    ) f;

  -- Recipient B's recent advice titles in this space (last 30 days, up to 5)
  select coalesce(
    jsonb_agg(left(btrim(t.title), 40) order by t.created_at desc, t.id desc),
    '[]'::jsonb
  )
    into recent_titles
    from (
      select ra.id, ra.title, ra.created_at
        from public.relationship_advice ra
       where ra.relationship_id = j.relationship_id
         and ra.target_user_id = j.target_id
         and ra.created_at >= now() - interval '30 days'
         and btrim(coalesce(ra.title, '')) <> ''
       order by ra.created_at desc, ra.id desc
       limit 5
    ) t;

  return jsonb_build_object(
    'recipient_id', j.target_id,
    'ace_playbook', private.recipient_playbook(j.relationship_id, j.target_id),
    'shared_memories', shared_mems,
    'recent_feedback', recent_fb,
    'sender_preferences', sender_prefs,
    'sender_memories', sender_mems,
    'recent_titles', recent_titles
  );
end $$;

revoke all on function public.advice_job_enrichment(uuid, uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.advice_job_enrichment(uuid, uuid)
  to service_role;

-- 4. Upgrade public.check_advice_dispatch to fence both sender_pref_hash and
--    every shared/personal memory unit in `j.memory_snapshot`.
create or replace function public.check_advice_dispatch(p_job uuid, p_token uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.lock_ai_state();
  return private.advice_input_valid(p_job, p_token) is true
    and exists (
      select 1
        from private.advice_jobs j
       where j.id = p_job
         and j.token = p_token
         and j.memory_snapshot is not null
         and (
           j.sender_pref_hash is null
           or j.sender_pref_hash = private.advice_sender_pref_hash(j.owner_id)
         )
         and private.advice_memory_snapshot_valid(j.memory_snapshot, j.owner_id, j.relationship_id) is true
         and cardinality(j.event_ids) between 3 and 10
         and (
           select count(*)
             from private.advice_source_events e
            where e.id = any(j.event_ids)
              and e.processed_at is null
         ) = cardinality(j.event_ids)
    );
end $$;

revoke all on function public.check_advice_dispatch(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.check_advice_dispatch(uuid, uuid)
  to service_role;

-- 5. Upgrade public.publish_evolved_relationship_advice to enforce
--    sender_pref_hash and snapshot item validity atomically before publishing.
create or replace function public.publish_evolved_relationship_advice(
  p_job uuid,
  p_token uuid,
  p_action text,
  p_title text,
  p_body text,
  p_applied_rule_ids text[] default '{}'
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  j private.advice_jobs;
  cfg private.advice_runtime;
  mid uuid;
  x jsonb;
  clean_action text := coalesce(btrim(p_action), 'none');
  clean_title text := btrim(coalesce(p_title, ''));
  clean_body text := btrim(coalesce(p_body, ''));
  clean_rules text[] := coalesce(p_applied_rule_ids, '{}'::text[]);
begin
  perform private.lock_ai_state();
  select * into j from private.advice_jobs where id = p_job;
  if j.token = p_token and j.status = 'done' then
    return false;
  end if;
  if private.advice_input_valid(p_job, p_token) is not true
     or j.memory_snapshot is null
     or (
       j.sender_pref_hash is not null
       and j.sender_pref_hash is distinct from private.advice_sender_pref_hash(j.owner_id)
     )
     or private.advice_memory_snapshot_valid(j.memory_snapshot, j.owner_id, j.relationship_id) is not true
  then
    raise exception 'STALE_CONTEXT';
  end if;
  if clean_action not in ('none', 'offer_company', 'give_space', 'light_activity', 'gentle_check_in') then
    raise exception 'INVALID_SIGNAL';
  end if;

  select * into cfg from private.advice_runtime;
  if clean_action <> 'none' then
    if length(clean_title) not between 1 and 40 or length(clean_body) not between 1 and 500 then
      raise exception 'INVALID_ADVICE';
    end if;
    if not exists (
      select 1
      from private.advice_deliveries d
      where d.owner_id = j.owner_id
        and d.target_id = j.target_id
        and d.relationship_id = j.relationship_id
        and d.action = clean_action
        and d.delivered_at > clock_timestamp() - make_interval(days => cfg.repeat_days)
    ) then
      insert into public.relationship_advice (
        relationship_id,
        source_user_id,
        target_user_id,
        title,
        advice,
        policy_version,
        applied_rule_ids,
        created_at
      )
      values (
        j.relationship_id,
        j.owner_id,
        j.target_id,
        clean_title,
        clean_body,
        j.policy_version,
        clean_rules,
        j.window_start
      )
      returning id into mid;

      insert into private.advice_deliveries
      values (mid, j.owner_id, j.target_id, j.relationship_id, clean_action, clock_timestamp());

      select jsonb_agg(ref || jsonb_build_object('table', 'private_notes'))
        into x
        from jsonb_array_elements(j.sources) ref;
      perform private.record_context('relationship_advice', mid, j.target_id, j.relationship_id, x);
      perform private.attach_memory_context('relationship_advice', mid, j.memory_snapshot);
    end if;
  end if;

  update private.advice_source_events
     set processed_at = clock_timestamp()
   where id = any(j.event_ids);

  insert into public.relationship_advice_settings (relationship_id, owner_id, enabled, last_analyzed_at)
  values (j.relationship_id, j.owner_id, true, clock_timestamp())
  on conflict (relationship_id, owner_id) do update
    set last_analyzed_at = excluded.last_analyzed_at;

  update private.advice_jobs
     set status = 'done',
         result_id = mid
   where id = p_job;

  return mid is not null;
end $$;

revoke all on function public.publish_evolved_relationship_advice(uuid, uuid, text, text, text, text[])
  from public, anon, authenticated;
grant execute on function public.publish_evolved_relationship_advice(uuid, uuid, text, text, text, text[])
  to service_role;

notify pgrst, 'reload schema';
commit;
