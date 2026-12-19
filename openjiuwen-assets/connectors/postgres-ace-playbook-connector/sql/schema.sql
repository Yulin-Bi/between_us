-- Production PostgreSQL DDL for PostgreSQL ACE Playbook Connector
CREATE TABLE IF NOT EXISTS public.ace_playbooks (
  workspace_id TEXT PRIMARY KEY,
  rules_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ace_playbooks_updated_at
  ON public.ace_playbooks (updated_at DESC);
