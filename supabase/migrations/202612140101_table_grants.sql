-- Reapply the original client contract on installations where public tables
-- inherited ALL at creation. Keep role defaults and unrelated tables intact.
begin;
set local lock_timeout = '5s';

revoke all privileges on table
  public.personal_items,
  public.ai_permissions,
  public.contribution_versions,
  public.personal_reviews,
  public.private_insights,
  public.review_jobs,
  public.review_runtime
from public, anon, authenticated;

-- 007 and 088. Ownership, timestamps, revision and next_occurrence_id
-- are assigned by PostgreSQL. Completing a recurring todo goes through
-- toggle_personal_todo, which also creates the next occurrence.
grant select, delete on table public.personal_items to authenticated;
grant insert (id, kind, content, completed_at, due_at, repeat_rule),
      update (kind, content, completed_at, due_at, repeat_rule)
  on table public.personal_items to authenticated;

-- 008, 009, 010 and 017. RLS continues to enforce row visibility.
grant select, delete on table public.private_insights, public.personal_reviews to authenticated;
grant select on table public.ai_permissions, public.contribution_versions,
  public.review_jobs, public.review_runtime to authenticated;

-- BYPASSRLS alone does not grant the worker access to its deletion queue.
grant select on table public.deletion_requests to service_role;

notify pgrst, 'reload schema';
commit;
