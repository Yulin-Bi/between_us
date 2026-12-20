begin;
set local statement_timeout='10s';
set local lock_timeout='2s';
do $qa$
declare
 a uuid:=gen_random_uuid(); b uuid:=gen_random_uuid(); rid uuid:=gen_random_uuid();
 x uuid:=gen_random_uuid(); y uuid:=gen_random_uuid(); z uuid:=gen_random_uuid();
 token uuid; saved jsonb; until_at timestamptz; revision bigint;
begin
 if has_function_privilege('anon','public.submit_advice_feedback(uuid,text,text)','execute')
    or not has_function_privilege('authenticated','public.submit_advice_feedback(uuid,text,text)','execute')
    or has_function_privilege('authenticated','public.advice_job_context(uuid,uuid)','execute') then
   raise exception 'feedback privileges changed';
 end if;
 insert into auth.users(id) values(a),(b);
 insert into public.relationships(id,created_by,name,type) values(rid,a,'qa-feedback','friend');
 insert into public.relationship_members(relationship_id,user_id) values(rid,a),(rid,b);
 insert into public.relationship_advice(id,relationship_id,source_user_id,target_user_id,title,advice,applied_rule_ids)
 select id,rid,a,b,'synthetic','private example',array['seed_1','seed_1','seed_3'] from unnest(array[x,y,z]) id;
 perform set_config('request.jwt.claim.sub',b::text,true);
 insert into public.advice_feedback(advice_id,user_id,feedback,policy_version) values(z,b,'helpful','legacy-v1');
 token:=(public.claim_advice_feedback_evolution(z,rid)->>'token')::uuid;
 if token is null then raise exception 'missing legacy lease';end if;
 perform public.submit_advice_feedback(x,'not_helpful','too_generic');
 saved:=public.get_my_ace_playbook(rid);
 if not saved @> '[{"id":"seed_1","helpful":1,"harmful":1},{"id":"ace_too_generic"}]'::jsonb
    or not public.claim_advice_feedback_evolution(x,rid) @> '{"duplicate":true,"vote":"not_helpful"}'::jsonb
    or saved::text like '%private example%' then raise exception 'vote lost';end if;
 begin
   perform public.finish_advice_feedback_evolution(z,b,token,'[]'::jsonb);
   raise exception 'accepted stale lease';
 exception when raise_exception then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
 perform public.submit_advice_feedback(y,'not_helpful','too_generic');
 perform public.submit_advice_feedback(x,'helpful','offensive');
 saved:=public.get_my_ace_playbook(rid);
 if not saved @> '[{"id":"seed_1","helpful":2,"harmful":1},{"id":"ace_too_generic"}]'::jsonb
    or exists(select from private.advice_recipient_state where user_id=b and pause_until is not null)
 then raise exception 'other vote not preserved';end if;
 perform public.submit_advice_feedback(y,'not_now');
 select pause_until,epoch into until_at,revision from private.advice_recipient_state where user_id=b and relationship_id=rid;
 perform public.submit_advice_feedback(y,'not_now');
 if until_at is null or until_at<now()+interval '6 days' or not exists (
   select from private.advice_recipient_state where user_id=b and relationship_id=rid and epoch=revision and pause_until=until_at
 ) then raise exception 'pause retry';end if;
 perform public.submit_advice_feedback(y,'helpful');
 saved:=public.get_my_ace_playbook(rid);
 if not saved @> '[{"id":"seed_1","helpful":3,"harmful":0,"neutral":0}]'::jsonb or jsonb_array_length(saved)<>3
   or not exists(select from private.advice_recipient_state where user_id=b and relationship_id=rid and pause_until=until_at)
 then raise exception 'correction drift';end if;
 perform set_config('request.jwt.claim.sub',a::text,true);
 if public.get_my_ace_playbook(rid)<>'[]'::jsonb then raise exception 'recipient leak';end if;
 begin
   perform public.submit_advice_feedback(x,'helpful');
   raise exception 'accepted peer vote';
 exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise;end if;end;
end $qa$;
rollback;
select '29 feedback atomicity, recipient, replay, correction and stale leases OK';
