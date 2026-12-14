-- A queue entry is a set of versioned IDs only. Rebuild the candidate
-- immediately before inference, and check it again on the no-card path.
begin;
set local lock_timeout='5s';

create function private.mango_care_batch(
  p_owner uuid, p_cooldown_hours integer, p_eval_cooldown_hours integer, p_limit integer
) returns jsonb
language sql stable security definer set search_path='' as $$
with opts as (
  select private.mango_companion_id() as mango,
    now()-interval '72 hours' as window_since,
    now()-make_interval(hours=>least(greatest(coalesce(p_cooldown_hours,72),1),720)) as card_since,
    now()-make_interval(hours=>least(greatest(coalesce(p_eval_cooldown_hours,24),1),720)) as eval_since
), eligible as materialized (
  select m.user_id,r.id as relationship_id,o.window_since,
    greatest(coalesce(ws.last_mango_source_at,'-infinity'::timestamptz),o.window_since) as signal_after
  from opts o cross join public.relationships r
  join public.relationship_members m on m.relationship_id=r.id
  left join private.user_worker_state ws on ws.user_id=m.user_id
  where r.is_companion and r.status='active' and m.user_id<>o.mango
    and (p_owner is null or m.user_id=p_owner)
    and not exists(select from public.deletion_requests d where d.user_id=m.user_id)
    and exists(select from private.memory_consents mc where mc.owner_id=m.user_id
      and mc.purpose='source_memory' and mc.relationship_id is null and mc.enabled)
    and not exists(select from public.relationship_wish_cards c where c.relationship_id=r.id
      and c.sender_id=o.mango and (c.created_at>=o.card_since or
        (c.kind='invitation' and c.status in ('sent','pending'))))
    and (ws.last_mango_evaluated_at is null or ws.last_mango_evaluated_at<=o.eval_since)
), notes as materialized (
  select e.user_id,n.id,n.created_at,n.mood,n.content,sr.revision
  from eligible e join public.private_notes n on n.owner_id=e.user_id and n.created_at>e.signal_after
  join private.source_revisions sr on sr.source_table='private_notes' and sr.source_id=n.id and not sr.deleted
  where private.memory_source_authorization('private_notes',n.id) is not null
), note_stats as (
  select user_id,max(created_at) as latest,
    bool_or(mood in ('有点累','难过','纠结','生气','委屈','tired','sad','anxious','angry','hurt','stressed')
      or coalesce(content,'') ~ '(好累|太累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁)') as distress
  from notes group by user_id
), todos as materialized (
  select e.user_id,p.id,p.created_at,p.content,sr.revision
  from eligible e join note_stats n on n.user_id=e.user_id
  join public.personal_items p on p.owner_id=e.user_id and p.kind='todo'
    and p.completed_at is null and p.created_at>=e.window_since
  join private.source_revisions sr on sr.source_table='personal_items' and sr.source_id=p.id and not sr.deleted
  where private.memory_source_authorization('personal_items',p.id) is not null
), qualified as (
  select e.user_id,e.relationship_id,greatest(n.latest,t.latest) as source_watermark
  from eligible e join note_stats n on n.user_id=e.user_id
  left join (select user_id,max(created_at) as latest,count(*) as total from todos group by user_id) t on t.user_id=e.user_id
  where n.distress or t.total>=3
  order by source_watermark desc,e.user_id
  limit least(greatest(coalesce(p_limit,5),1),30)
)
select coalesce(jsonb_agg(
  jsonb_build_object('user_id',q.user_id,'relationship_id',q.relationship_id,'source_watermark',q.source_watermark,
    'source_refs',n.refs||coalesce(t.refs,'[]'::jsonb))
  || case when p_owner is null then '{}'::jsonb else jsonb_build_object(
    'recent_emotions',n.body,'open_todos',coalesce(t.body,'[]'::jsonb),'recent_chat','[]'::jsonb) end
  order by q.source_watermark desc,q.user_id),'[]'::jsonb)
from qualified q
cross join lateral (
  select jsonb_agg(jsonb_build_object('table','private_notes','id',id,'revision',revision,
    'authorization',private.memory_source_authorization('private_notes',id)) order by created_at desc,id) refs,
    jsonb_agg(jsonb_build_object('id',id,'mood',mood,'content',left(content,200),'created_at',created_at,
      'revision',revision) order by created_at desc,id) filter(where p_owner is not null) body
  from (select * from notes where user_id=q.user_id order by created_at desc,id limit 8) x
) n
cross join lateral (
  select jsonb_agg(jsonb_build_object('table','personal_items','id',id,'revision',revision,
    'authorization',private.memory_source_authorization('personal_items',id)) order by created_at desc,id) refs,
    jsonb_agg(jsonb_build_object('id',id,'content',left(content,120),'created_at',created_at,
      'revision',revision) order by created_at desc,id) filter(where p_owner is not null) body
  from (select * from todos where user_id=q.user_id order by created_at desc,id limit 8) x
) t;
$$;

create or replace function public.list_mango_care_candidates(
  p_cooldown_hours integer default 72,p_eval_cooldown_hours integer default 24,p_limit integer default 5
) returns jsonb language sql stable security definer set search_path='' as $$
  select private.mango_care_batch(null,p_cooldown_hours,p_eval_cooldown_hours,p_limit);
$$;
drop function private.list_mango_care_candidates(integer,integer,integer);

create function public.read_mango_care_candidate(
  p_owner uuid,p_relationship uuid,p_source_watermark timestamptz,p_source_refs jsonb,
  p_cooldown_hours integer default 72,p_eval_cooldown_hours integer default 24
) returns jsonb language plpgsql security definer set search_path='' as $$
declare candidate jsonb;
begin
  perform private.lock_chat_owner(p_owner);
  candidate:=private.mango_care_batch(p_owner,p_cooldown_hours,p_eval_cooldown_hours,1)->0;
  if candidate is not null and (candidate->>'relationship_id')::uuid=p_relationship
    and (candidate->>'source_watermark')::timestamptz=p_source_watermark
    and candidate->'source_refs'=p_source_refs then return candidate;
  end if;
  return null;
end $$;

create or replace function public.send_mango_care_card(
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
  -- A previous delivery can be replayed, but a new one must still match
  -- the complete recent batch. Validity of each supplied row alone does not
  -- detect a missing source, a shifted watermark or an expired 72-hour window.
  if p_source_watermark <= worker_state.last_mango_source_at
     or public.read_mango_care_candidate(p_user,p_relationship,p_source_watermark,p_source_refs,
          p_cooldown_hours,p_eval_cooldown_hours) is null then
    raise exception 'STALE_CONTEXT';
  end if;

  insert into public.relationship_wish_cards (id, relationship_id, sender_id, recipient_id, public_content, kind)
  values (cid, p_relationship, mango, p_user, btrim(p_content), p_kind);
  perform private.mark_mango_care_evaluated(p_user, p_source_watermark);
  update private.user_worker_state set last_mango_card_id = cid, last_mango_card_source_at = p_source_watermark
  where user_id = p_user;
  return cid;
end;
$$;

drop function public.mark_mango_care_evaluated(uuid,timestamptz);
create function public.mark_mango_care_evaluated(
  p_owner uuid,p_relationship uuid,p_source_watermark timestamptz,p_source_refs jsonb,
  p_cooldown_hours integer default 72,p_eval_cooldown_hours integer default 24
) returns boolean language plpgsql security definer set search_path='' as $$
begin
  perform private.lock_ai_state();
  if public.read_mango_care_candidate(p_owner,p_relationship,p_source_watermark,p_source_refs,
      p_cooldown_hours,p_eval_cooldown_hours) is null then return false; end if;
  perform private.mark_mango_care_evaluated(p_owner,p_source_watermark);
  return true;
end $$;

revoke all on function private.mango_care_batch(uuid,integer,integer,integer)
  from public,anon,authenticated,service_role;
revoke all on function public.read_mango_care_candidate(uuid,uuid,timestamptz,jsonb,integer,integer),
  public.mark_mango_care_evaluated(uuid,uuid,timestamptz,jsonb,integer,integer)
  from public,anon,authenticated;
grant execute on function public.read_mango_care_candidate(uuid,uuid,timestamptz,jsonb,integer,integer),
  public.mark_mango_care_evaluated(uuid,uuid,timestamptz,jsonb,integer,integer) to service_role;
commit;
