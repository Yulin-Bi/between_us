# Upstream PR #1 (`openJiuwen/agent-memory`)

- **Live GitCode Issue**: https://gitcode.com/openJiuwen/agent-memory/issues/532
- **Live GitCode PR**: https://gitcode.com/openJiuwen/agent-memory/pull/742 (base branch: `mem2.0`)
- **Branch**: `feat/pgvector-enhancements`
- **Conventional Commit**: `feat(memory): enhance PgVectorStore with extension_schema, native upsert, and ivfflat`

---

## Description & Motivation

In `openJiuwen/agent-memory` (`mem2.0`, `jiuwen_memory/storage/vector_impl/pgvector_vector.py`), production deployment against managed PostgreSQL / Supabase `pgvector` exposed three concrete gaps:

1. **Non-`public` extension schema (`extension_schema`)**: Existing table DDL, writes, index creation, and KNN SQL hardcode bare `vector(dim)`, `%s::vector`, `<=>`/`<->`/`<#>`, and `vector_*_ops`. In Supabase and managed PostgreSQL deployments where `pgvector` lives in a dedicated schema (such as `extensions`) outside the application role's `search_path`, queries fail with `type "vector" does not exist` or `operator does not exist`.
2. **Native atomic `upsert(scope, records)`**: `VectorStore.upsert()` is already preferred by `write_vector_index`, `ShardRoutedVectorStore`, and `CompositeStoreManager` (`ADD + UPDATE` authorization), but `PgVectorStore` previously raised `NotImplementedError` and forced multi-round-trip `insert`/`update` or `get` + `update/insert` fallbacks.
3. **`ivfflat` index support and index-mode-isolated KNN settings**: `docs/features/storage/F02-postgres-backend.md` noted missing `ivfflat` support, and `_apply_knn_settings()` unconditionally sent `SET LOCAL hnsw.*` even under `index_type="none"`.

This PR enhances `PgVectorStore` and `PgStoreBase._require_vector_extension` (100% backward compatible):
1. Adds optional `extension_schema: str | None = None` (`None` keeps existing SQL byte-for-byte unchanged; when set, emits quoted `"extensions".vector`, `OPERATOR("extensions".<op>)`, `"extensions".vector_*_ops`, `CREATE EXTENSION IF NOT EXISTS vector SCHEMA ...`, and verifies `pg_namespace` on pool init);
2. Implements native atomic `PgVectorStore.upsert()` via single-statement `INSERT ... ON CONFLICT (scope_org, scope_space, scope_user, scope_agent, scope_session, id) DO UPDATE` with pre-connect dimension validation and last-write-wins same-batch deduplication;
3. Adds `index_type="ivfflat"` (`ivfflat_lists`, `ivfflat_probes`, `ivfflat_max_probes`, `ivfflat.iterative_scan = strict_order`) and isolates `_apply_knn_settings()` per index mode (`hnsw` / `ivfflat` / `none`);
4. Adds 10 fast offline unit tests (`tests/unit/storage/test_pgvector_store.py`), updates factory/integration tests, and synchronizes `AGENTS.md`, `F02-postgres-backend.md`, and bilingual `storage.md` docs.

## Real-World Validation

Derived from the **知间（Between Us）** openJiuwen Innovation Competition finalist project (`创意才是未来队`) running live PostgreSQL 17 + `pgvector` HNSW (Supabase `extensions.vector` schema) with 1024-dim DashScope `text-embedding-v3` embeddings.

## Verification

```bash
ruff check jiuwen_memory/storage/_pg.py jiuwen_memory/storage/vector_impl/pgvector_vector.py tests/unit/storage/test_pgvector_store.py tests/unit/storage/test_store_factory.py tests/integration/storage/test_integration_postgres.py
pytest -m unit -vv --durations=20 tests/unit/storage/test_pgvector_store.py
```

- `ruff==0.16.8`: `All checks passed!`
- `test_pgvector_store.py`: `10 passed in 0.14s` (each test <= `0.01s`)
- Related storage & PostgreSQL profile unit regression: `111 passed, 2 skipped`
