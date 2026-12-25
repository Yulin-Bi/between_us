"""Tests for zero-PII recall trajectory, 1-hour sliding recall metrics, Solo >32 expansion (B4),
and admin overview `recallTimings` exposure."""

from __future__ import annotations

import hashlib
import json
from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import recall_metrics as rm
from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import plan_access
from app.agents.chat_sources import public_traces
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import PGVectorBaseVectorStore
from app.memory.recall_trace import RecallStep, format_funnel, sanitize_detail


def test_recall_step_and_detail_enforce_strict_zero_pii_whitelist():
    uid = "550e8400-e29b-41d4-a716-446655440000"
    step = RecallStep(
        stage="vector_recall",
        channel="pgvector",
        in_count=12,
        out_count=4,
        cost_ms=18.2567,
        degraded="",
        detail={
            # Safe whitelisted fields
            "backend": "pgvector",
            "threshold": 0.451234,
            "solo": True,
            "scope_count": 1,
            # Forbidden keys (must be stripped!)
            "query": "用户原始查询词",
            "content": "私密记忆正文",
            "aliases": ["别名1", "别名2"],
            "user_id": uid,
            "relationship_id": uid,
            "mem_id": uid,
            # Unsafe values placed inside whitelisted keys (must be stripped!)
            "reason": f"contains uuid {uid}",
            "error_type": "sk-proj-1234567890abcdef123456",
            "scope": "中文原文绝不能混入",
        },
    )

    assert step.detail == {
        "backend": "pgvector",
        "threshold": 0.4512,
        "solo": True,
        "scope_count": 1,
    }
    blob = json.dumps(step.to_dict(), ensure_ascii=False)
    for forbidden in ("用户原始查询词", "私密记忆正文", "别名", uid, "sk-proj", "中文原文"):
        assert forbidden not in blob

    # Unsafe stage/channel/degraded values are also sanitized
    bad_step = RecallStep(
        stage=f"bad {uid}",
        channel="中文通道",
        degraded="sk-1234567890abcdef123456",
    )
    assert bad_step.stage == "unknown"
    assert bad_step.channel == ""
    assert bad_step.degraded == ""
    assert sanitize_detail(None) == {}

    funnel = format_funnel([
        RecallStep(stage="parse", in_count=10, out_count=10, cost_ms=0.2),
        step,
        RecallStep(stage="older_expand", channel="older", in_count=12, out_count=0, cost_ms=5.1, degraded="TimeoutError"),
    ])
    assert "parse(10->10, 0.2ms)" in funnel
    assert "vector_recall[pgvector](12->4, 18.3ms)" in funnel
    assert "older_expand[older](12->0, 5.1ms, degraded=TimeoutError)" in funnel
    assert format_funnel([]) == "(empty trajectory)"


def test_recall_metrics_sliding_window_percentiles_and_rates():
    now = 1000.0
    with (
        patch.object(rm, "monotonic", lambda: now),
        patch.object(rm, "_samples", deque(maxlen=rm._MAX_SAMPLES)),
    ):
        # 1. Normal hit with vector success, no older expand
        rm.record_recall(
            [
                RecallStep(stage="parse", cost_ms=1.0),
                RecallStep(stage="lexical_recall", cost_ms=2.0),
                RecallStep(stage="vector_recall", channel="pgvector", cost_ms=20.0, detail={"skipped": False}),
                RecallStep(stage="older_expand", channel="older", cost_ms=0.1, detail={"triggered": False}),
            ],
            total_ms=25.0,
            relevant_count=3,
        )
        # 2. Vector degraded + older_expand triggered + empty recall
        rm.record_recall(
            [
                RecallStep(stage="parse", cost_ms=3.0),
                RecallStep(stage="lexical_recall", cost_ms=4.0),
                RecallStep(stage="vector_recall", channel="pgvector", cost_ms=100.0, degraded="TimeoutError", detail={"skipped": False}),
                RecallStep(stage="older_expand", channel="older", cost_ms=15.0, detail={"triggered": True}),
            ],
            total_ms=125.0,
            relevant_count=0,
        )

        snap = rm.recall_metrics()
        assert snap["windowMinutes"] == 60
        assert snap["totalRecalls"] == 2
        assert snap["emptyRecalls"] == 1
        assert snap["emptyRecallRate"] == 0.5
        assert snap["vectorAttempted"] == 2
        assert snap["vectorDegraded"] == 1
        assert snap["vectorDegradedRate"] == 0.5
        assert snap["olderExpanded"] == 1
        assert snap["olderExpandRate"] == 0.5
        assert snap["stages"]["vector_recall"]["samples"] == 2
        assert snap["stages"]["vector_recall"]["p50Ms"] == 20.0
        assert snap["stages"]["vector_recall"]["p95Ms"] == 100.0
        assert snap["stages"]["total"]["p95Ms"] == 125.0

        # Window expiration clears old samples without new traffic
        now += rm._WINDOW_SECONDS + 1
        expired = rm.recall_metrics()
        assert expired["totalRecalls"] == 0
        assert expired["emptyRecallRate"] == 0.0
        assert expired["vectorDegradedRate"] == 0.0


def _solo_record(idx: int, *, scope_type: str = "personal", owner_id: str | None = "u-solo", relationship_id: str | None = None):
    return {
        "id": str(uuid4()),
        "version": 5,
        "content": f"solo memory {idx}",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "scope_type": scope_type,
        "field": "shared" if scope_type == "shared" else "inferred",
        "owner_id": owner_id,
        "relationship_id": relationship_id,
    }


def _hint(row: dict, *, score: float = 0.88):
    scope = f"shared:{row['relationship_id']}" if row["scope_type"] == "shared" else f"personal:{row['owner_id']}"
    return {
        "id": row["id"],
        "version": row["version"],
        "score": score,
        "scope_id": scope,
        "content_sha256": hashlib.sha256(row["content"].encode()).hexdigest(),
    }


@pytest.mark.asyncio
async def test_b4_solo_mode_expands_beyond_32_personal_memories_and_isolates_spaces():
    rm.reset_recall_metrics()
    bridge = AsyncMock()
    svc = DualDomainMemoryService(
        Settings(_env_file=None, embedding_api_key="test", embedding_model="text-embedding-v3"),
        supabase=bridge,
    )
    store = Mock(spec=PGVectorBaseVectorStore)
    store.rank_ledger.return_value = []
    svc._vector_store = store
    svc._vector_backend = "pgvector"
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1.0, 0.0]

    page_32 = [_solo_record(i) for i in range(32)]
    older_global = _solo_record(99, relationship_id=None)
    leaked_space_personal = _solo_record(100, relationship_id="space-other")
    leaked_shared = _solo_record(101, scope_type="shared", owner_id=None, relationship_id="space-other")
    leaked_other_user = _solo_record(102, owner_id="u-peer", relationship_id=None)

    store.rank_scope_hints.return_value = [
        _hint(older_global, score=0.91),
        {**_hint(leaked_space_personal, score=0.95), "scope_id": "personal:u-solo"},
        {**_hint(leaked_shared, score=0.96), "scope_id": "personal:u-solo"},
        {**_hint(leaked_other_user, score=0.97), "scope_id": "personal:u-solo"},
    ]
    bridge.rpc_as_admin.return_value = [
        older_global,
        leaked_space_personal,
        leaked_shared,
        leaked_other_user,
    ]

    traj: list[RecallStep] = []
    secret_query = "睡前放松习惯查询"
    hits = await svc.recall_for_chat(
        query=secret_query,
        user_id="u-solo",
        relationship_id=None,
        confirmed_memories=page_32,
        chat_lease=None,
        trajectory=traj,
    )

    # B4: Solo mode DID trigger older expansion for personal:u-solo with p_relationship=None!
    store.rank_scope_hints.assert_awaited_once()
    assert store.rank_scope_hints.await_args.args[2] == ["personal:u-solo"]
    rpc_name, rpc_args = bridge.rpc_as_admin.await_args.args
    assert rpc_name == "extend_chat_recall"
    assert rpc_args["p_owner"] == "u-solo"
    assert rpc_args["p_relationship"] is None
    assert rpc_args["p_request"] is None and rpc_args["p_token"] is None

    # Only the authorized global personal memory survives; space/shared/other-user rows are strictly blocked
    relevant_ids = [m.mem_id for m in hits if m.score >= 0.25]
    assert relevant_ids == [older_global["id"]]

    # Trajectory recorded every funnel stage with ZERO PII/query/content/UUID
    stages = [s.stage for s in traj]
    assert stages == ["parse", "lexical_recall", "vector_recall", "older_expand", "fuse", "threshold", "pack"]
    older_step = next(s for s in traj if s.stage == "older_expand")
    assert older_step.detail.get("triggered") is True
    assert older_step.detail.get("solo") is True
    assert older_step.out_count == 1
    traj_blob = json.dumps([s.to_dict() for s in traj], ensure_ascii=False)
    assert secret_query not in traj_blob
    assert "solo memory" not in traj_blob
    assert older_global["id"] not in traj_blob

    # Recall metrics updated automatically
    metrics = rm.recall_metrics()
    assert metrics["totalRecalls"] == 1
    assert metrics["olderExpanded"] == 1
    assert metrics["olderExpandRate"] == 1.0


@pytest.mark.asyncio
async def test_b4_memory_turn_older_works_in_solo_mode_without_space():
    rows = [
        {
            "id": f"chat-{i}",
            "version": 1,
            "owner_id": "solo-user",
            "relationship_id": None,
            "field": "chat",
            "scope_type": "personal",
            "content": f"记录 {i}",
        }
        for i in range(32)
    ]
    older_row = {
        "id": "chat-older",
        "version": 1,
        "owner_id": "solo-user",
        "relationship_id": None,
        "field": "chat",
        "scope_type": "personal",
        "content": "我平时习惯晨跑",
    }
    turn = MemoryTurn.prepare("查一下我之前的跑步习惯", 2, plan_access("查一下我之前的跑步习惯"), "solo-user", None, rows)
    assert turn.has_older is True

    db = SimpleNamespace(rpc_as_admin=AsyncMock(return_value=[older_row]))
    found = await turn.older(db, "solo-user", None, "req-1", "tok-1", "跑步")
    assert found == [older_row]
    assert "chat-older" in turn.targets
    assert db.rpc_as_admin.await_args.args[1]["p_relationship"] is None


@pytest.mark.asyncio
async def test_vector_degradation_is_captured_in_trajectory_and_metrics():
    rm.reset_recall_metrics()
    svc = DualDomainMemoryService(
        Settings(_env_file=None, embedding_api_key="test", embedding_model="text-embedding-v3")
    )
    svc._vector_store = AsyncMock()
    svc._vector_backend = "in_memory_vector"
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.side_effect = TimeoutError("upstream timeout")

    traj: list[RecallStep] = []
    rows = [{"id": "m1", "version": 1, "owner_id": "u1", "scope_type": "personal", "content": "我习惯晚上十点看书"}]
    await svc.recall_for_chat(
        query="晚上看书习惯",
        user_id="u1",
        relationship_id=None,
        confirmed_memories=rows,
        trajectory=traj,
    )
    vec_step = next(s for s in traj if s.stage == "vector_recall")
    assert vec_step.degraded == "TimeoutError"
    assert "degraded=TimeoutError" in format_funnel(traj)

    snap = rm.recall_metrics()
    assert snap["vectorAttempted"] == 1
    assert snap["vectorDegraded"] == 1
    assert snap["vectorDegradedRate"] == 1.0


def test_admin_overview_exposes_zero_pii_recall_timings_and_public_traces_unchanged():
    settings = Settings(
        _env_file=None,
        admin_dashboard_secret="admin-secret-recall-test",
        enable_background_workers=False,
        memory_vector_backend="memory",
        backup_dir="/nonexistent-backups",
        llm_api_key="",
        database_url="",
    )
    rt = AppRuntime(settings)
    with TestClient(create_app(runtime_override=rt)) as client:
        resp = client.get("/v1/admin/overview", headers={"X-Admin-Secret": "admin-secret-recall-test"})
    assert resp.status_code == 200
    body = resp.json()
    assert "recallTimings" in body
    rt_metrics = body["recallTimings"]
    assert rt_metrics["windowMinutes"] == 60
    assert set(rt_metrics) >= {
        "windowMinutes",
        "maxSamples",
        "totalRecalls",
        "emptyRecallRate",
        "vectorDegradedRate",
        "olderExpandRate",
        "stages",
    }
    assert set(rt_metrics["stages"]["total"]) == {"samples", "p50Ms", "p95Ms"}

    # Verify chat_sources.public_traces() external shape stays 100% unchanged
    fake_result = SimpleNamespace(
        tool_calls=[{"tool": "recall_my_memories", "count": 2}],
        source_details={0: {"mode": "memory", "outcome": "ok", "personalCount": 2, "sharedCount": 0}},
    )
    assert public_traces(fake_result) == [
        {"mode": "memory", "outcome": "ok", "personalCount": 2, "sharedCount": 0, "tool": "recall_my_memories", "count": 2}
    ]
