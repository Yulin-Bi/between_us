"""Only an authenticated claim's public topic and verified shared facts cross boundaries."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.negotiation import negotiation_facts
from app.memory.pgvector_adapter import PGVectorBaseVectorStore


def fixture():
    db = AsyncMock()
    settings = Settings(_env_file=None, embedding_api_key="test", embedding_model="text-embedding-v3")
    memory = DualDomainMemoryService(settings, supabase=db)
    memory._vector_backend = "pgvector"
    memory._vector_store = Mock(spec=PGVectorBaseVectorStore)
    memory._embedder = AsyncMock()
    memory._embedder.embed_query.return_value = [1.0, 0.0]
    db.rpc_as_admin.side_effect = [SCOPE, [{"content": "陶瓷展需提前预约"}]]
    return memory, db, settings


SCOPE = {"relationship_id": "space", "exclude": ["ledger:1", "ledger:2", "ledger:3"]}
LEASE = {"actor": "me", "nid": "negotiation", "version": 1, "request_id": "req"}
TOPIC = "周末陶瓷展参观安排"
RECENT = [{"content": f"心里话：无关话题-{i}"} for i in range(1, 4)]


async def test_only_public_topic_embedded_and_only_reauthorized_hits_are_returned():
    memory, db, settings = fixture()
    store = memory.vector_store
    hit = {"id": "old", "version": 2, "content_sha256": "a" * 64}
    hint = {**hit, "content": "untrusted", "scope_id": "shared:space", "score": 0.9}
    store.rank_scope_hints.return_value = [
        {**hint, "scope_id": "personal:me"}, {**hint, "scope_id": "shared:other"},
        {**hint, "score": 0.5}, {**hint, "score": float("nan")}, hint,
    ]
    result = await negotiation_facts(memory, db, settings, LEASE, topic=TOPIC, recent=RECENT)
    assert result == [{"content": "陶瓷展需提前预约", "older": True}, *RECENT]
    memory._embedder.embed_query.assert_awaited_once_with(TOPIC)
    assert store.rank_scope_hints.await_args.args[1:4] == ([1., 0.], ["shared:space"], SCOPE["exclude"])
    assert len(db.rpc_as_admin.await_args_list) == 2
    for call, payload in zip(db.rpc_as_admin.await_args_list, [None, [hit]]):
        assert call.args == ("extend_negotiation_recall", {
            "p_actor": "me", "p_nid": "negotiation", "p_version": 1,
            "p_request_id": "req", "p_candidates": payload,
        })


async def test_small_or_unsynchronized_space_and_short_topic_do_not_embed():
    memory, db, settings = fixture()
    for topic, recent in [(TOPIC, RECENT[:2]), ("行 程？", RECENT)]:
        assert await negotiation_facts(memory, db, settings, LEASE, topic=topic, recent=recent) == recent
    db.rpc_as_admin.assert_not_awaited()
    db.rpc_as_admin.side_effect = [None]
    assert await negotiation_facts(memory, db, settings, LEASE, topic=TOPIC, recent=RECENT) == RECENT
    memory._embedder.embed_query.assert_not_awaited()


async def test_timeout_rechecks_consent_and_uses_initial_facts(monkeypatch):
    async def blocked(query):
        await asyncio.sleep(5)

    memory, db, settings = fixture()
    monkeypatch.setattr("app.memory.negotiation._RANK_SECONDS", 0.02)
    memory._embedder.embed_query.side_effect = blocked
    db.rpc_as_admin.side_effect = [SCOPE, []]
    assert await negotiation_facts(memory, db, settings, LEASE, topic=TOPIC, recent=RECENT) == RECENT
    assert db.rpc_as_admin.await_args.args[1]["p_candidates"] == []
    memory.vector_store.rank_scope_hints.assert_not_awaited()


async def test_stale_snapshot_error_never_falls_back_to_disclosing_old_material():
    memory, db, settings = fixture()
    memory.vector_store.rank_scope_hints.side_effect = RuntimeError("unavailable")
    db.rpc_as_admin.side_effect = [SCOPE, RuntimeError("STALE_CONTEXT")]
    with pytest.raises(RuntimeError, match="STALE_CONTEXT"):
        await negotiation_facts(memory, db, settings, LEASE, topic=TOPIC, recent=RECENT)
