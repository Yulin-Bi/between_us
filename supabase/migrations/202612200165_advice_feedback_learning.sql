-- Apply feedback and fixed recipient preferences in a single authenticated write.
begin;
set local lock_timeout='4s';
select private.lock_ai_state();

CREATE OR REPLACE FUNCTION public.submit_advice_feedback(p_advice uuid, p_feedback text, p_reason text DEFAULT NULL::text)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare a public.relationship_advice;uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();select * into a from public.relationship_advice where id=p_advice;
 if uid is null or not found or a.target_user_id<>uid or not private.is_member(a.relationship_id)
  or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 if p_feedback is null or p_feedback not in ('helpful','not_helpful','not_now') or
  (p_reason is not null and p_reason not in ('too_generic','not_relevant','offensive')) then raise exception 'INVALID_FEEDBACK';end if;
 if p_feedback='helpful' then p_reason:=null;end if;
 -- Identical retries do not extend a pause or invalidate another job.
 if exists (
   select 1 from public.advice_feedback f
   join private.advice_feedback_evolutions e using(advice_id,user_id)
   where f.advice_id=p_advice and f.user_id=uid and f.feedback=p_feedback
     and f.reason is not distinct from p_reason and e.status='completed'
     and e.feedback=f.feedback and e.reason=coalesce(f.reason,'')
 ) then return; end if;
 insert into public.advice_feedback(advice_id,user_id,feedback,reason,policy_version) values(p_advice,uid,p_feedback,p_reason,a.policy_version)
 on conflict(advice_id,user_id) do update set feedback=excluded.feedback,reason=excluded.reason,updated_at=clock_timestamp();
 -- Explicit receiver requests affect delivery to that receiver only, never A's memory.
 insert into private.advice_recipient_state(user_id,relationship_id,pause_until)
 values(uid,a.relationship_id,case when p_reason='offensive' then clock_timestamp()+interval '14 days' when p_feedback='not_now' then clock_timestamp()+interval '7 days' end)
 on conflict(user_id,relationship_id) do update set epoch=advice_recipient_state.epoch+1,
  pause_until=greatest(advice_recipient_state.pause_until,excluded.pause_until);

 -- A pre-upgrade writer cannot replace this recipient's newer playbook.
 update private.advice_feedback_evolutions e
    set status='pending',lease_token=null,lease_expires_at=null
   from public.relationship_advice prev
  where prev.id=e.advice_id and prev.relationship_id=a.relationship_id
    and prev.target_user_id=uid and e.user_id=uid and e.status='running';
 insert into private.advice_feedback_evolutions(advice_id,user_id,feedback,reason,status,evolved_at)
 values(p_advice,uid,p_feedback,coalesce(p_reason,''),'completed',clock_timestamp())
 on conflict(advice_id,user_id) do update
   set feedback=excluded.feedback,reason=excluded.reason,status='completed',
       lease_token=null,lease_expires_at=null,evolved_at=excluded.evolved_at;

 -- Each current vote contributes at most once per applied rule. Use the
 -- recipient's fixed preferences only, never advice text or client rule IDs.
 with votes as materialized (
   select f.feedback,f.reason,r.applied_rule_ids
   from public.relationship_advice r
   join public.advice_feedback f on f.advice_id=r.id and f.user_id=uid
   join private.advice_feedback_evolutions e using(advice_id,user_id)
   join public.relationship_members m on m.relationship_id=r.relationship_id and m.user_id=uid
   where r.target_user_id=uid and r.relationship_id=a.relationship_id
     and f.updated_at>=m.joined_at and e.status='completed'
     and e.feedback=f.feedback and e.reason=coalesce(f.reason,'')
 ), templates(rule_id,section,content,reason) as (values
   ('seed_1','tone','建议语气始终温和简短、零说教感，用「可以试试 / 顺手…」代替「你应该 / 必须」。',null::text),
   ('seed_2','privacy','绝不透露触发方任何具体情绪原文、具体疲惫原因或私密事件，只给出自然轻巧的关心行动。',null),
   ('seed_3','action_strategy','优先提出 10 分钟内可完成、无压力的小行动（如倒杯温水、一起散步、留一点安静空间）。',null),
   ('ace_too_generic','action_strategy','给出一个具体、容易做到的小行动，避免笼统建议。','too_generic'),
   ('ace_not_relevant','timing','先看时机是否合适，给彼此留出改天再做的选择。','not_relevant'),
   ('ace_offensive','tone','保持简短和温和，不说教，不催促回复。','offensive')
 ), rules as (
   select coalesce(p.rule_id,t.rule_id) as rule_id,t.section,t.content,t.reason
   from templates t left join lateral (
     select b.rule_id from private.ace_advice_playbooks b
      where b.relationship_id=a.relationship_id and b.recipient_id=uid
        and t.reason is not null and b.content=t.content
      order by b.created_at,b.rule_id limit 1
   ) p on true
 ), active as (
   -- Only an empty playbook starts with the default seeds. A legacy
   -- recipient with a custom playbook may never have used those seeds.
   select t.* from rules t where (t.reason is null and not exists (
     select from private.ace_advice_playbooks p where p.relationship_id=a.relationship_id and p.recipient_id=uid
   )) or (t.reason is null and exists (
     select from private.ace_advice_playbooks p where p.relationship_id=a.relationship_id
       and p.recipient_id=uid and p.rule_id=t.rule_id
   )) or exists (
     select from votes v where v.feedback='not_helpful' and v.reason=t.reason
   )
 ), retired as (
   delete from private.ace_advice_playbooks p
   where p.relationship_id=a.relationship_id and p.recipient_id=uid
     and exists(select from templates t where t.reason is not null and t.content=p.content)
     and not exists(select from active r where r.rule_id=p.rule_id)
 )
 insert into private.ace_advice_playbooks as prior
   (relationship_id,recipient_id,rule_id,section,content,helpful,harmful,neutral)
 select a.relationship_id,uid,r.rule_id,r.section,r.content,
    1+count(*) filter(where v.feedback='helpful'),
    count(*) filter(where v.feedback='not_helpful'),
    count(*) filter(where v.feedback='not_now')
 from active r left join votes v on r.rule_id=any(v.applied_rule_ids)
 group by r.rule_id,r.section,r.content
 on conflict(relationship_id,recipient_id,rule_id) do update
    set helpful=excluded.helpful,harmful=excluded.harmful,neutral=excluded.neutral,updated_at=clock_timestamp()
    where (prior.helpful,prior.harmful,prior.neutral)
       is distinct from (excluded.helpful,excluded.harmful,excluded.neutral);
end $function$;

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
  select exists(select 1
    from public.advice_feedback f join public.relationship_advice a on a.id=f.advice_id
   where f.user_id=j.target_id and a.relationship_id=j.relationship_id
     and a.target_user_id=j.target_id and f.feedback='not_helpful' and f.reason='offensive'
     and f.updated_at>now()-interval '30 days') into brief;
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

CREATE OR REPLACE FUNCTION public.publish_relationship_advice(p_job uuid, p_token uuid, p_signal jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare j private.advice_jobs;cfg private.advice_runtime;a text;tone text;texts jsonb;mid uuid;x jsonb;
begin
 perform private.lock_ai_state();select * into j from private.advice_jobs where id=p_job;
 if j.token=p_token and j.status='done' then return false;end if;
 if private.advice_input_valid(p_job,p_token) is not true or j.memory_snapshot is null then raise exception 'STALE_CONTEXT';end if;
 if jsonb_typeof(p_signal) is distinct from 'object' or (select array_agg(key order by key) from jsonb_object_keys(p_signal) key) is distinct from array['action','shouldSuggest','tone']::text[]
  or jsonb_typeof(p_signal->'shouldSuggest') is distinct from 'boolean' or p_signal->>'action' is null or p_signal->>'action' not in ('none','offer_company','give_space','light_activity')
  or p_signal->>'tone' is null or p_signal->>'tone' not in ('gentle','brief') or ((p_signal->>'shouldSuggest')::boolean)=(p_signal->>'action'='none') then raise exception 'INVALID_SIGNAL';end if;
 select * into cfg from private.advice_runtime;a:=p_signal->>'action';tone:=p_signal->>'tone';
 if exists(select 1 from public.advice_feedback f join public.relationship_advice ad on ad.id=f.advice_id where f.user_id=j.target_id and ad.relationship_id=j.relationship_id and ad.target_user_id=j.target_id and f.feedback='not_helpful' and f.reason='offensive' and f.updated_at>now()-interval '30 days') then tone:='brief';end if;
 if a<>'none' and not exists(select 1 from private.advice_deliveries d where d.owner_id=j.owner_id and d.target_id=j.target_id and d.relationship_id=j.relationship_id and d.action=a and d.delivered_at>clock_timestamp()-make_interval(days=>cfg.repeat_days)) then
  texts:=private.advice_template(a,tone);
  insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice,policy_version,created_at)
   values(j.relationship_id,j.owner_id,j.target_id,texts->>'title',texts->>'body',j.policy_version,j.window_start) returning id into mid;
  insert into private.advice_deliveries values(mid,j.owner_id,j.target_id,j.relationship_id,a,clock_timestamp());
  select jsonb_agg(ref||jsonb_build_object('table','private_notes')) into x from jsonb_array_elements(j.sources) ref;
  perform private.record_context('relationship_advice',mid,j.target_id,j.relationship_id,x);
  perform private.attach_memory_context('relationship_advice',mid,j.memory_snapshot);
 end if;
 update private.advice_source_events set processed_at=clock_timestamp() where id=any(j.event_ids);
 insert into public.relationship_advice_settings(relationship_id,owner_id,enabled,last_analyzed_at) values(j.relationship_id,j.owner_id,true,clock_timestamp())
 on conflict(relationship_id,owner_id) do update set last_analyzed_at=excluded.last_analyzed_at;
 update private.advice_jobs set status='done',result_id=mid where id=p_job;
 return mid is not null;
end $function$;

commit;
