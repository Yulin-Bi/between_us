"""Tests for fast read-only POST /v1/memory/recall endpoint (auth, hard isolation, zero-UUID/zero-LLM)."""

from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth import AuthUser
from app.config import Settings
from app.main import AppRuntime, create_app


def _make_runtime() -> AppRuntime:
    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
        llm_api_key="",  # Explicitly unconfigured -> proves ZERO LLM calls!
    )
    return AppRuntime(settings)


def test_memory_recall_solo_enforces_hard_personal_isolation_and_hides_uuids():
    rt = _make_runtime()
    uid = str(uuid4())
    mem_id_confirmed = str(uuid4())
    mem_id_pending = str(uuid4())
    mem_id_other_space = str(uuid4())
    mem_id_companion_chat = str(uuid4())
    other_space_id = str(uuid4())
    companion_space_id = str(uuid4())
    chat_memory_enabled = True

    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))

    async def fake_rpc_user(_token: str, fn: str, _params: dict):
        if fn == "personal_portraits":
            return {
                "paused": False,
                "memories": [
                    {
                        "id": mem_id_confirmed,
                        "version": 3,
                        "content": "点菜时不吃香菜，偏好少冰燕麦拿铁",
                        "type": "preference",
                        "relationship_id": None,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "diet",
                        "updated_at": "2026-12-20T01:00:00Z",
                    },
                    {
                        "id": mem_id_companion_chat,
                        "version": 1,
                        "content": "我爱喝纯茶，不爱喝奶茶。",
                        "type": "episode",
                        "relationship_id": companion_space_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T08:46:03Z",
                    },
                    {
                        "id": mem_id_pending,
                        "version": 1,
                        "content": "未确认候选：不吃香菜（不应返回）",
                        "type": "preference",
                        "relationship_id": None,
                        "confirmation_state": "pending",
                        "lifecycle_state": "active",
                        "context_tag": None,
                        "updated_at": "2026-12-21T01:00:00Z",
                    },
                    {
                        "id": mem_id_other_space,
                        "version": 2,
                        "content": "某关系空间专属记录：不吃香菜",
                        "type": "fact",
                        "relationship_id": other_space_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-21T02:00:00Z",
                    },
                ],
            }
        if fn == "space_directory":
            return {
                "spaces": [
                    {"id": companion_space_id, "name": "Mango 猫狗", "is_companion": True},
                    {"id": other_space_id, "name": "小窝", "is_companion": False},
                ],
            }
        if fn == "chat_memory_access":
            return {"enabled": chat_memory_enabled, "version": 1}
        if fn == "personal_memory_state":
            return {
                "paused": False,
                "analysis_enabled": True,
                "entries": [
                    {"id": str(uuid4()), "field": "tone", "value": "沟通时希望温和简短", "version": 1, "suppressed": False},
                    {"id": str(uuid4()), "field": "avoid", "value": "被用户屏蔽的偏好", "version": 1, "suppressed": True},
                ],
            }
        raise AssertionError(f"Unexpected RPC {fn}")

    rt.supabase.rpc_as_user = fake_rpc_user
    rt.supabase.rpc_as_admin = AsyncMock(side_effect=AssertionError("Solo mode must not call admin shared ledger"))

    with TestClient(create_app(runtime_override=rt)) as client:
        # 1. Missing auth header -> 401
        unauth = client.post("/v1/memory/recall", json={"query": "香菜"})
        assert unauth.status_code == 401

        # 2. Solo personal recall -> returns ONLY confirmed global personal memory, ZERO UUID/version
        resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "香菜", "topK": 5},
        )
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-store"
        body = resp.json()
        assert body["scope"] == "personal"
        assert body["count"] == 1
        item = body["memories"][0]
        assert item["domain"] == "personal_inferred"
        assert "不吃香菜" in item["content"]
        assert item["updatedAt"] == "2026-12-20 09:00"
        assert set(item.keys()) == {"domain", "content", "score", "updatedAt"}
        raw_text = resp.text
        for forbidden in (mem_id_confirmed, mem_id_pending, mem_id_other_space, mem_id_companion_chat, other_space_id, companion_space_id, "version", "未确认候选", "专属记录", "被用户屏蔽"):
            assert forbidden not in raw_text

        # 2b. Solo companion-space chat memory IS recalled when chat_memory_access is enabled
        tea_resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "纯茶", "topK": 5},
        )
        assert tea_resp.status_code == 200
        tea_body = tea_resp.json()
        assert tea_body["count"] == 1
        assert tea_body["memories"][0]["domain"] == "personal_chat"
        assert tea_body["memories"][0]["content"] == "我爱喝纯茶，不爱喝奶茶。"
        assert companion_space_id not in tea_resp.text
        assert mem_id_companion_chat not in tea_resp.text

        # 2c. Revoking chat_memory_access immediately blocks solo companion chat memory
        chat_memory_enabled = False
        revoked_resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "纯茶", "topK": 5},
        )
        assert revoked_resp.status_code == 200
        assert revoked_resp.json()["memories"] == []
        chat_memory_enabled = True

        # 3. Unrelated query -> clean empty list (no baseline preferences dumped on unrelated query)
        empty_resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "护照放哪儿了"},
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["memories"] == []

        # 4. Requesting scope="shared" without relationshipId -> hard-isolated empty result
        shared_in_solo = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "香菜", "scope": "shared"},
        )
        assert shared_in_solo.status_code == 200
        assert shared_in_solo.json()["memories"] == []


def test_memory_recall_with_relationship_verifies_membership_and_labels_domains():
    rt = _make_runtime()
    uid = str(uuid4())
    rel_id = str(uuid4())
    peer_id = str(uuid4())
    p_mem_id = str(uuid4())
    s_mem_id = str(uuid4())
    peer_mem_id = str(uuid4())

    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))

    # Case A: Non-member -> 403 FORBIDDEN without touching ledger
    rt.supabase.rpc_as_user = AsyncMock(return_value=False)
    rt.supabase.rpc_as_admin = AsyncMock(side_effect=AssertionError("Must not read ledger for non-member"))

    with TestClient(create_app(runtime_override=rt)) as client:
        denied = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "咖喱饭", "relationshipId": rel_id},
        )
        assert denied.status_code == 403

        # Case B: Verified member -> reads personal + shared, strips UUIDs, drops peer private row
        rt.supabase.rpc_as_user = AsyncMock(return_value=True)
        rt.supabase.rpc_as_admin = AsyncMock(
            return_value=[
                {
                    "id": p_mem_id,
                    "version": 4,
                    "owner_id": uid,
                    "scope_type": "personal",
                    "relationship_id": None,
                    "field": "inferred",
                    "content": "晚饭吃咖喱饭时别放香菜",
                    "updated_at": "2026-12-20T10:00:00Z",
                },
                {
                    "id": s_mem_id,
                    "version": 2,
                    "owner_id": None,
                    "scope_type": "shared",
                    "relationship_id": rel_id,
                    "field": "shared",
                    "content": "共同约定：周五晚一起做咖喱饭",
                    "updated_at": "2026-12-21T12:00:00Z",
                },
                {
                    "id": peer_mem_id,
                    "version": 1,
                    "owner_id": peer_id,
                    "scope_type": "personal",
                    "relationship_id": None,
                    "field": "chat",
                    "content": "对方私聊：咖喱饭太辣了",
                    "updated_at": "2026-12-21T13:00:00Z",
                },
            ]
        )

        ok_resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "周五晚饭咖喱饭", "relationshipId": rel_id, "topK": 6},
        )
        assert ok_resp.status_code == 200
        data = ok_resp.json()
        assert data["count"] == 2
        domains = {m["domain"] for m in data["memories"]}
        assert domains == {"personal_inferred", "shared_fact"}
        assert "对方私聊" not in ok_resp.text
        for secret_id in (uid, rel_id, peer_id, p_mem_id, s_mem_id, peer_mem_id):
            assert secret_id not in ok_resp.text


def test_memory_recall_space_includes_own_space_chat_memory_and_isolates_other_spaces():
    rt = _make_runtime()
    uid = str(uuid4())
    rel_id = str(uuid4())
    companion_id = str(uuid4())
    other_rel_id = str(uuid4())
    own_chat_id = str(uuid4())
    comp_chat_id = str(uuid4())
    other_chat_id = str(uuid4())

    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))

    async def fake_rpc_user(_token: str, fn: str, _params: dict):
        if fn == "verify_relationship_membership":
            return True
        if fn == "chat_memory_access":
            return {"enabled": True, "version": 2}
        if fn == "space_directory":
            return {
                "spaces": [
                    {"id": companion_id, "name": "Mango 猫狗", "is_companion": True},
                    {"id": rel_id, "name": "小窝", "is_companion": False},
                    {"id": other_rel_id, "name": "朋友空间", "is_companion": False},
                ],
            }
        if fn == "personal_portraits":
            return {
                "paused": False,
                "memories": [
                    {
                        "id": own_chat_id,
                        "version": 1,
                        "content": "在这个空间聊过：周末去西湖喝龙井纯茶",
                        "type": "episode",
                        "relationship_id": rel_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T09:00:00Z",
                    },
                    {
                        "id": comp_chat_id,
                        "version": 1,
                        "content": "个人陪伴空间私聊：我爱喝纯茶",
                        "type": "episode",
                        "relationship_id": companion_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T08:46:00Z",
                    },
                    {
                        "id": other_chat_id,
                        "version": 1,
                        "content": "另一段关系私聊：去喝乌龙纯茶",
                        "type": "episode",
                        "relationship_id": other_rel_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T08:50:00Z",
                    },
                ],
            }
        raise AssertionError(f"Unexpected RPC {fn}")

    rt.supabase.rpc_as_user = fake_rpc_user
    rt.supabase.rpc_as_admin = AsyncMock(return_value=[])

    with TestClient(create_app(runtime_override=rt)) as client:
        resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "纯茶", "relationshipId": rel_id, "topK": 6},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 2
        contents = [m["content"] for m in body["memories"]]
        assert all(m["domain"] == "personal_chat" for m in body["memories"])
        assert any("西湖喝龙井纯茶" in c for c in contents)
        assert any("我爱喝纯茶" in c for c in contents)
        assert "另一段关系私聊" not in resp.text


def test_memory_recall_preserves_held_back_chat_memory_under_calibrated_rerank():
    from datetime import datetime, timezone

    from app.memory.dual_domain import RecallStep, RecalledMemory

    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
        llm_api_key="",
        memory_rerank_enabled=True,
        memory_rerank_include_chat=False,
        memory_rerank_min_score=0.45,
    )
    rt = AppRuntime(settings)
    uid = str(uuid4())
    companion_id = str(uuid4())
    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))

    async def fake_rpc_user(_token: str, fn: str, _params: dict):
        if fn == "personal_portraits":
            return {
                "paused": False,
                "memories": [
                    {
                        "id": str(uuid4()),
                        "version": 1,
                        "content": "我爱喝纯茶，不爱喝奶茶。",
                        "type": "episode",
                        "relationship_id": companion_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T08:46:03Z",
                    },
                ],
            }
        if fn == "space_directory":
            return {"spaces": [{"id": companion_id, "name": "Mango 猫狗", "is_companion": True}]}
        if fn == "chat_memory_access":
            return {"enabled": True, "version": 1}
        if fn == "personal_memory_state":
            return {"paused": False, "analysis_enabled": True, "entries": []}
        raise AssertionError(f"Unexpected RPC {fn}")

    async def fake_recall_for_chat(*, trajectory=None, **_kwargs):
        if trajectory is not None:
            trajectory.append(
                RecallStep(
                    stage="rerank",
                    channel="aliyun",
                    in_count=1,
                    out_count=1,
                    cost_ms=10.0,
                    detail={"calibrated": True, "rerank_excluded_chat": 1},
                )
            )
        return [
            RecalledMemory(
                mem_id=str(uuid4()),
                domain="personal_inferred",
                content="我爱喝纯茶，不爱喝奶茶。",
                score=0.32,  # Local score >= 0.25 but < calibrated min_score 0.45
                memory_type="episode",
                source="supabase_ledger",
                updated_at=datetime(2026, 12, 26, 8, 46, 3, tzinfo=timezone.utc),
                can_draft=True,
                field_name="chat",
            )
        ]

    rt.supabase.rpc_as_user = fake_rpc_user
    rt.memory.recall_for_chat = fake_recall_for_chat

    with TestClient(create_app(runtime_override=rt)) as client:
        resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "喜欢喝什么茶", "topK": 5},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["memories"][0]["domain"] == "personal_chat"
        assert body["memories"][0]["content"] == "我爱喝纯茶，不爱喝奶茶。"


def test_memory_recall_1a_semantic_vector_hits_chat_memory_without_bigram_overlap():
    from types import SimpleNamespace

    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
        llm_api_key="",
        embedding_api_key="test-embed-key",
        embedding_model="text-embedding-v4",
    )
    rt = AppRuntime(settings)
    uid = str(uuid4())
    companion_id = str(uuid4())
    tea_id = str(uuid4())

    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))

    async def fake_rpc_user(_token: str, fn: str, _params: dict):
        if fn == "personal_portraits":
            return {
                "paused": False,
                "memories": [
                    {
                        "id": tea_id,
                        "version": 1,
                        "content": "我爱喝纯茶，不爱喝奶茶。",
                        "type": "episode",
                        "relationship_id": companion_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T08:46:03Z",
                    },
                ],
            }
        if fn == "space_directory":
            return {"spaces": [{"id": companion_id, "name": "Mango 猫狗", "is_companion": True}]}
        if fn == "chat_memory_access":
            return {"enabled": True, "version": 1}
        if fn == "personal_memory_state":
            return {"paused": False, "analysis_enabled": True, "entries": []}
        raise AssertionError(f"Unexpected RPC {fn}")

    rank_ledger = AsyncMock(return_value=[(f"ledger:{tea_id}", "我爱喝纯茶，不爱喝奶茶。", 0.78)])
    rt.supabase.rpc_as_user = fake_rpc_user
    rt.supabase.rpc_as_admin = AsyncMock(return_value=None)

    with TestClient(create_app(runtime_override=rt)) as client:
        # Patch after FastAPI lifespan initializes rt.memory
        rt.memory._vector_store = SimpleNamespace(rank_ledger=rank_ledger)
        rt.memory._embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[0.5, 0.5, 0.5, 0.5]))
        # Zero bigram overlap with "我爱喝纯茶，不爱喝奶茶。" -> must hit via personal vector scope!
        resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "用户饮品偏好", "topK": 5},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["memories"][0]["domain"] == "personal_chat"
        assert body["memories"][0]["content"] == "我爱喝纯茶，不爱喝奶茶。"
        sent_candidates = rank_ledger.await_args.args[2]
        assert sent_candidates == [{"doc_id": f"ledger:{tea_id}", "scope_id": f"personal:{uid}", "version": 1}]


def test_memory_recall_prioritizes_direct_semantic_hit_ahead_of_fallback_preferences():
    from types import SimpleNamespace

    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
        llm_api_key="",
        embedding_api_key="test-embed-key",
        embedding_model="text-embedding-v4",
    )
    rt = AppRuntime(settings)
    uid = str(uuid4())
    companion_id = str(uuid4())
    tea_id = str(uuid4())

    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))

    async def fake_rpc_user(_token: str, fn: str, _params: dict):
        if fn == "personal_portraits":
            return {
                "paused": False,
                "memories": [
                    {
                        "id": tea_id,
                        "version": 1,
                        "content": "我爱喝纯茶，不爱喝奶茶。",
                        "type": "episode",
                        "relationship_id": companion_id,
                        "confirmation_state": "confirmed",
                        "lifecycle_state": "active",
                        "context_tag": "chat",
                        "updated_at": "2026-12-26T08:46:03Z",
                    },
                ],
            }
        if fn == "space_directory":
            return {"spaces": [{"id": companion_id, "name": "Mango 猫狗", "is_companion": True}]}
        if fn == "chat_memory_access":
            return {"enabled": True, "version": 1}
        if fn == "personal_memory_state":
            return {
                "paused": False,
                "analysis_enabled": True,
                "entries": [
                    {"id": f"p{i}", "version": 1, "field": "tone", "value": f"通用沟通风格偏好条目{i}"}
                    for i in range(5)
                ],
            }
        raise AssertionError(f"Unexpected RPC {fn}")

    rank_ledger = AsyncMock(return_value=[(f"ledger:{tea_id}", "我爱喝纯茶，不爱喝奶茶。", 0.72)])
    rt.supabase.rpc_as_user = fake_rpc_user
    rt.supabase.rpc_as_admin = AsyncMock(return_value=None)

    with TestClient(create_app(runtime_override=rt)) as client:
        rt.memory._vector_store = SimpleNamespace(rank_ledger=rank_ledger)
        rt.memory._embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[0.5, 0.5, 0.5, 0.5]))
        # Even with 5 generic profile preferences and topK=5, direct drink hit must rank #1!
        resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "用户饮品偏好", "topK": 5},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 5
        assert body["memories"][0]["domain"] == "personal_chat"
        assert body["memories"][0]["content"] == "我爱喝纯茶，不爱喝奶茶。"
