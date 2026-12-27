-- A relationship suggestion may only use relationship-scoped inputs. The
-- private questionnaire is not a recipient preference, and must never reach
-- the model that writes to a different user's inbox.
begin;
set local lock_timeout='3s';
select private.lock_ai_state();

-- Block publication of outstanding jobs issued with the old input contract.
-- Leave delivery history intact. A retry must obtain a fresh job/context.
update private.advice_jobs j set status='failed'
from private.advice_input_snapshots s
where j.id=s.id and j.status='running'
  and (s.preference_version is not null or cardinality(j.event_ids)>10);
update private.memory_context_snapshots m
set expires_at=least(m.expires_at,clock_timestamp())
from private.advice_input_snapshots s
where s.memory_snapshot=m.id and m.scene='cross_user_advice'
  and m.items<>'[]'::jsonb and m.expires_at>clock_timestamp();

create or replace function public.advice_job_context(p_job uuid,p_token uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  j private.advice_jobs;
  s private.advice_input_snapshots;
  sid uuid;
  emotions jsonb;
  brief boolean;
begin
  perform private.lock_ai_state();
  if private.advice_input_valid(p_job,p_token) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into j from private.advice_jobs where id=p_job;
  select * into s from private.advice_input_snapshots where id=p_job;
  -- Preserve the per-job dispatch fence expected by enrichment and publish,
  -- with an empty personal-memory snapshot and no questionnaire dependency.
  if s.memory_snapshot is null then
    insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at)
    values(j.owner_id,j.relationship_id,'cross_user_advice','[]'::jsonb,least(j.lease_until,s.window_end))
    returning id into sid;
    update private.advice_input_snapshots set memory_snapshot=sid,preference_version=null where id=p_job;
  end if;

  select jsonb_agg(jsonb_build_object('content',n.content,'mood',n.mood) order by e.id) into emotions
    from private.advice_source_events e
    join public.private_notes n on n.id=e.source_id and n.revision=e.revision
   where e.id=any(j.event_ids) and e.processed_at is null
     and n.owner_id=j.owner_id and n.relationship_id=j.relationship_id;
  if coalesce(jsonb_array_length(emotions),0) not between 3 and 10
     or jsonb_array_length(emotions)<>cardinality(j.event_ids) then
    raise exception 'STALE_CONTEXT';
  end if;
  if length(emotions::text)>30000 then raise exception 'CONTEXT_TOO_LARGE';end if;
  select count(*)>=3 into brief
    from public.advice_feedback f join public.relationship_advice a on a.id=f.advice_id
   where f.user_id=j.target_id and a.relationship_id=j.relationship_id
     and f.feedback='not_helpful' and f.updated_at>now()-interval '14 days';
  return jsonb_build_object('emotions',emotions,
    'recipient_tone',case when brief then 'brief' else 'gentle' end);
end $$;
revoke all on function public.advice_job_context(uuid,uuid) from public,anon,authenticated;
grant execute on function public.advice_job_context(uuid,uuid) to service_role;

-- Strategy lookup and a rejected first draft can finish after the grant
-- changes. Fence both model calls without sending another copy of the notes.
create function public.check_advice_dispatch(p_job uuid,p_token uuid)
returns boolean language plpgsql security definer set search_path='' as $$
begin
  perform private.lock_ai_state();
  return private.advice_input_valid(p_job,p_token) is true and exists(
    select from private.advice_input_snapshots s join private.advice_jobs j using(id)
    where s.id=p_job and s.memory_snapshot is not null
      and cardinality(j.event_ids) between 3 and 10
      and (select count(*) from private.advice_source_events e
           where e.id=any(j.event_ids) and e.processed_at is null)=cardinality(j.event_ids)
  );
end $$;
revoke all on function public.check_advice_dispatch(uuid,uuid) from public,anon,authenticated;
grant execute on function public.check_advice_dispatch(uuid,uuid) to service_role;
notify pgrst, 'reload schema';
commit;
