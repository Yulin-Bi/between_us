-- 测试数据：开启关系建议 + 给对方插入情绪记录，触发真实 AI 分析。
begin;

-- 开启测试空间双方的关系建议，last_analyzed_at 置空让 worker 立即处理。
insert into public.relationship_advice_settings(relationship_id, owner_id, enabled, last_analyzed_at)
select m.relationship_id, m.user_id, true, null
from public.relationship_members m
where m.relationship_id = '0cf004d0-1ca5-4c3a-a549-1a4ad1846236'
on conflict (relationship_id, owner_id)
do update set enabled = true, last_analyzed_at = null;

-- 给对方（非测试用户）插入一条负面情绪，让 AI 有内容可分析。
insert into public.private_notes(id, relationship_id, owner_id, content, mood, created_at)
select gen_random_uuid(), m.relationship_id, m.user_id,
  '最近工作压力好大，每天加班到很晚，感觉整个人都很疲惫，心情也有点低落。好像很久没有好好放松过了。',
  '疲惫',
  now() - interval '2 hours'
from public.relationship_members m
where m.relationship_id = '0cf004d0-1ca5-4c3a-a549-1a4ad1846236'
  and m.user_id <> '56245574-df02-4eed-8807-5a90599f6c33'
  and not exists(
    select 1 from public.private_notes pn
    where pn.owner_id = m.user_id
      and pn.relationship_id = m.relationship_id
      and pn.created_at > now() - interval '7 days'
  );

commit;
