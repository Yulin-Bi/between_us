"""Regression tests for Batch-1 security, privacy, dry-run, and buffered SSE fixes."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import AuthUser, SupabaseBridge, SupabaseRpcError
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
        "prune_chat_backlog",
        "prune_retention_backlog",
        "claim_extraction_job",
        "process_shared_extraction",
        "claim_review_job",
        "claim_advice_job",
        "execute_account_deletion",
        "send_mango_care_card",
        "finish_cross_source_memory_batch",
    }
    assert forbidden.isdisjoint(set(called_rpcs))
    rt.memory.sync_ledger_vectors.assert_not_awaited()
    rt.consolidation_service.consolidate.assert_not_awaited()
    rt.recap_engine.generate_recap.assert_not_awaited()
    rt.advice_engine.generate_advice.assert_not_awaited()
    rt.mango_care_engine.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_uncertain_shared_extraction_is_not_replayed_as_a_read_only_probe():
    settings = Settings(
        _env_file=None, supabase_url="https://db.invalid",
        supabase_publishable_key="anon", supabase_service_role_key="svc",
    )
    calls = []

    def upstream(request):
        calls.append(request.url.path)
        assert request.method == "POST" and request.content == b"{}"
        assert request.headers["authorization"] == "Bearer svc"
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        bridge = SupabaseBridge(settings, client)
        with pytest.raises(SupabaseRpcError) as err:
            await bridge.rpc_as_admin("process_shared_extraction", {})
    assert err.value.code == "UPSTREAM_WRITE_UNCERTAIN"
    assert calls == ["/rest/v1/rpc/process_shared_extraction"]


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
        assert client.post("/v1/advice/generate", json={"relationshipId": rid}).status_code == 404
        for ep, body in [
            ("/v1/advice/feedback", {"relationshipId": rid, "vote": "helpful"}),
            ("/v1/memory/recall", {"relationshipId": rid, "query": "测试检索"}),
        ]:
            resp = client.post(ep, headers={"Authorization": "Bearer jwt"}, json=body)
            assert resp.status_code == 403, f"{ep} should reject non-member"

        # Lifespan initializes lexical-only without an embedder. Verify this
        # branch skips database reads, then simulate an active vector index.
        rt.memory._vector_backend = "lexical_only"
        assert client.post("/v1/memory/sync", headers={"Authorization": "Bearer jwt"}).status_code == 200
        rt.supabase.rpc_as_admin.assert_not_awaited()
        rt.memory.sync_ledger_vectors.assert_not_awaited()
        rt.memory._vector_backend = "in_memory_vector"
        sync_resp = client.post("/v1/memory/sync", headers={"Authorization": "Bearer jwt"})
        assert sync_resp.status_code == 200
        # Verify foreground sync scoped strictly to calling user and never pruned other users
        rpc_call = rt.supabase.rpc_as_admin.call_args
        assert rpc_call.args[0] == "vector_ledger_page"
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


@pytest.mark.asyncio
async def test_consolidation_preserves_watermark_on_stale_context_and_advances_on_valid_zero():
    """Audit P1-2: STALE_CONTEXT must keep original watermark; valid dedup (0 inserted) advances watermark."""
    settings = Settings(
        _env_file=None,
        llm_api_key="test-key",
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
    )
    rt = AppRuntime(settings)
    uid_stale = str(uuid4())
    uid_valid = str(uuid4())
    watermark_calls: list[str] = []

    async def fake_rpc_admin(fn: str, params: dict):
        if fn == "vector_ledger_page":
            return []
        if fn == "list_cross_source_candidates":
            return [
                {
                    "user_id": uid_stale,
                    "checkpoint": {"has_more": False},
                    "memos": [],
                    "emotions": [{"id": str(uuid4()), "content": "情绪A"}],
                    "chat_messages": [],
                    "source_refs": [{"table": "private_notes", "id": str(uuid4()), "revision": 1}],
                    "existing_memories": [{"id": str(uuid4()), "version": 2, "content": "旧记忆"}],
                    "existing_memory_refs": [{"id": str(uuid4()), "version": 2}],
                },
                {
                    "user_id": uid_valid,
                    "checkpoint": {"has_more": False},
                    "memos": [],
                    "emotions": [{"id": str(uuid4()), "content": "情绪B"}],
                    "chat_messages": [],
                    "source_refs": [{"table": "private_notes", "id": str(uuid4()), "revision": 1}],
                    "existing_memories": [],
                    "existing_memory_refs": [],
                },
            ]
        if fn == "check_consolidation_batch":
            return True
        if fn == "finish_cross_source_memory_batch":
            if params["p_owner"] == uid_stale:
                raise SupabaseRpcError("STALE_CONTEXT", "STALE_CONTEXT", 400)
            watermark_calls.append(params["p_owner"])
            return 0  # All candidates valid but deduplicated -> normal 0
        return []

    rt.supabase.rpc_as_admin = AsyncMock(side_effect=fake_rpc_admin)
    rt.supabase.select_as_admin = AsyncMock(return_value=[])
    rt.consolidation_service.consolidate = AsyncMock(  # type: ignore[method-assign]
        return_value=SimpleNamespace(checker_ran=True, accepted_candidates=[], candidates=[])
    )
    res = await rt.worker_orchestrator.run_memory_cycle(force_consolidate=True)
    assert res["consolidation_stale"] == 1
    assert uid_stale not in watermark_calls
    assert uid_valid in watermark_calls


@pytest.mark.asyncio
async def test_vector_sync_scopes_fingerprints_and_drops_revoked_memories_after_embedding():
    """Audit P1-5: Foreground sync scans only target doc_ids and never writes back memories revoked mid-embedding."""
    from app.memory.dual_domain import DualDomainMemoryService
    from app.memory.pgvector_adapter import InMemoryBaseVectorStore

    settings = Settings(_env_file=None, memory_vector_backend="memory")
    svc = DualDomainMemoryService(settings)
    store = InMemoryBaseVectorStore()
    await store.create_collection(svc._SEMANTIC_COLLECTION, {"dim": 3})
    # Pre-seed another user's vector to ensure foreground sync never scans or touches it
    other_uid = str(uuid4())
    await store.add_docs(
        svc._SEMANTIC_COLLECTION,
        [{"id": "ledger:other-mem", "scope_id": f"personal:{other_uid}", "user_id": other_uid, "content": "他人记忆", "embedding": [1.0, 0.0, 0.0]}],
    )

    recorded_fp_calls: list[dict] = []
    orig_fp = store.list_doc_fingerprints

    async def spy_fp(col: str, *, prefix: str = "", doc_ids=None, versions=None):
        recorded_fp_calls.append({"prefix": prefix, "doc_ids": doc_ids})
        return await orig_fp(col, prefix=prefix, doc_ids=doc_ids, versions=versions)

    store.list_doc_fingerprints = spy_fp  # type: ignore[method-assign]
    svc._vector_store = store

    uid = str(uuid4())
    mem_keep = str(uuid4())
    mem_revoked = str(uuid4())

    class FakeEmbedder:
        async def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[0.5, 0.5, 0.0] for _ in texts]

    svc._embedder = FakeEmbedder()  # type: ignore[assignment]

    async def revalidate(items: list[dict]) -> set[str]:
        # Simulate mem_revoked being archived/revoked while embed_documents was in flight
        return {mem_keep}

    stats = await svc.sync_ledger_vectors(
        [
            {"id": mem_keep, "version": 1, "scope_type": "personal", "owner_id": uid, "content": "保留的记忆"},
            {"id": mem_revoked, "version": 1, "scope_type": "personal", "owner_id": uid, "content": "中途撤权的记忆"},
        ],
        prune_missing=False,
        revalidate_fn=revalidate,
    )
    assert recorded_fp_calls == [{"prefix": "", "doc_ids": sorted([f"ledger:{mem_keep}", f"ledger:{mem_revoked}"])}]
    assert stats["synced"] == 1
    assert stats["stale_dropped"] == 1
    stored_ids = set(await store.list_doc_ids(svc._SEMANTIC_COLLECTION))
    assert f"ledger:{mem_keep}" in stored_ids
    assert f"ledger:{mem_revoked}" not in stored_ids
    assert "ledger:other-mem" in stored_ids


@pytest.mark.parametrize("failure_at", ["model", "store"])
def test_advice_feedback_retries_failed_leases_and_deduplicates_success(failure_at):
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
    adv_id = str(uuid4())

    rt.supabase.verify_jwt = AsyncMock(
        return_value=AuthUser(user_id=uid, access_token="fake-jwt", email="u@test.com")
    )
    state = "pending"
    first_failure = True
    lease = str(uuid4())

    async def fake_feedback(**kwargs):
        nonlocal first_failure
        assert kwargs["recipient_id"] == uid
        assert kwargs["ace_playbook"] == [{"id": "r1"}]
        if failure_at == "model" and first_failure:
            first_failure = False
            raise RuntimeError("temporary model failure")
        await kwargs["commit"]([])
        return {"ok": True, "vote": "helpful", "updated_rules": 1}

    rt.advice_engine.record_feedback = AsyncMock(side_effect=fake_feedback)  # type: ignore[method-assign]

    async def fake_rpc_user(_token: str, fn: str, params: dict):
        nonlocal state
        if fn == "verify_relationship_membership":
            return True
        if fn == "claim_advice_feedback_evolution":
            if state == "pending":
                state = "running"
                return {
                    "claimed": True,
                    "duplicate": False,
                    "token": lease,
                    "vote": "helpful",
                    "ace_playbook": [{"id": "r1"}],
                    "reason": "",
                    "applied_rule_ids": ["r1"],
                    "suggestion_text": "DB权威建议正文",
                }
            return {
                "claimed": False,
                "duplicate": state == "completed",
                "vote": "helpful",
                "reason": "",
                "applied_rule_ids": ["r1"],
                "suggestion_text": "DB权威建议正文",
            }
        return None

    rt.supabase.rpc_as_user = AsyncMock(side_effect=fake_rpc_user)

    async def fake_rpc_admin(fn, params):
        nonlocal state, first_failure
        assert params["p_token"] == lease
        if fn == "finish_advice_feedback_evolution":
            if failure_at == "store" and first_failure:
                first_failure = False
                raise RuntimeError("temporary database write failure")
            state = "completed"
        elif fn == "release_advice_feedback_evolution":
            state = "pending"

    rt.supabase.rpc_as_admin = AsyncMock(side_effect=fake_rpc_admin)
    with TestClient(create_app(runtime_override=rt), raise_server_exceptions=False) as client:
        # Missing adviceId rejected with 400
        bad = client.post(
            "/v1/advice/feedback",
            headers={"Authorization": "Bearer jwt"},
            json={"relationshipId": rid, "vote": "helpful"},
        )
        assert bad.status_code == 400

        payload = {"relationshipId": rid, "adviceId": adv_id, "vote": "not_helpful", "suggestionText": "本地正文"}
        headers = {"Authorization": "Bearer jwt"}
        assert client.post("/v1/advice/feedback", headers=headers, json=payload).status_code == 500
        assert state == "pending"
        assert client.post("/v1/advice/feedback", headers=headers, json=payload).status_code == 200
        assert state == "completed"
        assert rt.advice_engine.record_feedback.await_count == 2
        assert rt.advice_engine.record_feedback.call_args.kwargs["vote"] == "helpful"
        assert rt.advice_engine.record_feedback.call_args.kwargs["suggestion_text"] == "DB权威建议正文"

        # Retry deduplicated -> record_feedback NOT called again
        r2 = client.post(
            "/v1/advice/feedback",
            headers={"Authorization": "Bearer jwt"},
            json={"relationshipId": rid, "adviceId": adv_id, "vote": "helpful"},
        )
        assert r2.status_code == 200
        assert r2.json()["deduplicated"] is True
        assert rt.advice_engine.record_feedback.await_count == 2


@pytest.mark.asyncio
async def test_pgvector_reconciliation_checks_and_writes_in_one_transaction():
    from app.memory.pgvector_adapter import PGVectorBaseVectorStore

    current, outdated, unseen, revoked, unversioned = (str(uuid4()) for _ in range(5))
    events = []

    async def scalar(statement, params):
        assert "verify_confirmed_memory_versions" in str(statement)
        events.append(("verify", json.loads(params["items"])))
        return json.dumps([current, unseen])

    async def execute(statement, params):
        if str(statement).startswith("delete"):
            events.append(("delete", params["ids"]))
        else:
            events.append(("upsert", [row["doc_id"] for row in params]))
        return SimpleNamespace(rowcount=1)

    @asynccontextmanager
    async def begin():
        events.append(("begin", None))
        yield SimpleNamespace(scalar=scalar, execute=execute)
        events.append(("commit", None))

    store = PGVectorBaseVectorStore(Mock(begin=Mock(side_effect=begin)))
    docs = [
        {"id": f"ledger:{mid}", "embedding": [1.0], "content": "synthetic", "metadata": {"ledger_version": version}}
        for mid, version in [(current, 2), (outdated, 1), (unversioned, None)]
    ]
    assert await store.reconcile_ledger_docs("test", docs, [f"ledger:{unseen}", f"ledger:{revoked}"]) == (1, 1, 2)
    assert events == [
        ("begin", None),
        ("verify", [{"id": current, "version": 2}, {"id": outdated, "version": 1},
                    {"id": unseen, "version": None}, {"id": revoked, "version": None}]),
        ("delete", [f"ledger:{revoked}"]),
        ("upsert", [f"ledger:{current}"]),
        ("commit", None),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("enabled", "api_key", "ready"), [(False, "fixture", False), (True, "", False), (True, "fixture", True)])
async def test_review_runtime_ready_tracks_worker_and_llm_configuration(enabled, api_key, ready):
    settings = Settings(
        _env_file=None, llm_api_key=api_key, enable_background_workers=enabled,
        memory_vector_backend="memory", supabase_url="https://example.invalid",
        supabase_publishable_key="anon", supabase_service_role_key="svc",
    )
    rt = AppRuntime(settings)
    rt.supabase.rpc_as_admin = AsyncMock(return_value=None)
    if enabled:
        await rt.worker_orchestrator._mark_review_runtime_ready()
    else:
        await rt.worker_orchestrator.start_scheduler()
        rt.supabase.rpc_as_admin.assert_not_awaited()
        assert rt.worker_orchestrator._scheduler_task is not None
        await rt.worker_orchestrator._scheduler_task
    rt.supabase.rpc_as_admin.assert_awaited_once_with("set_review_runtime_ready", {"p_ready": ready})
