-- 东京测试环境（qhrhbklpuwbzllmbqpsk）的建议流程测试数据。
-- 手动脚本：仅在需要联调「关系建议」流程时，通过 Supabase Dashboard SQL Editor
-- 或 psql 在测试环境执行；可重复运行（幂等）。
--
-- 绝对不要把这类数据脚本放进 supabase/migrations/ ——
-- 正式迁移链会在任何环境全量执行，清表/造假情绪/强制开权限都会伤害真实用户。
-- 背景：docs/reports/PROJECT_REVIEW_2026-10-25.md P0-01。
--
-- 涉及测试账号：
--   目标用户（接收建议）：56245574-df02-4eed-8807-5a90599f6c33
--   测试空间：0cf004d0-1ca5-4c3a-a549-1a4ad1846236
begin;

-- 1) 开启测试空间双方的关系建议（last_analyzed_at 置空让 worker 立即处理）。
insert into public.relationship_advice_settings(relationship_id, owner_id, enabled, last_analyzed_at)
select m.relationship_id, m.user_id, true, null
from public.relationship_members m
where m.relationship_id = '0cf004d0-1ca5-4c3a-a549-1a4ad1846236'
on conflict (relationship_id, owner_id)
do update set enabled = true, last_analyzed_at = null;

-- 2) 给来源方（非目标测试用户）插入一条负面情绪，让 AI 有内容可分析。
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

-- 3)（可选）不等待 worker，直接插入一条带标题的测试建议。
--    先清空旧测试建议避免重复堆积；truncate 只应出现在这种手动测试脚本里。
truncate public.relationship_advice;
insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice)
select m.relationship_id,
  (select m2.user_id from public.relationship_members m2
   where m2.relationship_id = m.relationship_id and m2.user_id <> m.user_id limit 1),
  m.user_id,
  '可以约TA出去散散心',
  '最近的记录里TA显得有些疲惫，找个轻松的下午一起出去走走吧。'
from public.relationship_members m
where m.user_id = '56245574-df02-4eed-8807-5a90599f6c33'
  and m.relationship_id = '0cf004d0-1ca5-4c3a-a549-1a4ad1846236';

commit;
