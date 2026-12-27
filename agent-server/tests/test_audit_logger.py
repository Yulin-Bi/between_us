"""Unit and endpoint tests for zero-plaintext PostgreSQL audit logging (Phase 2 Task 4)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthUser
from app.config import Settings
from app.main import AppRuntime, create_app
from app.rails.audit_logger import (
    MAX_DETAIL_KEYS,
    MAX_DETAIL_VALUE_CHARS,
    REDACTED_VALUE,
    record_audit_event,
    sanitize_audit_detail,
)


def test_sanitize_audit_detail_masks_sensitive_stems_before_key_truncation():
    long_sensitive_key = ("a" * 270) + "_api_key"
    raw = {
        "api_key": "sk-live-secret-1234567890abcdef",
        "access_token": "tok_secret_value",
        "user_password": "my-secret-password",
        "client_secret": "shhh",
        "memory_content": "用户私密随记正文",
        "system_prompt": "hidden prompt",
        "user_query": "我昨晚为什么难过",
        "raw_message": "别告诉别人",
        "request_headers": {"Authorization": "Bearer abcdef1234567890"},
        "session_cookie": "sid=xyz",
        "authorization": "Bearer abcdef1234567890",
        "raw_password_id": "must-not-bypass-allowlist",
        long_sensitive_key: "should-be-redacted-even-after-truncation",
        # Exact allowlisted technical fields must pass through
        "credential_id": "cred_01",
        "key_fp": "sha256:abcd1234",
        "token_count": 420,
        "rule_ids": ["openai_compatible_key"],
        "categories": ["credential.api_key"],
        "violations": ["CREDENTIAL_LEAK"],
        "scope": "personal",
        "count": 3,
        "mode": "solo",
    }
    safe = sanitize_audit_detail(raw)

    for key in (
        "api_key",
        "access_token",
        "user_password",
        "client_secret",
        "memory_content",
        "system_prompt",
        "user_query",
        "raw_message",
        "request_headers",
        "session_cookie",
        "authorization",
        "raw_password_id",
    ):
        assert safe[key] == REDACTED_VALUE

    # Long key truncated but STILL masked because sensitive stem was matched BEFORE truncation.
    truncated_keys = [k for k in safe if k.startswith("aaaa")]
    assert len(truncated_keys) == 1
    assert safe[truncated_keys[0]] == REDACTED_VALUE

    # Allowlisted technical fields survive intact.
    assert safe["credential_id"] == "cred_01"
    assert safe["key_fp"] == "sha256:abcd1234"
    assert safe["token_count"] == 420
    assert safe["rule_ids"] == ["openai_compatible_key"]
    assert safe["categories"] == ["credential.api_key"]
    assert safe["violations"] == ["CREDENTIAL_LEAK"]
    assert safe["scope"] == "personal"
    assert safe["count"] == 3
    assert safe["mode"] == "solo"


def test_sanitize_audit_detail_enforces_credential_fallback_key_cap_and_value_cap():
    # Credential plaintext smuggled inside a benign key OR allowlisted field must still be masked!
    smuggled = {
        "benign_note": "我的密钥 sk-proj-1234567890abcdefghij",
        "scope": "sk-proj-1234567890abcdefghij",
        "nested": {"info": "postgres://admin:supersecret@db.internal/app"},
        "long_value": "x" * 2048,
    }
    safe = sanitize_audit_detail(smuggled)
    assert safe["benign_note"] == REDACTED_VALUE
    assert safe["scope"] == REDACTED_VALUE
    assert safe["nested"]["info"] == REDACTED_VALUE
    assert len(safe["long_value"]) <= MAX_DETAIL_VALUE_CHARS
    assert safe["long_value"].endswith("...[truncated]")

    # At most 64 non-system keys, while preserving system keys (`decision`, `request_id`).
    many = {f"k_{i}": i for i in range(100)}
    many["decision"] = "allow"
    many["request_id"] = "req-123"
    bounded = sanitize_audit_detail(many)
    non_sys = {k for k in bounded if k not in ("decision", "request_id")}
    assert len(non_sys) == MAX_DETAIL_KEYS
    assert bounded["decision"] == "allow"
    assert bounded["request_id"] == "req-123"


@pytest.mark.asyncio
async def test_record_audit_event_writes_sanitized_payload_and_degrades_silently():
    calls = []

    class FakeSupabase:
        async def rpc_as_admin(self, fn, params):
            calls.append((fn, params))
            return str(uuid4())

    actor = str(uuid4())
    req = str(uuid4())
    aid = await record_audit_event(
        FakeSupabase(),
        actor_id=actor,
        operation="privacy_firewall_block",
        purpose="personal_chat",
        status="blocked",
        scope_type="personal",
        layer="firewall",
        decision="block",
        reason_code="credential_detected",
        request_id=req,
        detail={
            "rule_ids": ["openai_compatible_key"],
            "query": "sk-1234567890abcdefghij",
        },
    )
    assert aid is not None
    assert len(calls) == 1
    fn, params = calls[0]
    assert fn == "record_memory_audit"
    assert params["p_actor"] == actor
    assert params["p_request_id"] == req
    assert params["p_detail"]["rule_ids"] == ["openai_compatible_key"]
    assert params["p_detail"]["query"] == REDACTED_VALUE

    # Exception degrades silently without raising.
    broken = SimpleNamespace(rpc_as_admin=AsyncMock(side_effect=RuntimeError("db down")))
    assert await record_audit_event(broken, operation="memory_recall", detail={"scope": "personal"}) is None


def test_main_endpoints_emit_zero_pii_audit_events_for_admin_preview_recall_and_firewall():
    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
        admin_dashboard_secret="admin-secret-xyz",
        admin_allow_content_preview=True,
    )
    rt = AppRuntime(settings)
    uid = str(uuid4())
    rel_id = str(uuid4())
    req_id = str(uuid4())
    audit_calls: list[dict] = []

    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="tok", email="u@test.invalid"))
    rt.supabase.rpc_as_user = AsyncMock(side_effect=lambda _t, fn, _p: True if fn == "verify_relationship_membership" else {"claimed": True, "mode": "stream", "token": str(uuid4())})
    rt.admin_monitor.list_memories = AsyncMock(return_value={"connected": True, "items": [{"id": "m1"}]})
    rt.admin_monitor.list_vectors = AsyncMock(return_value={"connected": True, "items": [{"doc_id": "v1"}, {"doc_id": "v2"}]})

    async def fake_admin(fn, params):
        if fn == "record_memory_audit":
            audit_calls.append(params)
            return str(uuid4())
        if fn == "chat_recall_ledger":
            return [{
                "id": str(uuid4()),
                "version": 1,
                "owner_id": uid,
                "scope_type": "personal",
                "relationship_id": None,
                "field": "inferred",
                "content": "我平时最喜欢喝无糖热拿铁咖啡",
                "updated_at": "2026-12-20T08:00:00Z",
            }]
        if fn == "chat_request_context":
            return {"history": [], "confirmed_memories": [], "chat_memory_version": 2}
        if fn == "finish_chat_request":
            return {
                "status": "completed",
                "answer": "为了保护双方隐私边界，我已拦截可能涉及未授权原文或内部标识的片段。",
                "threadId": str(uuid4()),
                "userMessageId": str(uuid4()),
                "assistantMessageId": str(uuid4()),
            }
        if fn == "start_negotiation_generation":
            return {"topic": "周末安排", "briefs": []}
        if fn == "generation_action":
            return {"ok": True}
        return {}

    async def fake_stream(**_kwargs):
        yield {
            "type": "result",
            "result": SimpleNamespace(
                answer="为了保护双方隐私边界，我已拦截可能涉及未授权原文或内部标识的片段。",
                recalled_memories=[],
                tool_calls=[],
                draft_actions=[],
                privacy_audit={"passed": False, "violations": ["UUID_LEAK"]},
                context_stats={"mode": "space"},
                memory_action=None,
                memory_action_blocked=True,
                credential_rule_ids=("openai_compatible_key",),
                credential_categories=("credential.api_key",),
            ),
        }

    rt.supabase.rpc_as_admin = fake_admin
    rt.personal_engine.stream_turn = fake_stream
    rt.mediator_engine.generate_proposal = AsyncMock(side_effect=PermissionError("privacy leak"))

    with TestClient(create_app(runtime_override=rt)) as client:
        # 1. Admin preview endpoints (includePreview=true) record audit events; includePreview=false does not.
        assert client.get("/v1/admin/memories", headers={"X-Admin-Secret": "admin-secret-xyz"}).status_code == 200
        assert len(audit_calls) == 0
        assert client.get(
            "/v1/admin/memories?includePreview=true",
            headers={"X-Admin-Secret": "admin-secret-xyz"},
        ).status_code == 200
        assert client.get(
            "/v1/admin/vectors?includePreview=true",
            headers={"X-Admin-Secret": "admin-secret-xyz"},
        ).status_code == 200

        # 2. /v1/memory/recall records one aggregated zero-PII audit event.
        recall_resp = client.post(
            "/v1/memory/recall",
            headers={"Authorization": "Bearer tok"},
            json={"query": "无糖热拿铁咖啡", "relationshipId": rel_id, "topK": 5},
        )
        assert recall_resp.status_code == 200

        # 3. Chat privacy firewall block + credential guard block emit zero-PII audit events.
        chat_resp = client.post(
            "/v1/personal-agent",
            headers={"Authorization": "Bearer tok"},
            json={
                "requestId": req_id,
                "relationshipId": rel_id,
                "message": "我的密钥 sk-1234567890abcdefghij",
                "consent": True,
            },
        )
        assert chat_resp.status_code == 200

        # 4. Negotiation privacy firewall block emits zero-PII audit event.
        neg_resp = client.post(
            "/v1/negotiation",
            headers={"Authorization": "Bearer tok"},
            json={
                "action": "generate",
                "negotiationId": str(uuid4()),
                "version": 1,
                "requestId": str(uuid4()),
            },
        )
        assert neg_resp.status_code == 422

    ops = [call["p_operation"] for call in audit_calls]
    assert ops == [
        "admin_preview_memories",
        "admin_preview_vectors",
        "memory_recall",
        "privacy_firewall_block",
        "credential_guard_block",
        "privacy_firewall_block",
    ]
    serialized = str(audit_calls)
    for forbidden in ("无糖热拿铁咖啡", "无糖热拿铁", "sk-1234567890abcdefghij", "周末安排"):
        assert forbidden not in serialized
    recall_audit = audit_calls[2]
    assert recall_audit["p_detail"]["scope"] == "all"
    assert recall_audit["p_detail"]["count"] == 1
    assert recall_audit["p_detail"]["vector_backend"] == "lexical_only"
    fw_audit = audit_calls[3]
    assert fw_audit["p_detail"]["violations"] == ["UUID_LEAK"]
    cred_audit = audit_calls[4]
    assert cred_audit["p_detail"]["rule_ids"] == ["openai_compatible_key"]
    assert cred_audit["p_detail"]["categories"] == ["credential.api_key"]
    neg_audit = audit_calls[5]
    assert neg_audit["p_purpose"] == "negotiation"
    assert neg_audit["p_detail"]["violations"] == ["PRIVACY_DISCLOSURE_BLOCKED"]
