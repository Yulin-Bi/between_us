-- Close the two remaining P1 openJiuwen architecture loops:
-- 1) Cross-domain & multi-period (up to 4 past reviews) enrichment for `CrossDomainRecapEngine`
--    strictly gated by `public.ai_permissions` consent for the companion scope.
-- 2) Postgres-backed persistence for `openjiuwen.extensions.context_evolver.ACEMemory` playbooks
--    (`private.ace_advice_playbooks`), `applied_rule_ids` tracking on `public.relationship_advice`,
--    and relationship-scoped `shared_memories` + `recent_feedback_reasons` enrichment for advice.
begin;

-- 1. Cross-domain + multi-period longitudinal recap enrichment (consent-preserving)
create or replace function public.review_job_cross_domain_enrichment(
  p_job uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  j public.review_jobs;
  companion_scope text;
  companion_allowed boolean := false;
  companion_records jsonb := '[]'::jsonb;
  prev_reviews jsonb := '[]'::jsonb;
begin
  select * into j
  from public.review_jobs
  where id = p_job
    and lease_token = p_token
    and status = 'running'
    and lease_until > now();

  if not found then
    return jsonb_build_object(
      'companion_scope', null,
      'companion_records', '[]'::jsonb,
      'previous_reviews', '[]'::jsonb
    );
  end if;

  if exists (select 1 from public.deletion_requests where user_id = j.owner_id) then
    return jsonb_build_object(
      'companion_scope', null,
      'companion_records', '[]'::jsonb,
      'previous_reviews', '[]'::jsonb
    );
  end if;

  companion_scope := case when j.scope = 'memo' then 'emotion' else 'memo' end;

  select exists (
    select 1
    from public.ai_permissions p
    where p.owner_id = j.owner_id
      and p.scope = companion_scope
      and p.enabled is true
  ) into companion_allowed;

  if companion_allowed then
    if companion_scope = 'emotion' then
      select coalesce(
        jsonb_agg(
          jsonb_build_object(
            'mood', n.mood,
            'content', left(n.content, 240),
            'created_at', n.created_at
          )
          order by n.created_at desc
        ),
        '[]'::jsonb
      )
      into companion_records
      from (
        select mood, content, created_at
        from public.private_notes
        where owner_id = j.owner_id
          and created_at >= j.period_start
          and created_at < j.period_end
        order by created_at desc
        limit 25
      ) n;
    else
      select coalesce(
        jsonb_agg(
          jsonb_build_object(
            'kind', p.kind,
            'content', left(p.content, 240),
            'completed', p.completed_at is not null,
            'created_at', p.created_at
          )
          order by p.created_at desc
        ),
        '[]'::jsonb
      )
      into companion_records
      from (
        select kind, content, completed_at, created_at
        from public.personal_items
        where owner_id = j.owner_id
          and created_at >= j.period_start
          and created_at < j.period_end
        order by created_at desc
        limit 25
      ) p;
    end if;
  end if;

  -- Multi-period longitudinal history: up to 4 most recent authorized reviews
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'title', r.title,
        'summary', left(r.summary, 320),
        'advice', r.advice,
        'scope', r.scope,
        'period_start', r.period_start,
        'period_end', r.period_end
      )
      order by r.period_end desc
    ),
    '[]'::jsonb
  )
  into prev_reviews
  from (
    select id, title, summary, advice, scope, period_start, period_end
    from public.personal_reviews
    where owner_id = j.owner_id
      and period_end <= j.period_start
      and private.context_allowed('personal_review', id, j.owner_id, j.scope || '_review') is true
    order by period_end desc, created_at desc
    limit 4
  ) r;

  return jsonb_build_object(
    'companion_scope', companion_scope,
    'companion_allowed', companion_allowed,
    'companion_records', companion_records,
    'previous_reviews', prev_reviews
  );
end $$;

-- 2. Track applied ACE strategy rule IDs on published relationship advice
alter table public.relationship_advice
  add column if not exists applied_rule_ids text[] not null default '{}';

drop function if exists public.publish_evolved_relationship_advice(uuid, uuid, text, text, text);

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
  s private.advice_input_snapshots;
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
  select * into s from private.advice_input_snapshots where id = p_job;
  if j.token = p_token and j.status = 'done' then
    return false;
  end if;
  if private.advice_input_valid(p_job, p_token) is not true or s.memory_snapshot is null then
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
        s.policy_version,
        clean_rules,
        s.window_start
      )
      returning id into mid;

      insert into private.advice_deliveries
      values (mid, j.owner_id, j.target_id, j.relationship_id, clean_action, clock_timestamp());

      select jsonb_agg(ref || jsonb_build_object('table', 'private_notes'))
        into x
        from jsonb_array_elements(j.sources) ref;
      perform private.record_context('relationship_advice', mid, j.target_id, j.relationship_id, x);
      perform private.attach_memory_context('relationship_advice', mid, s.memory_snapshot);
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

-- 3. Relationship-scoped shared_memories + recent feedback enrichment for advice engine
create or replace function public.advice_job_enrichment(
  p_job uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  j private.advice_jobs;
  shared_mems jsonb := '[]'::jsonb;
  recent_fb jsonb := '[]'::jsonb;
begin
  if private.advice_input_valid(p_job, p_token) is not true then
    return jsonb_build_object('shared_memories', '[]'::jsonb, 'recent_feedback', '[]'::jsonb);
  end if;
  select * into j from private.advice_jobs where id = p_job;

  select coalesce(
    jsonb_agg(left(m.mem_text, 160) order by m.updated_at desc),
    '[]'::jsonb
  )
  into shared_mems
  from (
    select private.shared_memory_text(mu.id) as mem_text, mu.updated_at
    from private.memory_units mu
    where mu.scope_type = 'shared'
      and mu.relationship_id = j.relationship_id
      and mu.confirmation_state = 'confirmed'
      and mu.lifecycle_state = 'active'
      and private.memory_unit_valid(mu.id) is true
    order by mu.updated_at desc
    limit 6
  ) m
  where m.mem_text is not null and btrim(m.mem_text) <> '';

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
      and ra.relationship_id = j.relationship_id
      and af.updated_at >= now() - interval '30 days'
    order by af.updated_at desc
    limit 5
  ) f;

  return jsonb_build_object(
    'shared_memories', shared_mems,
    'recent_feedback', recent_fb
  );
end $$;

-- 4. Postgres-backed ACE Playbook persistence (survives container restarts & redeploys)
create table if not exists private.ace_advice_playbooks (
  relationship_id uuid not null references public.relationships(id) on delete cascade,
  rule_id text not null,
  section text not null,
  content text not null,
  helpful integer not null default 0,
  harmful integer not null default 0,
  neutral integer not null default 0,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (relationship_id, rule_id)
);

revoke all on table private.ace_advice_playbooks from public, anon, authenticated;

create or replace function public.get_ace_playbook(
  p_relationship uuid
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', r.rule_id,
        'section', r.section,
        'content', r.content,
        'helpful', r.helpful,
        'harmful', r.harmful,
        'neutral', r.neutral,
        'created_at', r.created_at,
        'updated_at', r.updated_at
      )
      order by (r.helpful - r.harmful) desc, r.updated_at desc
    ),
    '[]'::jsonb
  )
  from private.ace_advice_playbooks r
  where r.relationship_id = p_relationship;
$$;

create or replace function public.save_ace_playbook(
  p_relationship uuid,
  p_rules jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  x jsonb;
  saved integer := 0;
begin
  if p_relationship is null or jsonb_typeof(p_rules) is distinct from 'array' then
    return 0;
  end if;
  if not exists (select 1 from public.relationships where id = p_relationship) then
    return 0;
  end if;

  delete from private.ace_advice_playbooks where relationship_id = p_relationship;

  for x in select * from jsonb_array_elements(p_rules) limit 20 loop
    if coalesce(btrim(x->>'id'), '') = '' or coalesce(btrim(x->>'content'), '') = '' then
      continue;
    end if;
    insert into private.ace_advice_playbooks (
      relationship_id,
      rule_id,
      section,
      content,
      helpful,
      harmful,
      neutral,
      created_at,
      updated_at
    )
    values (
      p_relationship,
      left(btrim(x->>'id'), 64),
      left(coalesce(nullif(btrim(x->>'section'), ''), 'action_strategy'), 32),
      left(btrim(x->>'content'), 200),
      greatest(coalesce((x->>'helpful')::integer, 0), 0),
      greatest(coalesce((x->>'harmful')::integer, 0), 0),
      greatest(coalesce((x->>'neutral')::integer, 0), 0),
      coalesce((x->>'created_at')::timestamptz, now()),
      coalesce((x->>'updated_at')::timestamptz, now())
    )
    on conflict (relationship_id, rule_id) do update
      set section = excluded.section,
          content = excluded.content,
          helpful = excluded.helpful,
          harmful = excluded.harmful,
          neutral = excluded.neutral,
          updated_at = excluded.updated_at;
    saved := saved + 1;
  end loop;

  return saved;
end $$;

create or replace function public.get_my_ace_playbook(
  p_relationship uuid
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select case
    when p_relationship is not null and private.is_member(p_relationship) then
      coalesce((
        select jsonb_agg(
          jsonb_build_object(
            'id', r.rule_id,
            'section', r.section,
            'content', r.content,
            'helpful', r.helpful,
            'harmful', r.harmful,
            'neutral', r.neutral,
            'created_at', r.created_at,
            'updated_at', r.updated_at
          )
          order by (r.helpful - r.harmful) desc, r.updated_at desc
        )
        from private.ace_advice_playbooks r
        where r.relationship_id = p_relationship
      ), '[]'::jsonb)
    else '[]'::jsonb
  end;
$$;

revoke all on function
  public.review_job_cross_domain_enrichment(uuid, uuid),
  public.publish_evolved_relationship_advice(uuid, uuid, text, text, text, text[]),
  public.advice_job_enrichment(uuid, uuid),
  public.get_ace_playbook(uuid),
  public.save_ace_playbook(uuid, jsonb),
  public.get_my_ace_playbook(uuid)
  from public, anon, authenticated;

grant execute on function
  public.review_job_cross_domain_enrichment(uuid, uuid),
  public.publish_evolved_relationship_advice(uuid, uuid, text, text, text, text[]),
  public.advice_job_enrichment(uuid, uuid),
  public.get_ace_playbook(uuid),
  public.save_ace_playbook(uuid, jsonb)
  to service_role;

grant execute on function
  public.get_my_ace_playbook(uuid)
  to authenticated, service_role;

commit;
