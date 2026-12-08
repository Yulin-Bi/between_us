from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

PR1_ROOT = Path(__file__).resolve().parent
if str(PR1_ROOT) not in sys.path:
    sys.path.insert(0, str(PR1_ROOT))

from openjiuwen.core.foundation.store.base_vector_store import (  # noqa: E402
    BaseVectorStore,
    CollectionSchema,
    FieldSchema,
    VectorDataType,
)
from openjiuwen.core.foundation.store.vector_fields.pg_fields import PGVectorField  # noqa: E402
from pg_vector_store import PGVectorStore, build_index_ddl  # noqa: E402


class FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self._rows = rows or []

    def first(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, log: list[tuple[str, dict]], rows: list[tuple[Any, ...]] | None = None) -> None:
        self._log = log
        self._rows = rows or []

    async def execute(self, stmt, params=None):
        self._log.append((str(stmt), dict(params or {})))
        return FakeResult(self._rows)


class FakeAsyncEngine:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self.executed: list[tuple[str, dict]] = []
        self._rows = rows or []

    @asynccontextmanager
    async def begin(self):
        yield FakeConn(self.executed, self._rows)

    @asynccontextmanager
    async def connect(self):
        yield FakeConn(self.executed, self._rows)


def test_build_index_ddl_supports_hnsw_and_ivfflat() -> None:
    hnsw = build_index_ddl(
        schema_name="private",
        table_name="openjiuwen_memory_vectors",
        field_config=PGVectorField(index_type="hnsw", m=24, ef_construction=128),
        distance_metric="cosine",
    )
    assert "USING hnsw (embedding vector_cosine_ops) WITH (m = 24, ef_construction = 128)" in hnsw

    ivf = build_index_ddl(
        schema_name="public",
        table_name="mem_vecs",
        field_config=PGVectorField(index_type="ivfflat", lists=200),
        distance_metric="l2",
    )
    assert "USING ivfflat (embedding vector_l2_ops) WITH (lists = 200)" in ivf


def test_pg_vector_store_rejects_unsafe_identifiers() -> None:
    with pytest.raises(Exception):
        PGVectorStore(engine=FakeAsyncEngine(), schema_name="public; DROP TABLE users;--")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_pg_vector_store_implements_base_vector_store_lifecycle() -> None:
    engine = FakeAsyncEngine(
        rows=[("doc-1", "personal", "alice", "每周三夜跑半小时", {"memory_type": "habit"}, 0.94)]
    )
    store = PGVectorStore(engine=engine, schema_name="private", vector_type="extensions.vector")  # type: ignore[arg-type]
    assert isinstance(store, BaseVectorStore)

    schema = CollectionSchema()
    schema.add_field(FieldSchema(name="id", dtype=VectorDataType.VARCHAR, is_primary=True))
    schema.add_field(FieldSchema(name="embedding", dtype=VectorDataType.FLOAT_VECTOR, dim=4))

    await store.create_collection("user_memories", schema)
    await store.add_docs(
        "user_memories",
        [
            {
                "id": "doc-1",
                "scope_id": "personal",
                "user_id": "alice",
                "text": "每周三夜跑半小时",
                "embedding": [0.1, 0.2, 0.3, 0.4],
                "memory_type": "habit",
            }
        ],
    )
    hits = await store.search(
        "user_memories",
        query_vector=[0.1, 0.2, 0.3, 0.4],
        vector_field="embedding",
        top_k=3,
        filters={"scope_id": "personal", "user_id": "alice", "memory_type": "habit"},
    )
    assert len(hits) == 1
    assert hits[0].score == pytest.approx(0.94)
    assert hits[0].fields["content"] == "每周三夜跑半小时"
    assert any("metadata @> cast(:f_meta as jsonb)" in sql for sql, _ in engine.executed)
    assert any("scope_id = :f_scope_id" in sql for sql, _ in engine.executed)
