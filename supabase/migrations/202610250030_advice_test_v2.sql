-- 清旧建议，插入带标题的新测试数据；重置分析时间让 worker 重新跑。
truncate public.relationship_advice;
insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice)
select m.relationship_id,
  (select m2.user_id from public.relationship_members m2 where m2.relationship_id = m.relationship_id and m2.user_id <> m.user_id limit 1),
  m.user_id,
  '可以约TA出去散散心',
  '最近的记录里TA显得有些疲惫，找个轻松的下午一起出去走走吧。'
from public.relationship_members m
where m.user_id = '56245574-df02-4eed-8807-5a90599f6c33'
  and m.relationship_id = '0cf004d0-1ca5-4c3a-a549-1a4ad1846236';
update public.relationship_advice_settings set last_analyzed_at = null;
