"""Unit tests for Phase 3 pgvector modernization (PR #742) and openjiuwen store/embedding decoupling."""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from app.embedding import AsyncLedgerEmbedding, EmbeddingUnavailable, LedgerEmbedding
from app.llm import build_embedding
from app.memory.filter_expr import (
    FilterClause,
    FilterOp,
    SYSTEM_T_EVENT_FIELD,
    T_EVENT_UNKNOWN,
    build_event_window_filter,
)
from app.memory.pgvector_adapter import (
    InMemoryBaseVectorStore,
    PGVectorBaseVectorStore,
    parse_pgvector_version,
)


def test_decoupled_from_legacy_openjiuwen_base_vector_store_and_openai_embedding() -> None:
    from openjiuwen.core.foundation.store.base_vector_store import BaseVectorStore
    from openjiuwen.core.retrieval.embedding.openai_embedding import OpenAIEmbedding

    assert not issubclass(PGVectorBaseVectorStore, BaseVectorStore)
    assert not issubclass(InMemoryBaseVectorStore, BaseVectorStore)
    assert not issubclass(AsyncLedgerEmbedding, OpenAIEmbedding)
    assert LedgerEmbedding is AsyncLedgerEmbedding


def test_build_embedding_removes_dead_embeddings_suffix_and_supports_matryoshka_only_for_known_models() -> None:
    cfg_v3, emb_v3 = build_embedding(
        Settings(
            _env_file=None,
            embedding_api_key="k",
            embedding_api_base="https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings",
            embedding_model="text-embedding-v3",
            embedding_dim=1024,
        )
    )
    assert cfg_v3.base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert emb_v3.base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert emb_v3.supports_dimensions is True
    assert AsyncLedgerEmbedding._supports_dimensions("text-embedding-3-small") is True
    assert AsyncLedgerEmbedding._supports_dimensions("text-embedding-v4") is True
    assert AsyncLedgerEmbedding._supports_dimensions("BAAI/bge-m3") is False
    assert AsyncLedgerEmbedding._supports_dimensions("custom-local-embedder") is False


@pytest.mark.asyncio
async def test_async_ledger_embedding_matryoshka_base64_and_index_validation() -> None:
    seen_payloads: list[dict] = []
    vec_b64 = base64.b64encode(struct.pack("<2f", 0.25, 0.75)).decode("ascii")

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_payloads.append(body)
        if body["model"] == "BAAI/bge-m3":
            assert "dimensions" not in body
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "usage": {"prompt_tokens": 3},
                    "data": [
                        {"index": 1, "object": "embedding", "embedding": vec_b64},
                        {"index": 0, "object": "embedding", "embedding": [1.0, 0.0]},
                    ],
                },
            )
        assert body["dimensions"] == 2
        # Misindexed response (duplicate index 0) must fail cleanly.
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"index": 0, "object": "embedding", "embedding": [1.0, 0.0]},
                    {"index": 0, "object": "embedding", "embedding": [0.0, 1.0]},
                ],
            },
        )

    bge_client = AsyncLedgerEmbedding(
        model_name="BAAI/bge-m3",
        base_url="https://api.siliconflow.cn/v1",
        api_key="test-key",
        dimension=2,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    try:
        out = await bge_client.embed_documents(["first", "second"])
        assert out[0] == pytest.approx([1.0, 0.0])
        assert out[1] == pytest.approx([0.25, 0.75])
    finally:
        await bge_client.aclose()

    oai_client = AsyncLedgerEmbedding(
        model_name="text-embedding-3-small",
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        dimension=2,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    try:
        with pytest.raises(EmbeddingUnavailable):
            await oai_client.embed_documents(["first", "second"])
    finally:
        await oai_client.aclose()


def _recording_engine(scalar_return=None):
    statements: list[tuple[str, dict | None]] = []
    tx_events: list[str] = []

    class FakeResult:
        rowcount = 1

        def fetchall(self):
            return []

        def __iter__(self):
            return iter([])

    class FakeConn:
        @asynccontextmanager
        async def begin(self):
            tx_events.append("tx_begin")
            yield self
            tx_events.append("tx_commit")

        async def scalar(self, stmt, params=None):
            statements.append((str(stmt), params))
            return scalar_return

        async def execute(self, stmt, params=None):
            statements.append((str(stmt), params))
            return FakeResult()

    class FakeEngine:
        @asynccontextmanager
        async def connect(self):
            yield FakeConn()

        @asynccontextmanager
        async def begin(self):
            tx_events.append("engine_begin")
            yield FakeConn()
            tx_events.append("engine_commit")

    return FakeEngine(), statements, tx_events


@pytest.mark.asyncio
async def test_pgvector_080_enables_hnsw_iterative_scan_and_removes_plus_zero_hack() -> None:
    assert parse_pgvector_version("0.8.0") == (0, 8, 0)
    assert parse_pgvector_version("0.7.4") == (0, 7, 4)
    assert parse_pgvector_version("invalid") is None

    engine, statements, tx_events = _recording_engine(scalar_return="0.8.0")
    store = PGVectorBaseVectorStore(
        engine,
        extension_schema="extensions",
        index_type="hnsw",
        hnsw_ef_search=40,
        hnsw_max_scan_tuples=20000,
    )
    assert await store.probe_pgvector_version() == (0, 8, 0)
    assert store.supports_hnsw_iterative_scan is True

    statements.clear()
    tx_events.clear()
    ev_filter = build_event_window_filter(1_700_000_000_000, 1_710_000_000_000)
    await store.rank_scope_hints(
        "zhijian_semantic_memories",
        [1.0, 0.0],
        ["personal:u1"],
        [],
        0.5,
        limit_per_scope=15,
        filter_expr=ev_filter,
    )
    assert tx_events == ["tx_begin", "tx_commit"]
    sql_texts = [s for s, _ in statements]
    assert "SET LOCAL hnsw.ef_search = 60" in sql_texts
    assert "SET LOCAL hnsw.iterative_scan = strict_order" in sql_texts
    assert "SET LOCAL hnsw.max_scan_tuples = 20000" in sql_texts

    main_sql, main_params = statements[-1]
    assert 'OPERATOR("extensions".<=>)' in main_sql
    assert 'cast(:qvec as "extensions".vector)' in main_sql
    assert "+ 0.0" not in main_sql  # Hack removed when pgvector >= 0.8.0!
    assert "and (" in main_sql  # FilterExpr isolated inside outer AND
    assert T_EVENT_UNKNOWN in main_params.values()
    assert SYSTEM_T_EVENT_FIELD in main_params.values()


@pytest.mark.asyncio
async def test_pgvector_legacy_version_and_ivfflat_and_custom_extension_schema_fallback() -> None:
    # 1. pgvector 0.7.4 -> safely retains `+ 0.0` and does NOT emit `hnsw.iterative_scan`
    engine_old, stmts_old, tx_old = _recording_engine(scalar_return="0.7.4")
    store_old = PGVectorBaseVectorStore(engine_old, extension_schema="vec_ext", index_type="hnsw")
    assert await store_old.probe_pgvector_version() == (0, 7, 4)
    assert store_old.supports_hnsw_iterative_scan is False

    stmts_old.clear()
    await store_old.rank_scope_hints("col", [1.0, 0.0], ["personal:u1"], [], 0.5)
    assert tx_old == []
    assert len(stmts_old) == 1
    assert 'OPERATOR("vec_ext".<=>)' in stmts_old[0][0]
    assert "+ 0.0" in stmts_old[0][0]
    assert "iterative_scan" not in stmts_old[0][0]

    # 2. ivfflat mode on 0.7.4 -> emits `SET LOCAL ivfflat.probes` only (no iterative_scan)
    engine_ivf, stmts_ivf, tx_ivf = _recording_engine(scalar_return="0.7.4")
    store_ivf = PGVectorBaseVectorStore(
        engine_ivf, index_type="ivfflat", ivfflat_probes=12, pgvector_version=(0, 7, 4)
    )
    assert store_ivf.supports_ivfflat_iterative_scan is False
    await store_ivf.search(
        "col",
        [1.0, 0.0],
        top_k=5,
        filter_expr=FilterClause("system_metadata.tier", FilterOp.EQ, "core"),
    )
    assert tx_ivf == ["tx_begin", "tx_commit"]
    assert "SET LOCAL ivfflat.probes = 12" in [s for s, _ in stmts_ivf]
    assert not any("iterative_scan" in s for s, _ in stmts_ivf)
    assert 'OPERATOR("extensions".<=>)' in stmts_ivf[-1][0]
    assert "materialized" not in stmts_ivf[-1][0].lower()

    # 3. ivfflat mode on 0.8.0 -> emits `relaxed_order` (never `strict_order`), optional max_probes,
    #    and wraps search() in a MATERIALIZED CTE with explicit `raw_distance + 0` re-ordering.
    engine_ivf8, stmts_ivf8, tx_ivf8 = _recording_engine(scalar_return="0.8.0")
    store_ivf8 = PGVectorBaseVectorStore(
        engine_ivf8,
        index_type="ivfflat",
        ivfflat_probes=12,
        ivfflat_max_probes=48,
        pgvector_version=(0, 8, 0),
    )
    assert store_ivf8.supports_ivfflat_iterative_scan is True
    await store_ivf8.search(
        "col",
        [1.0, 0.0],
        top_k=5,
        filter_expr=FilterClause("system_metadata.tier", FilterOp.EQ, "core"),
    )
    assert tx_ivf8 == ["tx_begin", "tx_commit"]
    ivf8_sqls = [s for s, _ in stmts_ivf8]
    assert ivf8_sqls[:3] == [
        "SET LOCAL ivfflat.probes = 12",
        "SET LOCAL ivfflat.iterative_scan = relaxed_order",
        "SET LOCAL ivfflat.max_probes = 48",
    ]
    assert not any("strict_order" in s for s in ivf8_sqls)
    assert "as materialized" in ivf8_sqls[-1].lower()
    assert "order by raw_distance + 0 asc" in ivf8_sqls[-1].lower()

    # rank_scope_hints on ivfflat 0.8.0 also forces outer `+ 0` re-sort without strict_order
    stmts_ivf8.clear()
    tx_ivf8.clear()
    await store_ivf8.rank_scope_hints("col", [1.0, 0.0], ["personal:u1"], [], 0.5)
    assert tx_ivf8 == ["tx_begin", "tx_commit"]
    assert "SET LOCAL ivfflat.iterative_scan = relaxed_order" in [s for s, _ in stmts_ivf8]
    assert not any("strict_order" in s for s, _ in stmts_ivf8)
    assert "order by h.distance + 0, h.doc_id" in stmts_ivf8[-1][0].lower()

    with pytest.raises(ValueError, match="ivfflat_max_probes"):
        PGVectorBaseVectorStore(engine_ivf8, index_type="ivfflat", ivfflat_max_probes=0)


@pytest.mark.asyncio
async def test_doc_rows_and_reconcile_ledger_docs_preserve_transaction_lock_and_write_phase3_columns() -> None:
    mid = str(uuid4())
    revoked = str(uuid4())
    events: list[tuple[str, object]] = []

    async def scalar(statement, params):
        assert "verify_confirmed_memory_versions" in str(statement)
        events.append(("verify", json.loads(params["items"])))
        return json.dumps([mid])

    async def execute(statement, params):
        sql = str(statement)
        if sql.startswith("delete"):
            events.append(("delete", params["ids"]))
        else:
            assert "unit_id" in sql and "scope_space" in sql and "scope_user" in sql and "scope_channel" in sql
            assert '"extensions".vector' in sql
            events.append(("upsert", params))
        return SimpleNamespace(rowcount=1)

    @asynccontextmanager
    async def begin():
        events.append(("begin", None))
        yield SimpleNamespace(scalar=scalar, execute=execute)
        events.append(("commit", None))

    store = PGVectorBaseVectorStore(Mock(begin=Mock(side_effect=begin)))
    docs = [
        {
            "id": f"ledger:{mid}",
            "scope_id": "personal:u1",
            "user_id": "u1",
            "content": "喜欢清淡饮食",
            "embedding": [1.0, 0.0],
            "metadata": {
                "ledger_version": 2,
                "content_hash": "abc",
                "memory_type": "preference",
            },
        }
    ]
    synced, pruned, dropped = await store.reconcile_ledger_docs("col", docs, [f"ledger:{revoked}"])
    assert (synced, pruned, dropped) == (1, 1, 0)
    assert [e[0] for e in events] == ["begin", "verify", "delete", "upsert", "commit"]
    upserted = events[3][1][0]
    assert upserted["unit_id"] == mid
    assert upserted["scope_user"] == "u1"
    assert upserted["scope_space"] == ""
    assert upserted["scope_channel"] == "ledger"
    meta = json.loads(upserted["meta"])
    assert meta[SYSTEM_T_EVENT_FIELD] == T_EVENT_UNKNOWN
    assert meta["system_metadata.tier"] == "core"
    assert meta["system_metadata.importance_category"] == "preference"
    assert meta["system_metadata.lifecycle"] == "active"
