-- Use observation time instead of event insertion order in advice batches.
begin;
set local lock_timeout='4s';

CREATE OR REPLACE FUNCTION public.advice_job_context(p_job uuid, p_token uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  j private.advice_jobs;

  sid uuid;
  emotions jsonb;
  brief boolean;
  allowed text[];
begin
  perform private.lock_ai_state();
  if private.advice_input_valid(p_job,p_token) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into j from private.advice_jobs where id=p_job;

  -- Preserve the per-job dispatch fence expected by enrichment and publish,
  -- with an empty personal-memory snapshot and no questionnaire dependency.
  if j.memory_snapshot is null then
    insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at)
    values(j.owner_id,j.relationship_id,'cross_user_advice','[]'::jsonb,least(j.lease_until,j.window_end))
    returning id into sid;
    update private.advice_jobs set memory_snapshot=sid where id=p_job;
  end if;

  select jsonb_agg(jsonb_build_object('content',n.content,'mood',n.mood) order by n.created_at,e.id) into emotions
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
  -- Offer only choices which can still be delivered to this recipient.
  -- The final publication function checks cooldown again under the write gate.
  select array(
    select a.action from private.advice_runtime cfg
    cross join unnest(array['offer_company','give_space','light_activity','gentle_check_in'])
      with ordinality as a(action,pos)
    where not exists(
      select 1 from private.advice_deliveries d
      where d.owner_id=j.owner_id and d.target_id=j.target_id
        and d.relationship_id=j.relationship_id and d.action=a.action
        and d.delivered_at > statement_timestamp() - make_interval(days => cfg.repeat_days)
    ) order by a.pos
  ) into allowed;
  return jsonb_build_object('emotions',emotions,'allowed_actions',allowed,
    'recipient_tone',case when brief then 'brief' else 'gentle' end);
end $function$;
revoke all on function public.advice_job_context(uuid,uuid) from public,anon,authenticated;
grant execute on function public.advice_job_context(uuid,uuid) to service_role;
commit;
