-- 建议卡片加标题：AI 生成 {title, body} 格式，便于待办展示。
begin;
alter table public.relationship_advice
  add column if not exists title text not null default '';
commit;
