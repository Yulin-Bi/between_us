"""Unit tests for Phase 3 discrete importance mapping, tiered decay, consolidation event_at, and bitemporal recall."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService, RecalledMemory
from app.memory.filter_expr import (
    FilterGroup,
    FilterLogic,
    SYSTEM_IMPORTANCE_CATEGORY_FIELD,
    SYSTEM_LIFECYCLE_FIELD,
    SYSTEM_T_EVENT_FIELD,
    SYSTEM_T_INVALID_FIELD,
    SYSTEM_TIER_FIELD,
    T_EVENT_UNKNOWN,
    T_INVALID_OPEN,
)
from app.memory.importance import (
    IMPORTANCE_CATEGORY_SCORES,
    derive_importance_category,
    derive_memory_tier,
    importance_score_for_category,
    tiered_recency_decay,
)
from app.memory.pgvector_adapter import InMemoryBaseVectorStore, PGVectorBaseVectorStore
from app.memory.ranking import secondary_rank


def test_discrete_importance_mapping_and_tier_derivation() -> None:
    assert IMPORTANCE_CATEGORY_SCORES == {
        "identity": 0.95,
        "rule": 0.90,
        "preference": 0.80,
        "relation": 0.75,
        "knowledge": 0.65,
        "default": 0.50,
        "transient": 0.30,
    }
    assert importance_score_for_category("IDENTITY") == 0.95
    assert importance_score_for_category("unknown_cat") == 0.50
    assert derive_importance_category(field_name="avoid") == "rule"
    assert derive_importance_category(domain="personal_preference") == "preference"
    assert derive_importance_category(domain="shared_fact") == "relation"
    assert derive_importance_category(memory_type="life_goal") == "knowledge"
    assert derive_importance_category(memory_type="preference", explicit="identity") == "identity"
    assert derive_importance_category(memory_type="preference", explicit="invalid_value") == "preference"

    assert derive_memory_tier(memory_type="preference") == "core"
    assert derive_memory_tier(memory_type="habit_pattern") == "procedural"
    assert derive_memory_tier(memory_type="emotional_trigger") == "episodic"
    assert derive_memory_tier(domain="shared_fact") == "semantic"


def test_tiered_recency_decay_schedules_and_floors() -> None:
    now = datetime(2026, 6, 15, tzinfo=timezone.utc)
    two_years_ago = now - timedelta(days=730)

    # identity / rule: 365d half-life, floor 0.85
    assert tiered_recency_decay(two_years_ago, importance_category="identity", now=now) == pytest.approx(0.85)
    assert tiered_recency_decay(two_years_ago, importance_category="rule", now=now) == pytest.approx(0.85)
    assert tiered_recency_decay(now - timedelta(days=30), importance_category="identity", now=now) > 0.94

    # preference / relation: 120d half-life, floor 0.60
    assert tiered_recency_decay(two_years_ago, importance_category="preference", now=now) == pytest.approx(0.60)
    assert tiered_recency_decay(two_years_ago, importance_category="relation", now=now) == pytest.approx(0.60)

    # knowledge / default: 45d half-life, floor 0.25
    assert tiered_recency_decay(now - timedelta(days=45), importance_category="default", now=now) == pytest.approx(0.50, abs=1e-4)
    assert tiered_recency_decay(two_years_ago, importance_category="knowledge", now=now) == pytest.approx(0.25)

    # transient: 14d half-life, floor 0.15
    assert tiered_recency_decay(now - timedelta(days=14), importance_category="transient", now=now) == pytest.approx(0.50, abs=1e-4)
    assert tiered_recency_decay(now - timedelta(days=90), importance_category="transient", now=now) == pytest.approx(0.15)


def test_secondary_rank_uses_importance_category_inside_score_band() -> None:
    now = datetime(2026, 6, 15, tzinfo=timezone.utc)
    same_time = now - timedelta(days=10)
    items = [
        SimpleNamespace(mem_id="band1-top", score=0.95, domain="personal_inferred", importance_category="transient", updated_at=same_time),
        SimpleNamespace(mem_id="band2-transient", score=0.80, domain="personal_inferred", importance_category="transient", updated_at=same_time),
        SimpleNamespace(mem_id="band2-identity", score=0.77, domain="personal_inferred", importance_category="identity", updated_at=same_time),
    ]
    ranked = secondary_rank(items, calibrated=True, score_band=0.05, now=now)
    # Inter-band relevance is strictly preserved, while inside [0.75, 0.80] identity outranks transient!
    assert [x.mem_id for x in ranked] == ["band1-top", "band2-identity", "band2-transient"]


@pytest.mark.asyncio
async def test_consolidation_extracts_explicit_event_at_never_fabricates_and_falls_back_importance() -> None:
    memo_dated = {
        "id": "memo-1",
        "kind": "memo",
        "content": "2026-05-01 在杭州参加了半程马拉松，跑完很有成就感",
        "created_at": "2026-05-03T10:00:00Z",
    }
    memo_habit = {
        "id": "memo-2",
        "kind": "memo",
        "content": "我平时对花生严重过敏，点菜必须避开花生",
        "created_at": "2026-05-04T10:00:00Z",
    }
    model = AsyncMock()
    model.invoke.return_value = SimpleNamespace(
        parser_content={
            "candidates": [
                {
                    "memory_type": "life_goal",
                    "content": "你在2026年5月1日完成了杭州半程马拉松",
                    "decision": "new",
                    "related": None,
                    "event_at": "2026-05-01",
                    "importance_category": "invalid_category_from_llm",
                    "evidence": [{"source": "s1", "quote": "2026-05-01 在杭州参加了半程马拉松"}],
                },
                {
                    "memory_type": "preference",
                    "content": "你对花生严重过敏，饮食必须避开花生",
                    "decision": "new",
                    "related": None,
                    "event_at": "昨天",  # malformed relative text -> must NOT fabricate created_at!
                    "importance_category": "rule",
                    "evidence": [{"source": "s2", "quote": "对花生严重过敏，点菜必须避开花生"}],
                },
            ]
        }
    )
    svc = MemoryConsolidationService(Settings(_env_file=None), llm_override=model)
    result = await svc.consolidate(memos=[memo_dated, memo_habit])
    model.invoke.assert_awaited_once()
    assert len(result.accepted_candidates) == 2

    dated, allergy = result.accepted_candidates
    assert dated["event_at"] == "2026-05-01T00:00:00+08:00"
    assert dated["importance_category"] == "knowledge"  # deterministic fallback for life_goal
    assert dated["memory_tier"] == "semantic"

    assert allergy["event_at"] is None  # NEVER fabricated from created_at (2026-05-04)
    assert allergy["importance_category"] == "rule"
    assert allergy["memory_tier"] == "core"


@pytest.mark.asyncio
async def test_bitemporal_recall_pushes_event_window_with_unknown_sentinel_and_preserves_dateless_memories() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    svc = DualDomainMemoryService(
        Settings(_env_file=None, embedding_api_key="fixture", embedding_model="text-embedding-v3"),
        supabase=AsyncMock(),
    )
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1.0, 0.0]

    # 1. RecalledMemory omits new internal fields from to_dict().
    sample = RecalledMemory(
        mem_id="m1",
        domain="personal_inferred",
        content="喜欢吃清淡",
        score=0.8,
        event_at=now,
        importance_category="rule",
        memory_tier="core",
    )
    d = sample.to_dict()
    assert set(d) == {"id", "domain", "type", "content", "score", "source"}

    # 2. sync_ledger_vectors writes unit_id, multi-dim scopes, and bitemporal sentinels.
    mem_store = InMemoryBaseVectorStore()
    svc._vector_store = mem_store
    svc._embedder.embed_documents.return_value = [[1.0, 0.0], [0.0, 1.0]]
    uid1, uid2 = str(uuid4()), str(uuid4())
    await svc.sync_ledger_vectors(
        [
            {
                "id": uid1,
                "version": 1,
                "scope_type": "personal",
                "owner_id": "owner-1",
                "memory_type": "preference",
                "importance_category": "rule",
                "content": "绝对不吃花生",
                "event_at": None,
            },
            {
                "id": uid2,
                "version": 1,
                "scope_type": "shared",
                "relationship_id": "rel-1",
                "memory_type": "shared_fact",
                "content": "去海边露营",
                "event_at": "2026-05-20T00:00:00+08:00",
            },
        ],
        prune_missing=False,
    )
    saved = mem_store._docs[svc._SEMANTIC_COLLECTION]
    assert saved[f"ledger:{uid1}"]["unit_id"] == uid1
    assert saved[f"ledger:{uid1}"]["scope_user"] == "owner-1"
    assert saved[f"ledger:{uid1}"]["scope_space"] == ""
    assert saved[f"ledger:{uid1}"]["scope_channel"] == "ledger"
    assert saved[f"ledger:{uid1}"]["metadata"][SYSTEM_T_EVENT_FIELD] == T_EVENT_UNKNOWN
    assert saved[f"ledger:{uid1}"]["metadata"][SYSTEM_T_INVALID_FIELD] == T_INVALID_OPEN
    assert saved[f"ledger:{uid1}"]["metadata"][SYSTEM_IMPORTANCE_CATEGORY_FIELD] == "rule"
    assert saved[f"ledger:{uid1}"]["metadata"][SYSTEM_TIER_FIELD] == "core"
    assert saved[f"ledger:{uid1}"]["metadata"][SYSTEM_LIFECYCLE_FIELD] == "active"

    assert saved[f"ledger:{uid2}"]["unit_id"] == uid2
    assert saved[f"ledger:{uid2}"]["scope_space"] == "rel-1"
    assert saved[f"ledger:{uid2}"]["metadata"][SYSTEM_T_EVENT_FIELD] > 0

    # 3. Non-attribute time query pushes build_event_window_filter to rank_scope_hints
    #    AND matches in-memory candidate via structured event_at while keeping undated memories!
    pg_store = Mock(spec=PGVectorBaseVectorStore)
    older_id = str(uuid4())
    older_content = "上个月在海边露营看日落"
    pg_store.rank_ledger.return_value = []
    pg_store.rank_scope_hints.return_value = [
        {
            "id": older_id,
            "version": 1,
            "scope_id": "personal:owner-1",
            "score": 0.72,
            "content_sha256": hashlib.sha256(older_content.encode()).hexdigest(),
        }
    ]
    svc._vector_store = pg_store
    svc._supabase.rpc_as_admin.return_value = [
        {
            "id": older_id,
            "version": 1,
            "scope_type": "personal",
            "owner_id": "owner-1",
            "relationship_id": None,
            "field": "inferred",
            "content": older_content,
            "event_at": "2026-05-15T00:00:00+08:00",
            "importance_category": "default",
            "memory_tier": "episodic",
        }
    ]

    page_32 = [
        {
            "id": str(uuid4()),
            "owner_id": "owner-1",
            "scope_type": "personal",
            "version": 1,
            "content": f"无关的日常记录编号{i}",
            "event_at": None,
        }
        for i in range(30)
    ]
    # Include one in-window memory whose content omits the date, one undated memory with
    # semantic/topic match, and one unrelated memory inside the same date window (must NOT leak).
    in_window_id = str(uuid4())
    undated_id = str(uuid4())
    unrelated_same_month_id = str(uuid4())
    page_32 = page_32[:29]
    page_32.extend(
        [
            {
                "id": in_window_id,
                "owner_id": "owner-1",
                "scope_type": "personal",
                "version": 1,
                "content": "去海边露营搭帐篷看星星",
                "event_at": "2026-05-18T00:00:00+08:00",
            },
            {
                "id": undated_id,
                "owner_id": "owner-1",
                "scope_type": "personal",
                "version": 1,
                "content": "我平时非常热爱海边露营活动",
                "event_at": None,
            },
            {
                "id": unrelated_same_month_id,
                "owner_id": "owner-1",
                "scope_type": "personal",
                "version": 1,
                "content": "公司季度财务预算汇报总结",
                "event_at": "2026-05-18T00:00:00+08:00",
            },
        ]
    )

    recalled = await svc.recall_for_chat(
        query="上个月海边露营发生了什么",
        user_id="owner-1",
        relationship_id=None,
        confirmed_memories=page_32,
        now=now,
    )
    pg_store.rank_scope_hints.assert_awaited_once()
    pushed_filter = pg_store.rank_scope_hints.await_args.kwargs.get("filter_expr")
    assert isinstance(pushed_filter, FilterGroup)
    assert pushed_filter.logic is FilterLogic.OR
    # Both the structured event_at memory AND the undated (event_at=None) memory are recalled,
    # while the unrelated memory from the same month is NOT falsely promoted!
    recalled_ids = {m.mem_id for m in recalled if m.score >= 0.25}
    assert in_window_id in recalled_ids
    assert undated_id in recalled_ids
    assert older_id in recalled_ids
    assert unrelated_same_month_id not in recalled_ids

    # 4. Attribute query ("今年有什么忌口") MUST NOT push down an event time filter!
    pg_store.rank_scope_hints.reset_mock()
    await svc.recall_for_chat(
        query="我今年有什么忌口",
        user_id="owner-1",
        relationship_id=None,
        confirmed_memories=page_32,
        now=now,
    )
    pg_store.rank_scope_hints.assert_awaited_once()
    assert "filter_expr" not in pg_store.rank_scope_hints.await_args.kwargs
