-- 测试数据：给测试用户插入一条关系建议，验证备忘页展示。
insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, advice)
select
  m.relationship_id,
  (select m2.user_id from public.relationship_members m2
   where m2.relationship_id = m.relationship_id and m2.user_id <> m.user_id limit 1),
  m.user_id,
  '最近TA的情绪记录里有一些疲惫。也许可以找个轻松的下午，带TA去外面散散心，不用聊太严肃的话题。'
from public.relationship_members m
where m.user_id = '56245574-df02-4eed-8807-5a90599f6c33'
  and m.relationship_id = '0cf004d0-1ca5-4c3a-a549-1a4ad1846236'
on conflict do nothing;
