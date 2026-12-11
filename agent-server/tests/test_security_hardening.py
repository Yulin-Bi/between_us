"""Regression tests for Batch-1 security, privacy, dry-run, and buffered SSE fixes."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthUser, SupabaseRpcError
from app.config import Settings
from app.main import AppRuntime, create_app


def _parse_sse(raw: str) -> list[dict]:
    frames = []
    for line in raw.splitlines():
        if line.startswith("data: "):
            frames.append(json.loads(line[len("data: ") :]))
    return frames


def test_buffered_mode_holds_deltas_until_commit_and_emits_zero_text_on_revocation():
    """P0-02: In buffered mode, if finish_chat_request fails (e.g. STALE_CONTEXT), zero text leaks."""
    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
    )
    rt = AppRuntime(settings)
    uid = str(uuid4())
    rid = str(uuid4())
    req_id = str(uuid4())

    rt.supabase.verify_jwt = AsyncMock(
        return_value=AuthUser(user_id=uid, access_token="fake-jwt", email="u@test.com")
    )
    rt.supabase.rpc_as_user = AsyncMock(
        return_value={"claimed": True, "mode": "buffered", "token": str(uuid4())}
    )

    async def fake_rpc_admin(fn: str, params: dict):
        if fn == "chat_request_context":
            return {"history": [], "confirmed_memories": [{"id": "m1", "content": "私密偏好"}]}
        if fn == "finish_chat_request":
            raise SupabaseRpcError("STALE_CONTEXT", "Consent revoked mid-flight", 409)
        return {}

    rt.supabase.rpc_as_admin = AsyncMock(side_effect=fake_rpc_admin)

    async def fake_stream_turn(**_kwargs):
        yield {"type": "status", "text": "正在思考…"}
        yield {"type": "delta", "text": "绝不能提前泄露的私密正文"}
        yield {
            "type": "result",
            "result": SimpleNamespace(
                answer="绝不能提前泄露的私密正文",
                recalled_memories=[{"id": "m1", "content": "私密偏好"}],
                tool_calls=[],
                draft_actions=[],
                privacy_audit={},
                context_stats={},
            ),
        }

    rt.personal_engine.stream_turn = fake_stream_turn  # type: ignore[method-assign]

    with TestClient(create_app(runtime_override=rt)) as client:
        resp = client.post(
            "/v1/personal-agent",
            headers={"Authorization": "Bearer fake-jwt"},
            json={
                "requestId": req_id,
                "relationshipId": rid,
                "message": "帮我分析一下",
                "consent": True,
            },
        )
        assert resp.status_code == 200
        frames = _parse_sse(resp.text)
        types = [f["type"] for f in frames]
        assert "mode" in types and frames[0]["mode"] == "buffered"
        assert "delta" not in types
        assert "insight" not in types
        assert "绝不能提前泄露的私密正文" not in resp.text
        assert any(f["type"] == "error" and f["code"] == "STALE_CONTEXT" for f in frames)


@pytest.mark.asyncio
async def test_dry_run_is_strictly_read_only_across_all_workers():
    """P0-03: dry_run=True must never mutate DB, claim jobs, sync vectors, or invoke LLMs."""
    settings = Settings(
        _env_file=None,
        llm_api_key="test-key",
        enable_background_workers=False,
        memory_vector_backend="memory",
    )
    rt = AppRuntime(settings)
    rt.supabase.select_as_admin = AsyncMock(return_value=[])
    rt.supabase.rpc_as_admin = AsyncMock(return_value=[])
    rt.memory.sync_ledger_vectors = AsyncMock()  # type: ignore[method-assign]
    rt.consolidation_service.consolidate = AsyncMock()  # type: ignore[method-assign]
    rt.recap_engine.generate_recap = AsyncMock()  # type: ignore[method-assign]
    rt.advice_engine.generate_advice = AsyncMock()  # type: ignore[method-assign]
    rt.mango_care_engine.evaluate = AsyncMock()  # type: ignore[method-assign]

    res = await rt.worker_orchestrator.run_tasks(
        ["memory", "recap", "advice", "mango_care"],
        dry_run=True,
        force=True,
    )
    assert res["memory"]["dry_run"] is True
    assert res["recap"]["dry_run"] is True
    assert res["advice"]["dry_run"] is True
    assert res["mango_care"]["dry_run"] is True

    called_rpcs = [c.args[0] for c in rt.supabase.rpc_as_admin.call_args_list]
    forbidden = {
        "maintain_memory_batch",
        "purge_memory_batch",
        "claim_extraction_job",
        "claim_review_job",
        "claim_advice_job",
        "execute_account_deletion",
        "send_mango_care_card",
        "upsert_cross_source_memory_candidates",
    }
    assert forbidden.isdisjoint(set(called_rpcs))
    rt.memory.sync_ledger_vectors.assert_not_awaited()
    rt.consolidation_service.consolidate.assert_not_awaited()
    rt.recap_engine.generate_recap.assert_not_awaited()
    rt.advice_engine.generate_advice.assert_not_awaited()
    rt.mango_care_engine.evaluate.assert_not_awaited()


def test_advice_and_recall_enforce_relationship_membership_and_scoped_sync():
    """P1-05, P1-06, P1-07: Non-members get 403; /v1/memory/sync scopes to calling user."""
    settings = Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
    )
    rt = AppRuntime(settings)
    uid = str(uuid4())
    rid = str(uuid4())
    rt.supabase.verify_jwt = AsyncMock(
        return_value=AuthUser(user_id=uid, access_token="fake-jwt", email="u@test.com")
    )
    rt.supabase.rpc_as_user = AsyncMock(return_value=False)
    rt.supabase.rpc_as_admin = AsyncMock(return_value=[])
    rt.memory.sync_ledger_vectors = AsyncMock(return_value={"synced": 0, "unchanged": 0, "pruned": 0})  # type: ignore[method-assign]

    with TestClient(create_app(runtime_override=rt)) as client:
        for ep, body in [
            ("/v1/advice/generate", {"relationshipId": rid}),
            ("/v1/advice/feedback", {"relationshipId": rid, "vote": "helpful"}),
            ("/v1/memory/recall", {"relationshipId": rid, "query": "测试检索"}),
        ]:
            resp = client.post(ep, headers={"Authorization": "Bearer jwt"}, json=body)
            assert resp.status_code == 403, f"{ep} should reject non-member"

        sync_resp = client.post("/v1/memory/sync", headers={"Authorization": "Bearer jwt"})
        assert sync_resp.status_code == 200
        # Verify foreground sync scoped strictly to calling user and never pruned other users
        rpc_call = rt.supabase.rpc_as_admin.call_args
        assert rpc_call.args[0] == "list_confirmed_memories_for_vectors"
        assert rpc_call.args[1]["p_user"] == uid
        assert rt.memory.sync_ledger_vectors.call_args.kwargs["prune_missing"] is False


def test_admin_secret_is_decoupled_from_worker_secret_and_preview_gated():
    """P1-11: ADMIN_DASHBOARD_SECRET never falls back to WORKER_ADMIN_SECRET; preview off by default."""
    s = Settings(
        _env_file=None,
        worker_admin_secret="worker-only-secret",
        admin_dashboard_secret="",
    )
    assert s.effective_admin_secret == ""
    assert s.admin_allow_content_preview is False
