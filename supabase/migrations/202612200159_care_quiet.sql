-- Read and send both re-evaluate this batch under the existing write gate.
-- A refusal is a veto, not another positive signal or a new source of prompts.
begin;
set local lock_timeout='4s';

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
), window_notes as materialized (
  -- The original consent cutoff, membership and revocation rules still apply.
  -- Keep the full authorized window even when a previous evaluation advanced
  -- the signal cursor. A note need not be one of the eight prompt samples.
  select e.user_id,n.id,n.created_at,n.mood,n.content,sr.revision,
    case when sr.revision>1 then greatest(n.created_at,n.updated_at) else n.created_at end as intent_at
  from eligible e join public.private_notes n on n.owner_id=e.user_id and n.created_at>e.window_since
  join private.source_revisions sr on sr.source_table='private_notes' and sr.source_id=n.id and not sr.deleted
  where private.memory_source_authorization('private_notes',n.id) is not null
), intents as (
  -- Only an unambiguous affirmative note can restore care early. Negations and
  -- quoted/ambiguous fragments must not turn an existing refusal into consent.
  select user_id,intent_at,case
    when content !~ '[?？]' and compact ~ '^(我|现在|请|帮我|你|已经|从现在开始|想|希望|可以|麻烦){0,5}((解除|取消|关闭|退出)(免打扰|勿扰)(模式)?|(重新|继续|恢复|开启|打开|允许)(主动)?(关怀|关心我|关怀卡|给我发消息|给我发卡片)|(欢迎|可以)(再|继续|主动|来){0,4}(关心我|打扰我|给我发消息|给我发卡片|发消息给我))[了吧啦啊呀]*$' then 'resume'
    when compact ~ '(免打扰|勿扰|不(想|希望|愿意)(再)?被打扰|想(自己|一个人)静静|(不用|不必|不要|别|不想|不希望|不需要|不愿意|请勿|禁止|不允许|不可以|暂停|停止|关闭|取消|关掉|停掉)(你|再|来|主动|继续|给我|向我|对我|收到|接受|被|恢复|开启|重新|任何|推送|总是|一直|每天|进行|发送|发){0,6}(关心我|关怀|找我|打扰|消息|卡片|关怀卡|私信|提醒|推送|联系我|发卡))' then 'quiet'
    end as intent
  from window_notes
  cross join lateral (select regexp_replace(content,'[[:space:]，。！？、：；…,.!?:;　—-]+','','g') compact) x
), boundaries as (
  select user_id,max(intent_at) filter(where intent='quiet') as pause_at,
    max(intent_at) filter(where intent='resume') as resume_at
  from intents group by user_id
), active as materialized (
  -- A tie favors quiet. Don't re-activate old distress or unfinished tasks
  -- when care resumes. Both intents age out with the existing 72-hour window.
  select e.user_id,e.relationship_id,greatest(e.signal_after,b.resume_at) as signal_after
  from eligible e left join boundaries b on b.user_id=e.user_id
  where b.pause_at is null or b.resume_at>b.pause_at
), notes as materialized (
  select n.* from active e join window_notes n on n.user_id=e.user_id and n.created_at>e.signal_after
), note_stats as (
  select user_id,max(created_at) as latest,
    bool_or(mood in ('疲倦','哭泣','纠结','生气','愤怒','CPU烧了','做错事')
      or coalesce(content,'') ~ '(好累|太累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住|疲惫|烦躁)') as distress
  from notes group by user_id
), todos as materialized (
  select e.user_id,p.id,p.created_at,p.content,sr.revision
  from active e
  join public.personal_items p on p.owner_id=e.user_id and p.kind='todo'
    and p.completed_at is null and p.created_at>e.signal_after
  join private.source_revisions sr on sr.source_table='personal_items' and sr.source_id=p.id and not sr.deleted
  where private.memory_source_authorization('personal_items',p.id) is not null
), qualified as (
  select e.user_id,e.relationship_id,greatest(n.latest,t.latest) as source_watermark
  from active e left join note_stats n on n.user_id=e.user_id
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
