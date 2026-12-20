"""Joined ranking and authorization tests. No network or real identities."""
import hashlib
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import PGVectorBaseVectorStore


def fixture():
    bridge = AsyncMock()
    svc = DualDomainMemoryService(
        Settings(_env_file=None, embedding_api_key="test", embedding_model="text-embedding-v3"),
        supabase=bridge,
    )
    store = Mock(spec=PGVectorBaseVectorStore)
    store.rank_ledger.return_value = []
    store.rank_scope_hints.return_value = []
    svc._vector_store = store
    svc._vector_backend = "pgvector"
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1.0, 0.0]
    return svc, store, bridge


def record(i, shared=False):
    return {"id": str(uuid4()), "version": 7, "content": f"fixture {i}",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "scope_type": "shared" if shared else "personal", "field": "shared" if shared else "inferred",
            "owner_id": None if shared else "u", "relationship_id": "r" if shared else None}


def hint(row, score=0.84):
    return {"id": row["id"], "version": row["version"], "score": score,
            "scope_id": "shared:r" if row["scope_type"] == "shared" else "personal:u",
            "content_sha256": hashlib.sha256(row["content"].encode()).hexdigest()}


def page():
    return [record(i) for i in range(32)]


async def recall(svc, rows, query="睡前放松方法", lease=("req", "lease")):
    hits = await svc.recall_for_chat(query=query, user_id="u", relationship_id="r",
                                     confirmed_memories=rows, chat_lease=lease)
    return [m.mem_id for m in hits if m.score >= 0.25]


async def test_one_embedding_for_two_full_scopes_and_only_verified_authorized_text():
    svc, store, db = fixture()
    authorized = [record(99), record(100, shared=True)]
    authorized[0]["updated_at"] = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
    unwanted = [record(200+i) for i in range(6)]
    store.rank_scope_hints.return_value = [hint(m) for m in authorized + unwanted[:5]]
    db.rpc_as_admin.return_value = authorized + [
        {**unwanted[0], "owner_id": "peer"}, {**unwanted[1], "relationship_id": "other"},
        {**unwanted[2], "content": "changed"}, {**unwanted[3], "version": 8},
        # Row 4 was revoked and the database omitted it, row 5 had no matching hint.
        unwanted[5],
    ]
    rows = page() + [record(i+32, shared=True) for i in range(32)]
    assert await recall(svc, rows) == [m["id"] for m in reversed(authorized)]
    svc._embedder.embed_query.assert_awaited_once()
    args = store.rank_scope_hints.await_args.args
    assert args[1] == [1., 0.] and args[2] == ["personal:u", "shared:r"] and len(args[3]) == 64
    name, payload = db.rpc_as_admin.await_args.args
    assert name == "extend_chat_recall"
    assert payload == {"p_owner": "u", "p_relationship": "r", "p_request": "req", "p_token": "lease",
                       "p_candidates": [{"id": h["id"], "version": 7} for h in authorized + unwanted[:5]]}


async def test_timestamps_only_come_from_the_verified_ledger():
    svc, store, db = fixture()
    old = record(99)
    old["updated_at"] = "2026-02-03T04:05:06Z"
    store.rank_scope_hints.return_value = [dict(hint(old), updated_at="2026-06-01T00:00:00Z")]
    db.rpc_as_admin.return_value = [old]
    rows = page()
    rows[0].update(updated_at="unknown", created_at="2026-04-01T00:00:00Z")
    rows[1].pop("updated_at")
    hits = await svc.recall_for_chat(query="睡前放松方法", user_id="u", relationship_id="r",
                                     confirmed_memories=rows, chat_lease=("req", "lease"))
    by_id = {m.mem_id: m for m in hits}
    assert by_id[old["id"]].updated_at == datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    assert by_id[rows[0]["id"]].updated_at is None and by_id[rows[1]["id"]].updated_at is None
    assert all("updated_at" not in m.to_dict() for m in hits)


async def test_only_the_full_domain_expands_and_standalone_has_no_lease():
    svc, store, db = fixture()
    rows = page()[:-1] + [record(33, shared=True)]
    await recall(svc, rows)
    store.rank_scope_hints.assert_not_awaited()
    older = record(45)
    store.rank_scope_hints.return_value = [hint(older)]
    db.rpc_as_admin.return_value = [older]
    assert await recall(svc, rows + [record(34)], lease=None) == [older["id"]]
    assert store.rank_scope_hints.await_args.args[2] == ["personal:u"]
    payload = db.rpc_as_admin.await_args.args[1]
    assert payload["p_request"] is payload["p_token"] is None


@pytest.mark.parametrize("query", ["冷萃", "冷萃咖啡"])
async def test_short_terms_and_embedding_outages_use_literal_fallback(query):
    svc, store, db = fixture()
    svc._embedder.embed_query.side_effect = TimeoutError()
    older = {**record(45), "content": "天气热时喝冷萃咖啡"}
    store.rank_scope_hints.return_value = [hint(older, score=None)]
    db.rpc_as_admin.return_value = [older]
    assert await recall(svc, page(), query=query) == [older["id"]]
    assert svc._embedder.embed_query.await_count == int(len(query) >= 4)
    assert store.rank_scope_hints.await_args.args[1] is None
    assert store.rank_scope_hints.await_args.kwargs["keyword"] == query


async def test_missing_lease_cannot_silently_switch_to_standalone_and_stale_lease_aborts():
    svc, store, db = fixture()
    store.rank_scope_hints.return_value = [hint(record(100))]
    db.rpc_as_admin.side_effect = RuntimeError("STALE_CONTEXT")
    assert not await recall(svc, page(), lease=("req", ""))
    db.rpc_as_admin.assert_not_awaited()
    with pytest.raises(RuntimeError, match="STALE_CONTEXT"):
        await recall(svc, page())


async def test_failed_scope_ranking_keeps_recent_matches_without_issuing_an_rpc():
    svc, store, db = fixture()
    rows = page()
    store.rank_ledger.return_value = [("ledger:" + rows[0]["id"], rows[0]["content"], 0.88)]
    store.rank_scope_hints.side_effect = TimeoutError()
    assert await recall(svc, rows) == [rows[0]["id"]]
    db.rpc_as_admin.assert_not_awaited()
