-- Migrate historical mood labels to the 15 unified crayon mood names, tighten
-- public.drift_bottles to only accept those 15 moods, and align Mango proactive
-- care distress detection with the new mood set.
begin;
set local lock_timeout = '5s';

do $migration$
declare
  con record;
begin
  for con in
    select c.conname
    from pg_constraint c
    join pg_class t on t.oid = c.conrelid
    join pg_namespace n on n.oid = t.relnamespace
    where n.nspname = 'public'
      and t.relname = 'drift_bottles'
      and c.contype = 'c'
      and pg_get_constraintdef(c.oid) like '%mood%'
  loop
    execute format('alter table public.drift_bottles drop constraint %I', con.conname);
  end loop;
end $migration$;

update public.drift_bottles
set mood = case mood
  when '开心' then '肯定'
  when '兴奋' then '自豪'
  when '有点累' then '疲倦'
  when '疲惫' then '疲倦'
  when '难过' then '哭泣'
  when '委屈' then '做错事'
  when '害羞' then '想念'
  when '惊喜' then '期待'
  when '迷茫' then '纠结'
  when 'cpu烧了' then 'CPU烧了'
  else '平静'
end
where mood not in (
  '平静','肯定','期待','自豪','耍帅','想念','嘲笑','假笑',
  '做错事','纠结','疲倦','CPU烧了','哭泣','生气','愤怒'
);

alter table public.drift_bottles
  add constraint drift_bottles_mood_check check (
    mood in (
      '平静','肯定','期待','自豪','耍帅','想念','嘲笑','假笑',
      '做错事','纠结','疲倦','CPU烧了','哭泣','生气','愤怒'
    )
  );

-- Rename legacy mood labels on existing private_notes in place without bumping
-- updated_at, source_revisions, or re-triggering advice/memory outbox events.
alter table public.private_notes disable trigger user;
update public.private_notes
set mood = case mood
  when '开心' then '肯定'
  when '兴奋' then '自豪'
  when '有点累' then '疲倦'
  when '疲惫' then '疲倦'
  when 'tired' then '疲倦'
  when '难过' then '哭泣'
  when 'sad' then '哭泣'
  when '委屈' then '做错事'
  when 'hurt' then '做错事'
  when '害羞' then '想念'
  when '惊喜' then '期待'
  when '迷茫' then '纠结'
  when 'anxious' then '纠结'
  when 'angry' then '生气'
  when 'stressed' then 'CPU烧了'
  when 'cpu烧了' then 'CPU烧了'
  else mood
end
where mood in (
  '开心','兴奋','有点累','疲惫','tired','难过','sad','委屈','hurt',
  '害羞','惊喜','迷茫','anxious','angry','stressed','cpu烧了'
);
alter table public.private_notes enable trigger user;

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

revoke all on function private.mango_care_batch(uuid,integer,integer,integer)
  from public,anon,authenticated,service_role;

commit;
