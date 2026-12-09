from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

PR1_ROOT = Path(__file__).resolve().parent
if str(PR1_ROOT) not in sys.path:
    sys.path.insert(0, str(PR1_ROOT))

from openjiuwen.core.common.exception.codes import StatusCode  # noqa: E402
from openjiuwen.core.common.exception.errors import BaseError  # noqa: E402
from openjiuwen.core.foundation.store.base_vector_store import (  # noqa: E402
    BaseVectorStore,
    CollectionSchema,
    FieldSchema,
    VectorDataType,
)
from openjiuwen.core.foundation.store.vector_fields.pg_fields import PGVectorField  # noqa: E402
from pg_vector_store import (  # noqa: E402
    PGVectorStore,
    build_collection_table_name,
    build_filter_index_ddl,
    build_index_ddl,
)


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self._rows = rows or []

    def first(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(
        self,
        log: list[tuple[str, Any]],
        rows: list[tuple[Any, ...]] | None = None,
        select_schema_rows: list[tuple[Any, ...]] | None = None,
    ) -> None:
        self._log = log
        self._rows = rows or []
        self._select_schema_rows = select_schema_rows

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self._log.append((sql, params))
        if "SELECT schema_json" in sql:
            return _FakeResult(self._select_schema_rows or [])
        return _FakeResult(self._rows)


class _FakeAsyncEngine:
    def __init__(
        self,
        rows: list[tuple[Any, ...]] | None = None,
        select_schema_rows: list[tuple[Any, ...]] | None = None,
    ) -> None:
        self.executed: list[tuple[str, Any]] = []
        self._rows = rows or []
        self._select_schema_rows = select_schema_rows

    @asynccontextmanager
    async def begin(self):
        yield _FakeConn(self.executed, self._rows, self._select_schema_rows)

    @asynccontextmanager
    async def connect(self):
        yield _FakeConn(self.executed, self._rows, self._select_schema_rows)


def test_build_index_and_filter_ddl_support_hnsw_ivfflat_and_btree() -> None:
    hnsw = build_index_ddl(
        schema_name="private",
        table_name="ojv_mem_1234567890",
        field_config=PGVectorField(index_type="hnsw", m=24, ef_construction=128),
        distance_metric="cosine",
    )
    assert "idx_ojv_mem_1234567890_hnsw_cosine" in hnsw
    assert "USING hnsw (embedding vector_cosine_ops) WITH (m = 24, ef_construction = 128)" in hnsw

    ivf = build_index_ddl(
        schema_name="public",
        table_name="ojv_mem_abcdef1234",
        field_config=PGVectorField(index_type="ivfflat", lists=200),
        distance_metric="l2",
    )
    assert "idx_ojv_mem_abcdef1234_ivfflat_l2" in ivf
    assert "USING ivfflat (embedding vector_l2_ops) WITH (lists = 200)" in ivf

    btree = build_filter_index_ddl(schema_name="private", table_name="ojv_mem_1234567890")
    assert "ON private.ojv_mem_1234567890 (scope_id, user_id)" in btree


def test_pg_vector_store_rejects_unsafe_identifiers_with_status_code() -> None:
    with pytest.raises(BaseError) as exc_info:
        PGVectorStore(engine=_FakeAsyncEngine(), schema_name="public; DROP TABLE users;--")  # type: ignore[arg-type]
    assert exc_info.value.code == StatusCode.STORE_VECTOR_SCHEMA_INVALID.code


@pytest.mark.asyncio
async def test_pg_vector_store_per_collection_tables_and_normalized_scores() -> None:
    engine = _FakeAsyncEngine(
        rows=[("pk-1", "personal", "alice", "每周三夜跑半小时", {"memory_type": "habit"}, 0.5)]
    )
    store = PGVectorStore(engine=engine, schema_name="private", vector_type="extensions.vector")  # type: ignore[arg-type]
    assert isinstance(store, BaseVectorStore)

    schema = CollectionSchema()
    schema.add_field(FieldSchema(name="mem_pk", dtype=VectorDataType.VARCHAR, is_primary=True))
    schema.add_field(FieldSchema(name="dense_vec", dtype=VectorDataType.FLOAT_VECTOR, dim=4))

    await store.create_collection("user_memories", schema)
    await store.add_docs(
        "user_memories",
        [
            {
                "mem_pk": "pk-1",
                "scope_id": "personal",
                "user_id": "alice",
                "text": "每周三夜跑半小时",
                "dense_vec": [0.1, 0.2, 0.3, 0.4],
                "memory_type": "habit",
            }
        ],
    )
    hits = await store.search(
        "user_memories",
        query_vector=[0.1, 0.2, 0.3, 0.4],
        vector_field="dense_vec",
        top_k=3,
        filters={"scope_id": "personal", "user_id": "alice", "memory_type": "habit"},
    )
    assert len(hits) == 1
    assert hits[0].score == pytest.approx(0.75)
    assert hits[0].fields["mem_pk"] == "pk-1"
    tbl = build_collection_table_name("ojv", "user_memories")
    assert any(f"FROM private.{tbl}" in sql for sql, _ in engine.executed)
    assert any("metadata @> cast(:f_meta as jsonb)" in sql for sql, _ in engine.executed)
