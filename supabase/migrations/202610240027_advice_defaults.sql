-- A-04 后续：默认开启所有自动回顾；关系建议加独立分析调度字段。
begin;

-- 默认开启所有自动回顾（开发阶段，直接改存量数据）。
update public.ai_permissions set enabled = true, auto_enabled = true;
update public.ai_permissions
  set next_run_at = now() - interval '1 hour'
  where next_run_at is null;

-- 关系建议：记录上次分析时间，用于每日独立分析调度。
alter table public.relationship_advice_settings
  add column if not exists last_analyzed_at timestamptz;

commit;
