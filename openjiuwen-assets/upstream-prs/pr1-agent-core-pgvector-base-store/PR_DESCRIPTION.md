# Upstream PR #1 (`openJiuwen/agent-memory`)

- **Live GitCode Issue**: https://gitcode.com/openJiuwen/agent-memory/issues/532
- **Live GitCode PR**: https://gitcode.com/openJiuwen/agent-memory/pull/742 (base branch: `mem2.0`, commit `9190dafc`)
- **Commit**: `9190dafc`
- **Branch**: `feat/pgvector-enhancements`
- **Conventional Commit**: `feat(memory): enhance PgVectorStore with extension_schema, native upsert, and ivfflat`
- **Upstream Verification Note**: 本目录沿用历史路径 `pr1-agent-core-pgvector-base-store/` 以兼容既有文档与外链引用；实际有效上游贡献已核验对应 `openJiuwen/agent-memory`（`mem2.0`）Issue `#532` 与 PR `#742`（Commit `9190dafc`），原已关闭旧 PR（`openJiuwen/agent-core#4259`）遗留的 `pg_vector_store.py` / `test_pg_vector_store.py` 过时代码快照已移除，完整代码变更以上游 PR `#742` 提交 `9190dafc` 为准。

---

## Description & Motivation

In `openJiuwen/agent-memory` (`mem2.0`, `jiuwen_memory/storage/vector_impl/pgvector_vector.py`), production deployment against managed PostgreSQL / Supabase `pgvector` exposed three concrete gaps:

1. **Non-`public` extension schema (`extension_schema`)**: Existing table DDL, writes, index creation, and KNN SQL hardcode bare `vector(dim)`, `%s::vector`, `<=>`/`<->`/`<#>`, and `vector_*_ops`. In Supabase and managed PostgreSQL deployments where `pgvector` lives in a dedicated schema (such as `extensions`) outside the application role's `search_path`, queries fail with `type "vector" does not exist` or `operator does not exist`.
2. **Native atomic `upsert(scope, records)`**: `VectorStore.upsert()` is already preferred by `write_vector_index`, `ShardRoutedVectorStore`, and `CompositeStoreManager` (`ADD + UPDATE` authorization), but `PgVectorStore` previously raised `NotImplementedError` and forced multi-round-trip `insert`/`update` or `get` + `update/insert` fallbacks.
3. **`ivfflat` index support and index-mode-isolated KNN settings**: `docs/features/storage/F02-postgres-backend.md` noted missing `ivfflat` support, and `_apply_knn_settings()` unconditionally sent `SET LOCAL hnsw.*` even under `index_type="none"`.

This PR enhances `PgVectorStore` and `PgStoreBase._require_vector_extension` (100% backward compatible):
1. Adds optional `extension_schema: str | None = None` (`None` keeps existing SQL byte-for-byte unchanged; when set, emits quoted `"extensions".vector`, `OPERATOR("extensions".<op>)`, `"extensions".vector_*_ops`, `CREATE EXTENSION IF NOT EXISTS vector SCHEMA ...`, and verifies `pg_namespace` on pool init);
2. Implements native atomic `PgVectorStore.upsert()` via single-statement `INSERT ... ON CONFLICT (scope_org, scope_space, scope_user, scope_agent, scope_session, id) DO UPDATE` with pre-connect dimension validation and last-write-wins same-batch deduplication;
3. Adds `index_type="ivfflat"` (`ivfflat_lists`, `ivfflat_probes`, `ivfflat_max_probes`, `ivfflat.iterative_scan = relaxed_order` with `WITH relaxed_results AS MATERIALIZED (...) ORDER BY _dist + 0` explicit re-ordering, empty-table auto-index deferral, and post-load `PgVectorStore.build_index(rebuild=...)`) and isolates `_apply_knn_settings()` per index mode (`hnsw` / `ivfflat` / `none`);
4. Adds offline unit tests (`tests/unit/storage/test_pgvector_store.py`), updates factory and real-PostgreSQL integration tests (`test_pgvector_ivfflat_post_load_index_search_and_recall` verifying `pg_indexes`, `EXPLAIN` index scan + outer sort, `search()`, `recall()`, and `build_index(rebuild=True)`), and synchronizes `AGENTS.md`, `F02-postgres-backend.md`, and bilingual `storage.md` docs.

## Real-World Validation

Derived from the **知间（Between Us）** openJiuwen Innovation Competition finalist project (`创意才是未来队`) running live PostgreSQL + `pgvector 0.8.0` HNSW (Supabase `extensions.vector` schema) with 1024-dim DashScope `text-embedding-v3` embeddings and `gte-rerank-v2` reranking.

## Verification

```bash
ruff check jiuwen_memory/storage/_pg.py jiuwen_memory/storage/vector_impl/pgvector_vector.py tests/unit/storage/test_pgvector_store.py tests/unit/storage/test_store_factory.py tests/integration/storage/test_integration_postgres.py
pytest -m unit -vv --durations=20 tests/unit/storage/test_pgvector_store.py
```

- `ruff==0.16.8`: `All checks passed!`
- `test_pgvector_store.py`: `10 passed` (offline unit suite, including empty-table IVFFlat deferral, `build_index(rebuild=True)`, `relaxed_order`, and `MATERIALIZED` CTE re-ordering)
- Real PostgreSQL 15 + `pgvector 0.8.0` integration verification: `test_pgvector_ivfflat_post_load_index_search_and_recall` and `test_pgvector_upsert_inserts_updates_and_preserves_scope_isolation` passed across both `public` and custom `extensions` (`search_path=public`) schemas and all 3 metrics (`COSINE`, `L2`, `IP`)
