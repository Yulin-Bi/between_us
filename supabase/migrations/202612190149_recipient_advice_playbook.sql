-- 149. Feedback and the resulting ACE rules belong to one advice recipient.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

-- No recipient was recorded on legacy rules, including seed counters.
-- Discard only this derived state. Never infer its owner from the last voter.
-- Retire leases issued with a relationship-wide prompt before changing the key.
update private.advice_feedback_evolutions
   set status = 'pending', lease_token = null, lease_expires_at = null
 where status = 'running';
update private.advice_jobs set status = 'failed' where status = 'running';

lock table private.ace_advice_playbooks in access exclusive mode;
delete from private.ace_advice_playbooks;
alter table private.ace_advice_playbooks
  drop constraint ace_advice_playbooks_pkey,
  add column recipient_id uuid not null,
  add primary key (relationship_id, recipient_id, rule_id),
  add foreign key (relationship_id, recipient_id)
    references public.relationship_members(relationship_id, user_id) on delete cascade;
alter table private.ace_advice_playbooks enable row level security;
revoke all on private.ace_advice_playbooks from public, anon, authenticated, service_role;

-- Only the authenticated recipient and the validated job/feedback flows
-- below can obtain rules. No service endpoint accepts an arbitrary target.
drop function public.get_ace_playbook(uuid);
drop function public.save_ace_playbook(uuid,jsonb);
create function private.recipient_playbook(p_relationship uuid, p_recipient uuid)
returns jsonb language sql stable set search_path = '' as $$
  select coalesce(jsonb_agg(
    jsonb_build_object(
      'id', r.rule_id, 'section', r.section, 'content', r.content,
      'helpful', r.helpful, 'harmful', r.harmful, 'neutral', r.neutral,
      'created_at', r.created_at, 'updated_at', r.updated_at
    )
    order by (r.helpful - r.harmful) desc, r.updated_at desc, r.rule_id
  ), '[]'::jsonb)
  from private.ace_advice_playbooks r
  where r.relationship_id = p_relationship and r.recipient_id = p_recipient
    and not exists (select from public.deletion_requests d where d.user_id = p_recipient);
$$;
revoke all on function private.recipient_playbook(uuid,uuid) from public, anon, authenticated, service_role;

create or replace function public.get_my_ace_playbook(p_relationship uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select case when private.is_member(p_relationship)
    then private.recipient_playbook(p_relationship, auth.uid())
    else '[]'::jsonb end;
$$;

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
  -- Serialize updates to the same recipient, including feedback on different advice IDs.
  if exists (
    select 1 from private.advice_feedback_evolutions job
    join public.relationship_advice advice on advice.id = job.advice_id
    where advice.relationship_id = p_relationship and job.user_id = uid and job.status = 'running'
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
    'ace_playbook', private.recipient_playbook(p_relationship, uid),
    'reason', coalesce(f.reason,''), 'applied_rule_ids', coalesce(to_jsonb(a.applied_rule_ids),'[]'::jsonb),
    'suggestion_text', coalesce(a.advice,''));
end $$;

create or replace function public.finish_advice_feedback_evolution(p_advice uuid, p_user uuid, p_token uuid, p_rules jsonb)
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
  if jsonb_array_length(p_rules) > 20 then raise exception 'INVALID_PLAYBOOK'; end if;

  -- A malformed replacement must roll back, preserving the previous rules.
  if exists (
    select from jsonb_array_elements(p_rules) x
    where coalesce(length(btrim(x->>'id')),0) not between 1 and 64
       or coalesce(length(btrim(x->>'content')),0) not between 1 and 200
  ) then raise exception 'INVALID_PLAYBOOK'; end if;
  delete from private.ace_advice_playbooks
   where relationship_id = rid and recipient_id = p_user;
  insert into private.ace_advice_playbooks(
    relationship_id, recipient_id, rule_id, section, content,
    helpful, harmful, neutral, created_at, updated_at
  )
  select rid, p_user, btrim(x->>'id'),
    left(coalesce(nullif(btrim(x->>'section'),''),'action_strategy'),32),
    btrim(x->>'content'),
    greatest((x->>'helpful')::integer,0),
    greatest((x->>'harmful')::integer,0),
    greatest((x->>'neutral')::integer,0),
    coalesce((x->>'created_at')::timestamptz,now()),
    coalesce((x->>'updated_at')::timestamptz,now())
  from jsonb_array_elements(p_rules) x;

  update private.advice_feedback_evolutions set status = 'completed', lease_expires_at = null,
    evolved_at = clock_timestamp() where advice_id = p_advice and user_id = p_user;
end $$;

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
  refs jsonb;
  sid uuid;
  shared_mems jsonb := '[]'::jsonb;
  recent_fb jsonb := '[]'::jsonb;
begin
  perform private.lock_ai_state();
  if private.advice_input_valid(p_job, p_token) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into j from private.advice_jobs where id = p_job;

  sid := j.memory_snapshot;
  if sid is null then raise exception 'STALE_CONTEXT';end if;
  select coalesce(jsonb_agg(left(m.mem_text,160) order by m.updated_at desc,m.id),'[]'),
    coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)),'[]')
  into shared_mems,refs
  from (
    select private.shared_memory_text(mu.id) as mem_text, mu.updated_at,mu.id,mu.version
    from private.memory_units mu
    where mu.scope_type = 'shared'
      and mu.relationship_id = j.relationship_id
      and mu.confirmation_state = 'confirmed'
      and mu.lifecycle_state = 'active'
      and private.memory_unit_valid(mu.id) is true
    order by mu.updated_at desc,mu.id
    limit 6
  ) m
  where m.mem_text is not null and btrim(m.mem_text) <> '';

  -- The publish RPC already verifies and attaches this snapshot. Preserve
  -- earlier refs on repeated reads so a retry cannot drop a dependency.
  update private.memory_context_snapshots s set items=(
    select coalesce(jsonb_agg(distinct x),'[]') from jsonb_array_elements(s.items||refs) x
  ) where s.id=sid and s.owner_id=j.owner_id and s.relationship_id=j.relationship_id;
  if not found then raise exception 'STALE_CONTEXT';end if;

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
    where af.user_id = j.target_id and ra.target_user_id = j.target_id
      and ra.relationship_id = j.relationship_id
      and af.updated_at >= now() - interval '30 days'
    order by af.updated_at desc
    limit 5
  ) f;

  return jsonb_build_object(
    'recipient_id', j.target_id,
    'ace_playbook', private.recipient_playbook(j.relationship_id, j.target_id),
    'shared_memories', shared_mems,
    'recent_feedback', recent_fb
  );
end $$;

revoke all on function
  public.get_my_ace_playbook(uuid),
  public.claim_advice_feedback_evolution(uuid,uuid),
  public.finish_advice_feedback_evolution(uuid,uuid,uuid,jsonb),
  public.advice_job_enrichment(uuid,uuid)
  from public, anon, authenticated, service_role;
grant execute on function
  public.get_my_ace_playbook(uuid),
  public.claim_advice_feedback_evolution(uuid,uuid)
  to authenticated;
grant execute on function
  public.finish_advice_feedback_evolution(uuid,uuid,uuid,jsonb),
  public.advice_job_enrichment(uuid,uuid)
  to service_role;
notify pgrst, 'reload schema';
commit;
