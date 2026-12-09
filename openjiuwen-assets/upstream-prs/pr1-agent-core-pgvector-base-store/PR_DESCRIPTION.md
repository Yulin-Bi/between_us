# Upstream PR #1 (`openJiuwen-ai/agent-core`)

- **Live GitCode Issue**: https://gitcode.com/openJiuwen/agent-core/issues/2606
- **Live GitCode PR**: https://gitcode.com/openJiuwen/agent-core/pull/4259 (base branch: `develop`)
- **Branch**: `feat/pg-vector-store-base`
- **Conventional Commit**: `feat(store): add PGVectorStore implementing BaseVectorStore for LongTermMemory`

---

## Description & Motivation

In `openjiuwen.core.foundation.store`:
- `openjiuwen/core/foundation/store/vector_fields/pg_fields.py` (`PGVectorField`, supporting HNSW & IVFFlat) already exists;
- `openjiuwen/core/foundation/store/vector/` provides `ChromaVectorStore`, `MilvusVectorStore`, and `GaussVectorStore`, **but has no `PGVectorStore` implementing `BaseVectorStore`**.

Meanwhile, `openjiuwen.core.retrieval.vector_store.pg_store.PGVectorStore` inherits from `retrieval.vector_store.base.VectorStore`, not `foundation.store.BaseVectorStore`. As a result, `LongTermMemory.register_store(vector_store=...)` cannot directly connect to PostgreSQL / Supabase `pgvector` out of the box.

This PR adds `openjiuwen/core/foundation/store/vector/pg_vector_store.py`:
1. Implements all abstract methods of `BaseVectorStore` over `sqlalchemy.ext.asyncio.AsyncEngine` (`asyncpg`);
2. Integrates directly with existing `PGVectorField` to generate deterministic HNSW / IVFFlat index DDL (`build_index_ddl`);
3. Supports `cosine`, `l2`, and `ip` distance metrics, indexed `scope_id`/`user_id` filters, and arbitrary JSONB `@>` metadata filters;
4. Validates SQL identifiers against strict `^[A-Za-z_][A-Za-z0-9_]*$` to prevent injection and supports custom schema / extension namespaces (e.g., Supabase's `extensions.vector`).

## Real-World Validation

Production-verified in the **知间（Between Us）** openJiuwen Innovation Competition finalist project (`创意才是未来队`) against live PostgreSQL 15 + `pgvector` HNSW (Supabase Tokyo) with 1024-dim DashScope `text-embedding-v3` embeddings and `LongTermMemory` semantic retrieval.

## Proposed File Changes

- Add `openjiuwen/core/foundation/store/vector/pg_vector_store.py` (source: [pg_vector_store.py](pg_vector_store.py))
- Add `tests/unit_tests/core/foundation/store/test_pg_vector_store.py` (source: [test_pg_vector_store.py](test_pg_vector_store.py))

## Test Plan

```bash
uv run pytest tests/unit_tests/core/foundation/store/test_pg_vector_store.py -v
```
