-- Keep the existing claim, snapshot and quota checks. Supply context only to
-- the service that successfully claims a generation, never to replay callers.
begin;
set local lock_timeout = '4s';

create or replace function public.start_negotiation_generation(
  actor uuid, nid uuid, version int, request_id uuid, expected_attempts int default 0
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  n public.negotiations;
  data jsonb;
  usage private.ai_usage;
  charge private.negotiation_charges;
  is_recovery boolean;
begin
  perform private.lock_ai_state();
  select * into n from public.negotiations where id = nid;
  if actor is null or request_id is null or not found
    or not exists (select from public.relationship_members where relationship_id=n.relationship_id and user_id=actor)
    or exists (select from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id
               where r.relationship_id=n.relationship_id) then raise exception 'FORBIDDEN'; end if;
  select * into charge from private.negotiation_charges q where q.owner_id=actor and q.request_id=$4;
  if found then
    if charge.negotiation_id<>nid or charge.version<>version then raise exception 'CONFLICT'; end if;
    return jsonb_build_object('existing',true);
  end if;
  if n.current_version is distinct from version or n.expires_at <= clock_timestamp() then raise exception 'CONFLICT'; end if;
  if expected_attempts is distinct from (select count(*)::int from private.negotiation_charges q
      where q.negotiation_id=nid and q.version=$3) then raise exception 'CONFLICT'; end if;
  perform private.reconcile_negotiation(nid);
  -- Rebuild all consent and memory snapshots under a fresh fencing token.
  data := private.generation_action('claim',actor,nid,version,request_id);
  if coalesce((data->>'existing')::boolean,false) then return data; end if;
  update private.negotiation_charges q set recoverable=false
    where q.negotiation_id=nid and q.version=$3 and q.recoverable;
  is_recovery := found;
  if not is_recovery then
    insert into private.ai_usage(user_id,calls,last_call) values(actor,0,now()-interval '1 minute') on conflict do nothing;
    select * into usage from private.ai_usage u where u.user_id=actor and u.day=current_date for update;
    if usage.calls>=30 or usage.last_call>now()-interval '5 seconds' then raise exception 'RATE_LIMITED'; end if;
    update private.ai_usage u set calls=u.calls+1,last_call=now() where u.user_id=actor and u.day=current_date;
  end if;
  insert into private.negotiation_charges(owner_id,request_id,negotiation_id,version,recovery)
    values(actor,request_id,nid,version,is_recovery);
  -- Only the public proposal immediately preceding a revision in this same
  -- negotiation can guide it. No old contribution, draft, or vote identity.
  return data || jsonb_strip_nulls(jsonb_build_object(
    'topic', n.topic,
    'previous_proposal', (
      select jsonb_build_object('title', p.title, 'description', left(p.description,400))
      from public.proposals p
      where p.relationship_id=n.relationship_id and p.negotiation_id=n.id
        and p.version=n.current_version-1 and p.status='invalidated'
        and exists (select from public.proposal_votes v where v.proposal_id=p.id and v.decision='revise')
      order by p.created_at desc,p.id limit 1
    )
  ));
end $$;
revoke all on function public.start_negotiation_generation(uuid,uuid,int,uuid,int) from public,anon,authenticated;
grant execute on function public.start_negotiation_generation(uuid,uuid,int,uuid,int) to service_role;

-- Count new authorized tasks independently of mood notes. Use the same
-- evaluation watermark for both sources so old tasks cannot re-trigger care.
create or replace function private.mango_care_batch(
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
    bool_or(mood in ('疲倦','哭泣','纠结','生气','愤怒','CPU烧了','做错事')
      or coalesce(content,'') ~ '(好累|太累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁)') as distress
  from notes group by user_id
), todos as materialized (
  select e.user_id,p.id,p.created_at,p.content,sr.revision
  from eligible e
  join public.personal_items p on p.owner_id=e.user_id and p.kind='todo'
    and p.completed_at is null and p.created_at>e.signal_after
  join private.source_revisions sr on sr.source_table='personal_items' and sr.source_id=p.id and not sr.deleted
  where private.memory_source_authorization('personal_items',p.id) is not null
), qualified as (
  select e.user_id,e.relationship_id,greatest(n.latest,t.latest) as source_watermark
  from eligible e left join note_stats n on n.user_id=e.user_id
  left join (select user_id,max(created_at) as latest,count(*) as total from todos group by user_id) t on t.user_id=e.user_id
  where n.distress or t.total>=3
  order by source_watermark desc,e.user_id
  limit least(greatest(coalesce(p_limit,5),1),30)
)
select coalesce(jsonb_agg(
  jsonb_build_object('user_id',q.user_id,'relationship_id',q.relationship_id,'source_watermark',q.source_watermark,
    'source_refs',coalesce(n.refs,'[]'::jsonb)||coalesce(t.refs,'[]'::jsonb))
  || case when p_owner is null then '{}'::jsonb else jsonb_build_object(
    'recent_emotions',coalesce(n.body,'[]'::jsonb),'open_todos',coalesce(t.body,'[]'::jsonb),
    -- Only fetch previous outgoing care cards on a fresh per-owner read.
    -- They are used locally to avoid repeats, never replayed verbatim to the model.
    'recent_cards',coalesce((
      select jsonb_agg(jsonb_build_object('kind',c.kind,'status',c.status,'content',c.public_content)
                       order by c.created_at desc,c.id)
      from (select w.id,w.kind,w.status,w.public_content,w.created_at
            from public.relationship_wish_cards w
            where w.relationship_id=q.relationship_id and w.recipient_id=q.user_id
              and w.sender_id=private.mango_companion_id() and w.status <> 'withdrawn'
            order by w.created_at desc,w.id limit 3) c
    ),'[]'::jsonb)) end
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

revoke all on function private.mango_care_batch(uuid,integer,integer,integer)
  from public,anon,authenticated,service_role;

commit;
