-- Synthetic owner only. The caller must wrap the fixture in BEGIN ... ROLLBACK.
do $care$
declare
  actor uuid:=gen_random_uuid();
  rid uuid;
  oldest uuid;
  ticket jsonb;
  refreshed jsonb;
  stamp timestamptz;
  txt text;
begin
  insert into auth.users(id) values(actor);
  perform set_config('request.jwt.claim.sub',actor::text,true);
  rid:=public.ensure_companion_space();
  perform public.set_memory_consent('source_memory',true,null,
    array['private_notes','personal_items'],now()-interval '7 days');
  -- Expired refusals do not silently become permanent opt-outs.
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
    values(actor,rid,'不要打扰我','平静',now()-interval '73 hours');
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
    values(actor,rid,'较早的普通记录','平静',now()-interval '48 hours') returning id into oldest;
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
    select actor,rid,'好累'||i,'疲倦',now()-make_interval(hours=>i) from generate_series(4,11)i;
  ticket:=private.mango_care_batch(actor,72,24,1)->0;
  stamp:=(ticket->>'source_watermark')::timestamptz;
  if jsonb_array_length(ticket->'source_refs') is distinct from 8
     or public.read_mango_care_candidate(actor,rid,stamp,ticket->'source_refs') is null
  then raise exception 'invalid initial care ticket'; end if;

  -- An edit below the page changes neither the watermark nor the eight sampled
  -- revisions. Both a pending inference and a pending send must be blocked.
  begin
    update public.private_notes set content=repeat('长',210)||' 不 希望，你再 打扰我。'
      where owner_id=actor and id=oldest;
    if public.read_mango_care_candidate(actor,rid,stamp,ticket->'source_refs') is not null
       or public.mark_mango_care_evaluated(actor,rid,stamp,ticket->'source_refs') is not false
    then raise exception 'quiet edit accepted on stale ticket'; end if;
    begin
      perform public.send_mango_care_card(actor,'message','辛苦啦，停下来歇一歇。',ticket->'source_refs',rid,stamp);
      raise exception 'send succeeded during quiet period';
    exception when raise_exception then
      if sqlerrm<>'STALE_CONTEXT' then raise; end if;
    end;
    raise sqlstate 'Z0026';
  exception when sqlstate 'Z0026' then null;
  end;

  -- A quiet request survives newer unrelated notes, new todos and a previous
  -- evaluation, even though it is older than the positive signal cursor.
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
    values(actor,rid,repeat('长',210)||'暂时别再发消息','平静',now()-interval '47 hours');
  insert into public.personal_items(owner_id,kind,content,created_at)
    select actor,'todo','未完成的工作'||i,now()-interval '6 hours' from generate_series(1,3)i;
  insert into private.user_worker_state(user_id,last_mango_evaluated_at,last_mango_source_at)
    values(actor,now()-interval '25 hours',now()-interval '26 hours')
    on conflict(user_id) do update set last_mango_evaluated_at=excluded.last_mango_evaluated_at,
      last_mango_source_at=excluded.last_mango_source_at;
  if private.mango_care_batch(actor,72,24,1)<>'[]'::jsonb then raise exception 'cursor bypass'; end if;
  foreach txt in array array['不要恢复关怀','可以恢复关怀吗？','“恢复关怀”','先别再给我发消息。'] loop
    insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
      values(actor,rid,txt,'平静',now()-interval '3 hours');
    if private.mango_care_batch(actor,72,24,1)<>'[]'::jsonb then raise exception 'ambiguous resume'; end if;
  end loop;

  -- An explicit new decision can end the pause, but never replays old distress.
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
    values(actor,rid,'请 恢复主动关怀。','平静',now()-interval '2 hours');
  if private.mango_care_batch(actor,72,24,1)<>'[]'::jsonb then raise exception 'stale signal replay'; end if;
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at)
    values(actor,rid,'有点累','疲倦',now()-interval '1 hour');
  refreshed:=private.mango_care_batch(actor,72,24,1)->0;
  if jsonb_array_length(refreshed->'source_refs') is distinct from 1 then raise exception 'resume failed'; end if;
  insert into public.private_notes(owner_id,relationship_id,content,mood)
    values(actor,rid,'不 要 恢复关怀！','疲倦');
  if private.mango_care_batch(actor,72,24,1)<>'[]'::jsonb then raise exception 'negated resume'; end if;

  -- A note outside the current grant must not suppress authorized todo care.
  perform public.set_memory_consent('source_memory',true,null,array['personal_items'],now()-interval '7 days');
  refreshed:=private.mango_care_batch(actor,72,24,1)->0;
  if jsonb_array_length(refreshed->'source_refs') is distinct from 3
      or refreshed->'recent_emotions' is distinct from '[]'::jsonb then raise exception 'grant boundary'; end if;
end $care$;
