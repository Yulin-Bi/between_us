-- Self-hosted PostgreSQL pgvector setup for openJiuwen LongTermMemory
-- Run via: psql "$DATABASE_URL" -f supabase/setup/memory-pgvector.sql
-- Kept under supabase/setup/ so portable PGlite unit tests in supabase/migrations/
-- stay extension-free.

create extension if not exists vector with schema extensions;

create schema if not exists private;

create table if not exists private.openjiuwen_memory_vectors (
  collection_name text not null,
  doc_id text not null,
  scope_id text not null default '',
  user_id text not null default '',
  unit_id uuid,
  scope_space text not null default '',
  scope_user text not null default '',
  scope_channel text not null default 'ledger',
  content text not null default '',
  embedding extensions.vector(1024) not null,
  metadata jsonb not null default '{}'::jsonb,
  salience double precision not null default 1.0,
  last_accessed_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (collection_name, doc_id)
);

alter table private.openjiuwen_memory_vectors
  add column if not exists unit_id uuid,
  add column if not exists scope_space text not null default '',
  add column if not exists scope_user text not null default '',
  add column if not exists scope_channel text not null default 'ledger';

create index if not exists openjiuwen_memory_vectors_scope_idx
  on private.openjiuwen_memory_vectors (collection_name, scope_id, user_id);

create index if not exists openjiuwen_memory_vectors_unit_id_idx
  on private.openjiuwen_memory_vectors (unit_id)
  where unit_id is not null;

create index if not exists openjiuwen_memory_vectors_scope_dims_idx
  on private.openjiuwen_memory_vectors (collection_name, scope_space, scope_user, scope_channel);

create index if not exists openjiuwen_memory_vectors_metadata_idx
  on private.openjiuwen_memory_vectors using gin (metadata jsonb_path_ops);

-- HNSW cosine distance index for fast hybrid semantic recall
create index if not exists openjiuwen_memory_vectors_embedding_hnsw_idx
  on private.openjiuwen_memory_vectors
  using hnsw (embedding extensions.vector_cosine_ops)
  with (m = 16, ef_construction = 64);

create table if not exists private.openjiuwen_vector_collections (
  collection_name text primary key,
  schema_json jsonb not null default '{}'::jsonb,
  metadata_json jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

-- Strictly restrict direct access to service_role (never exposed to anon/authenticated)
revoke all on table private.openjiuwen_memory_vectors from public, anon, authenticated;
revoke all on table private.openjiuwen_vector_collections from public, anon, authenticated;
grant all on table private.openjiuwen_memory_vectors to service_role;
grant all on table private.openjiuwen_vector_collections to service_role;
