-- 关系建议：记录上次分析时间，用于每日独立分析调度。
-- P0-01 修复（doc/PROJECT_REVIEW_2026-10-25.md）：原文件还包含
-- “update ai_permissions set enabled/auto_enabled = true”（强制开启所有存量授权），
-- 已移除——授权状态只能由用户操作产生；且该更新在调度器未就绪时会触发
-- review_runtime_guard 的 SCHEDULER_UNAVAILABLE，导致空库全量迁移失败。
begin;

alter table public.relationship_advice_settings
  add column if not exists last_analyzed_at timestamptz;

commit;
