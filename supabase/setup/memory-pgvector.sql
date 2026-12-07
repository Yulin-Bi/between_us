-- Hosted Supabase PostgreSQL pgvector setup for openJiuwen LongTermMemory
-- Run in Supabase SQL Editor or via: psql "$DATABASE_URL" -f supabase/setup/memory-pgvector.sql
-- Kept under supabase/setup/ (alongside review-cron.sql and memory-cron.sql) so
-- portable PGlite unit tests in supabase/migrations/ stay extension-free.

create extension if not exists vector with schema extensions;

create schema if not exists private;

create table if not exists private.openjiuwen_memory_vectors (
  collection_name text not null,
  doc_id text not null,
  scope_id text not null default '',
  user_id text not null default '',
  content text not null default '',
  embedding extensions.vector(1024) not null,
  metadata jsonb not null default '{}'::jsonb,
  salience double precision not null default 1.0,
  last_accessed_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (collection_name, doc_id)
);

create index if not exists openjiuwen_memory_vectors_scope_idx
  on private.openjiuwen_memory_vectors (collection_name, scope_id, user_id);

create index if not exists openjiuwen_memory_vectors_metadata_idx
  on private.openjiuwen_memory_vectors using gin (metadata);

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
