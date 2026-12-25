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
    other_space_id = str(uuid4())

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
                        "id": mem_id_pending,
                        "version": 1,
                        "content": "未确认候选：不吃香菜（不应返回）",
                        "type": "preference",
                        "relationship_id": None,
                        "confirmation_state": "pending",
                        "lifecycle_state": "active",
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
                        "updated_at": "2026-12-21T02:00:00Z",
                    },
                ],
            }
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
        for forbidden in (mem_id_confirmed, mem_id_pending, mem_id_other_space, other_space_id, "version", "未确认候选", "专属记录", "被用户屏蔽"):
            assert forbidden not in raw_text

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
