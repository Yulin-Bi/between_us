from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.advice_engine import AdviceGenerationResult
from app.agents.mango_care import MangoCareEngine
from app.agents.recap_engine import RecapResult
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.consolidation import ConsolidationResult
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import InMemoryBaseVectorStore
from app.workers import background
from app.workers.background import (
    BEIJING_TZ,
    BackgroundWorkerOrchestrator,
    is_beijing_mango_window,
    is_beijing_offpeak,
)


class FakeEmbedder:
    def __init__(self) -> None:
        self.doc_calls: list[list[str]] = []
        self.query_calls: list[str] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.doc_calls.append(list(texts))
        return [[float((len(t) % 7) + 1), 1.0, 0.5, 0.25] for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.query_calls.append(text)
        return [float((len(text) % 7) + 1), 1.0, 0.5, 0.25]


class FakeCareLLM:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    async def invoke(self, messages, **kwargs):
        return SimpleNamespace(
            content=json.dumps(self._payload, ensure_ascii=False),
            parser_content=self._payload,
        )


class FakeWorkerSupabase:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._review_claimed = False
        self._advice_claimed = False

    async def rpc_as_admin(self, fn_name: str, params: dict[str, Any]):
        self.calls.append((fn_name, params))
        if fn_name == "maintain_memory_batch":
            return None
        if fn_name == "purge_memory_batch":
            return 2
        if fn_name in ("prune_retention_backlog", "prune_chat_backlog"):
            return 0
        if fn_name == "process_shared_extraction":
            return None
        if fn_name == "vector_ledger_page":
            return [
                {
                    "id": "m-1",
                    "version": 1,
                    "scope_type": "personal",
                    "owner_id": "u-1",
                    "relationship_id": None,
                    "memory_type": "goal",
                    "content": "每晚十点半前结束工作并散步十五分钟",
                    "updated_at": "2026-12-07T00:00:00Z",
                },
                {
                    "id": "m-2",
                    "version": 1,
                    "scope_type": "shared",
                    "owner_id": "u-1",
                    "relationship_id": "r-1",
                    "memory_type": "shared_fact",
                    "content": "周末喜欢一起去公园散步喝热茶",
                    "updated_at": "2026-12-07T00:00:00Z",
                },
            ]
        if fn_name == "verify_confirmed_memory_versions":
            return [item["id"] for item in params["p_items"]]
        if fn_name == "list_cross_source_candidates":
            return [
                {
                    "user_id": "u-1",
                    "checkpoint": {"has_more": False},
                    "source_refs": [{"id": "p-1", "table": "personal_items", "revision": 1}],
                    "existing_memory_refs": [],
                    "memos": [{"id": "p-1", "kind": "todo", "content": "优化 APP 细节"}],
                    "emotions": [{"id": "n-1", "mood": "tired", "content": "这周一直很忙"}],
                    "chat_messages": [{"role": "user", "content": "最近晚上老想早点休息"}],
                    "existing_memories": [],
                }
            ]
        if fn_name == "check_consolidation_batch":
            return True
        if fn_name == "finish_cross_source_memory_batch":
            return len(params.get("p_candidates") or [])
        if fn_name == "claim_review_job":
            if self._review_claimed:
                return None
            self._review_claimed = True
            return {"id": "rev-1", "token": "tok-rev-1"}
        if fn_name == "review_job_context":
            return {
                "scope": "memo",
                "period_start": "2026-12-01T00:00:00Z",
                "period_end": "2026-12-15T00:00:00Z",
                "records": [
                    {"content": "这几天坚持十点半前合上电脑，睡前看半小时纸质书"},
                    {"content": "周三下班顺路去公园快走了三公里，吹晚风舒服很多"},
                    {"content": "把积压的两件小事终于都清完了，桌面也顺手整理干净"},
                    {"content": "周末早上自己做了溏心蛋和热美式，慢慢吃完再出门"},
                ],
                "gate": {
                    "min_records": 4,
                    "min_chars": 60,
                    "valid_records": 4,
                    "valid_chars": 95,
                    "eligible": True,
                },
                "previous_review": None,
                "relationship_ids": [],
                "confirmed_memories": [],
            }
        if fn_name == "review_job_cross_domain_enrichment":
            return {
                "companion_scope": "emotion",
                "companion_allowed": True,
                "companion_records": [{"mood": "平静", "content": "晚上看书后放松很多"}],
                "previous_reviews": [
                    {"title": "第 47 周", "summary": "刚开始调整作息"},
                    {"title": "第 48 周", "summary": "尝试早睡半小时"},
                ],
            }
        if fn_name == "finish_review_job":
            return None
        if fn_name == "claim_advice_job":
            assert params["p_limit"] == 10
            if self._advice_claimed:
                return None
            self._advice_claimed = True
            return {"id": "adv-1", "token": "tok-adv-1", "relationship_id": "r-1"}
        if fn_name == "advice_job_context":
            return {
                "emotions": [{"mood": "tired", "content": "加班有点累"}],
                "confirmed_preferences": [{"field": "care", "content": "简短温暖"}],
                "recipient_tone": "gentle",
                "allowed_actions": ["offer_company"],
            }
        if fn_name == "advice_job_enrichment":
            return {
                "recipient_id": "12345678-0000-4000-8000-000000000001",
                "ace_playbook": [{"id": "target_rule"}],
                "shared_memories": ["晚饭后喜欢散步二十分钟"],
                "sender_preferences": [{"field": "care", "value": "累的时候安静递一杯热乌龙茶"}],
                "sender_memories": ["平时喜欢喝无糖热纯茶"],
                "recent_titles": ["顺手递一杯温水"],
                "recent_feedback": [{"feedback": "not_now", "reason": "too_generic"}],
            }
        if fn_name == "check_advice_dispatch":
            return params == {"p_job": "adv-1", "p_token": "tok-adv-1"}
        if fn_name == "publish_evolved_relationship_advice":
            return True
        if fn_name == "list_mango_care_candidates":
            return [
                {
                    "user_id": "u-1",
                    "relationship_id": "r-mango",
                    "source_watermark": "2026-12-09T09:00:00Z",
                    "source_refs": [{"id": "note-1", "revision": 1}],
                }
            ]
        if fn_name == "read_mango_care_candidate":
            return {
                "relationship_id": "r-mango",
                "source_watermark": "2026-12-09T09:00:00Z",
                "source_refs": [{"id": "note-1", "revision": 1}],
                "recent_emotions": [{"mood": "有点累", "content": "连续加班有点累"}],
                "open_todos": [{"content": "赶项目交付"}],
                "recent_chat": [],
            }
        if fn_name == "send_mango_care_card":
            return "card-uuid-1"
        if fn_name == "mark_mango_care_evaluated":
            return None
        return None

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_sync_ledger_vectors_is_strictly_incremental_and_prunes_revoked() -> None:
    settings = Settings(
        embedding_api_key="fake-key",
        embedding_api_base="https://example.com/v1",
        embedding_model="test-embed",
    )
    mem = DualDomainMemoryService(settings)
    embedder = FakeEmbedder()
    mem._vector_store = InMemoryBaseVectorStore()
    mem._embedder = embedder
    mem._vector_backend = "in_memory_vector"

    first = await mem.sync_ledger_vectors(
        [
            {"id": "a", "scope_type": "personal", "owner_id": "u1", "content": "睡前喜欢看纸质书"},
            {"id": "b", "scope_type": "personal", "owner_id": "u1", "content": "周末想去公园散步"},
        ]
    )
    assert first == {"synced": 2, "unchanged": 0, "pruned": 0, "stale_dropped": 0, "skipped": 0}
    assert len(embedder.doc_calls) == 1

    # Re-syncing identical items must NOT call embed_documents again
    repeat = await mem.sync_ledger_vectors(
        [
            {"id": "a", "scope_type": "personal", "owner_id": "u1", "content": "睡前喜欢看纸质书"},
            {"id": "b", "scope_type": "personal", "owner_id": "u1", "content": "周末想去公园散步"},
        ]
    )
    assert repeat == {"synced": 0, "unchanged": 2, "pruned": 0, "stale_dropped": 0, "skipped": 0}
    assert len(embedder.doc_calls) == 1

    # Forget memory "b" while "a" is unchanged -> prune "ledger:b" with ZERO re-embedding
    pruned = await mem.sync_ledger_vectors(
        [{"id": "a", "scope_type": "personal", "owner_id": "u1", "content": "睡前喜欢看纸质书"}]
    )
    assert pruned == {"synced": 0, "unchanged": 1, "pruned": 1, "stale_dropped": 0, "skipped": 0}
    assert len(embedder.doc_calls) == 1
    remaining = await mem._vector_store.list_doc_ids(mem._SEMANTIC_COLLECTION, prefix="ledger:")
    assert remaining == ["ledger:a"]

    # Editing memory "a" triggers embedding ONLY for the modified row
    modified = await mem.sync_ledger_vectors(
        [{"id": "a", "scope_type": "personal", "owner_id": "u1", "content": "睡前喜欢看散文集并泡脚"}]
    )
    assert modified == {"synced": 1, "unchanged": 0, "pruned": 0, "stale_dropped": 0, "skipped": 0}
    assert len(embedder.doc_calls) == 2
    assert embedder.doc_calls[-1] == ["睡前喜欢看散文集并泡脚"]


def test_beijing_offpeak_and_mango_care_time_windows() -> None:
    # The local application schedule is independent of provider billing hours.
    assert is_beijing_offpeak(datetime(2026, 12, 9, 0, 29, tzinfo=BEIJING_TZ)) is False
    assert is_beijing_offpeak(datetime(2026, 12, 9, 0, 30, tzinfo=BEIJING_TZ)) is True
    assert is_beijing_offpeak(datetime(2026, 12, 9, 3, 15, tzinfo=BEIJING_TZ)) is True
    assert is_beijing_offpeak(datetime(2026, 12, 9, 8, 29, tzinfo=BEIJING_TZ)) is True
    assert is_beijing_offpeak(datetime(2026, 12, 9, 8, 30, tzinfo=BEIJING_TZ)) is False
    assert is_beijing_offpeak(datetime(2026, 12, 9, 14, 0, tzinfo=BEIJING_TZ)) is False

    # Mango gentle daytime windows (11:xx, 20:xx CST)
    assert is_beijing_mango_window({11, 20}, datetime(2026, 12, 9, 3, 0, tzinfo=BEIJING_TZ)) is False
    assert is_beijing_mango_window({11, 20}, datetime(2026, 12, 9, 11, 20, tzinfo=BEIJING_TZ)) is True
    assert is_beijing_mango_window({11, 20}, datetime(2026, 12, 9, 15, 0, tzinfo=BEIJING_TZ)) is False
    assert is_beijing_mango_window({11, 20}, datetime(2026, 12, 9, 20, 45, tzinfo=BEIJING_TZ)) is True


@pytest.mark.asyncio
async def test_mango_care_engine_crafts_invitation_and_blocks_uuid_leak() -> None:
    settings = Settings()
    good = MangoCareEngine(
        settings,
        llm_override=FakeCareLLM(
            {
                "should_send": True,
                "kind": "invitation",
                "content": "这几天辛苦啦，今晚十点半前合上电脑，给自己泡杯热茶发呆十分钟吧。",
                "reason": "近期疲惫且待办较多",
            }
        ),
    )
    res = await good.evaluate(recent_emotions=[{"mood": "tired", "content": "好累"}])
    assert res.should_send is True
    assert res.kind == "invitation"
    assert res.privacy_audit["passed"] is True

    leaky = MangoCareEngine(
        settings,
        llm_override=FakeCareLLM(
            {
                "should_send": True,
                "kind": "message",
                "content": "查到 12345678-1234-1234-1234-1234567890ab 记录啦",
                "reason": "leak test",
            }
        ),
    )
    blocked = await leaky.evaluate(recent_emotions=[{"mood": "tired", "content": "好累"}])
    assert blocked.should_send is False
    assert blocked.privacy_audit["passed"] is False


@pytest.mark.asyncio
async def test_background_orchestrator_and_internal_admin_endpoint() -> None:
    settings = Settings(
        llm_api_key="fake-llm",
        embedding_api_key="fake-emb",
        database_url="",
        memory_vector_backend="memory",
        worker_admin_secret="super-secret-worker-token",
    )
    fake_sb = FakeWorkerSupabase()
    mem = DualDomainMemoryService(settings)
    mem._vector_store = InMemoryBaseVectorStore()
    mem._embedder = FakeEmbedder()
    mem._vector_backend = "in_memory_vector"
    mem._initialized = True

    class FakeConsolidation:
        async def consolidate(self, **kwargs) -> ConsolidationResult:
            assert set(kwargs) == {"memos", "emotions", "existing_memories"}
            item = {
                "temp_id": "new_1",
                "memory_type": "habit_pattern",
                "content": "你在连续忙碌后更需要晚上早点关机安静恢复精力",
                "source_kind": "cross_source",
            }
            return ConsolidationResult(accepted_candidates=[item])

    recap_calls: list[dict[str, Any]] = []

    class FakeRecap:
        async def generate_recap(self, **kwargs) -> RecapResult:
            recap_calls.append(kwargs)
            return RecapResult(
                letter={
                    "title": "慢慢稳住自己的一周",
                    "summary": "这周你在忙碌里依然留出了睡前看书的安静时间。",
                    "advice": "下周继续保持十点半收尾的节奏就好。",
                }
            )

    advice_calls: list[dict[str, Any]] = []

    class FakeAdvice:
        async def generate_advice(self, **kwargs) -> AdviceGenerationResult:
            assert kwargs["recipient_id"] == "12345678-0000-4000-8000-000000000001"
            assert kwargs["ace_playbook"] == [{"id": "target_rule"}]
            assert await kwargs["before_dispatch"]() is True
            assert kwargs["private_note_texts"] == ["加班有点累"]
            advice_calls.append(kwargs)
            return AdviceGenerationResult(
                privacy_audit={"passed": True},
                advice={
                    "should_suggest": True,
                    "category": "offer_company",
                    "title": "顺手递一杯温水",
                    "suggestion": "今晚回家顺手给对方倒杯温水，安静陪着聊两句轻松的话题就好。",
                    "applied_rule_ids": ["seed_1", "ace_custom1"],
                }
            )

    care = MangoCareEngine(
        settings,
        llm_override=FakeCareLLM(
            {
                "should_send": True,
                "kind": "invitation",
                "content": "最近一直连轴转，今晚留十分钟不看手机，伸个懒腰喝杯温水吧。",
                "reason": "连续忙碌",
            }
        ),
    )
    orch = BackgroundWorkerOrchestrator(
        settings,
        fake_sb,  # type: ignore[arg-type]
        mem,
        FakeConsolidation(),  # type: ignore[arg-type]
        FakeRecap(),  # type: ignore[arg-type]
        FakeAdvice(),  # type: ignore[arg-type]
        care,
    )
    runtime = AppRuntime(
        settings,
        supabase=fake_sb,  # type: ignore[arg-type]
        memory=mem,
        mango_care_engine=care,
        worker_orchestrator=orch,
    )
    app = create_app(runtime_override=runtime)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthorized without secret
            unauth = await client.post("/v1/internal/workers/run", json={"tasks": ["memory"]})
            assert unauth.status_code == 401

            # Authorized with force=True bypasses time-of-day gates for ops/testing
            ok = await client.post(
                "/v1/internal/workers/run",
                headers={"X-Worker-Secret": "super-secret-worker-token"},
                json={"tasks": ["memory", "recap", "advice", "mango_care"], "force": True},
            )
            assert ok.status_code == 200
            data = ok.json()["results"]
            assert data["memory"]["vector_synced"] == 2
            assert data["memory"]["candidates_created"] == 1
            assert data["recap"]["done"] == 1
            assert data["advice"]["published"] == 1
            assert data["mango_care"]["sent"] == 1
            assert any(fn == "finish_cross_source_memory_batch" for fn, _ in fake_sb.calls)
            delivery = next(p for fn, p in fake_sb.calls if fn == "send_mango_care_card")
            assert delivery["p_relationship"] == "r-mango"
            assert delivery["p_cooldown_hours"] == 72
            assert not any(fn == "mark_mango_care_evaluated" for fn, _ in fake_sb.calls)
            assert any(fn == "publish_evolved_relationship_advice" for fn, _ in fake_sb.calls)

            # Verify cross-domain recap enrichment (both memos + emotions + multi-period history)
            assert len(recap_calls) == 1
            assert recap_calls[0]["scope"] == "memo"
            assert len(recap_calls[0]["memos"]) == 4
            assert len(recap_calls[0]["emotions"]) == 1
            assert len(recap_calls[0]["previous_reviews"]) == 2

            # Verify advice enrichment (shared_memories + sender context + recent_titles + applied_rule_ids)
            assert len(advice_calls) == 1
            assert advice_calls[0]["relationship_id"] == "r-1"
            assert "recipient_preferences" not in advice_calls[0]
            assert "简短温暖" not in str(advice_calls[0])
            assert advice_calls[0]["shared_memories"] == ["晚饭后喜欢散步二十分钟"]
            assert advice_calls[0]["sender_preferences"] == [{"field": "care", "value": "累的时候安静递一杯热乌龙茶"}]
            assert advice_calls[0]["sender_memories"] == ["平时喜欢喝无糖热纯茶"]
            assert advice_calls[0]["recent_titles"] == ["顺手递一杯温水"]
            assert advice_calls[0]["prefer_brief"] is False
            assert advice_calls[0]["allowed_actions"] == ["offer_company"]
            pub_call = next(
                p for fn, p in fake_sb.calls if fn == "publish_evolved_relationship_advice"
            )
            assert pub_call["p_applied_rule_ids"] == ["seed_1", "ace_custom1"]

    # Verify daytime off-peak gate & off-window Mango gate block LLM runs when force=False
    daytime_cst = datetime(2026, 12, 9, 14, 0, tzinfo=BEIJING_TZ)
    mem_day = await orch.run_memory_cycle(force_consolidate=False, now=daytime_cst)
    assert mem_day["consolidation_skipped_reason"] == "outside_beijing_offpeak_window"
    assert mem_day["vector_synced"] == 0
    assert mem_day["vector_unchanged"] == 2

    mango_off = await orch.run_mango_care_cycle(force=False, now=daytime_cst)
    assert mango_off["skipped_reason"] == "outside_care_window"
    assert mango_off["evaluated"] == 0


@pytest.mark.asyncio
async def test_mango_queued_user_revokes_before_inference() -> None:
    tickets = [{"user_id": uid, "relationship_id": "space-" + uid, "source_watermark": "watermark",
                "source_refs": [{"id": uid, "revision": 1}]} for uid in ("A", "B")]
    evaluated, marked = [], []

    async def rpc(name, payload):
        if name == "list_mango_care_candidates":
            return tickets
        uid = payload["p_owner"]
        if name == "read_mango_care_candidate":
            # During A's model call, B revoked consent.
            if uid == "B" and evaluated:
                return None
            return {"recent_emotions": [{"content": uid}]}
        if name == "mark_mango_care_evaluated":
            marked.append((uid, payload["p_source_refs"]))
            return True
        raise AssertionError(name)

    async def evaluate(**kw):
        evaluated.append(kw["recent_emotions"][0]["content"])
        return SimpleNamespace(should_send=False)

    worker = SimpleNamespace(
        _settings=SimpleNamespace(llm_configured=True, mango_care_cooldown_hours=72,
                                  mango_care_eval_cooldown_hours=24),
        _supabase=SimpleNamespace(rpc_as_admin=rpc),
        _mango_care=SimpleNamespace(evaluate=evaluate),
    )
    result = await BackgroundWorkerOrchestrator.run_mango_care_cycle(worker, force=True)
    assert evaluated == ["A"] and result["evaluated"] == 1
    assert marked == [("A", tickets[0]["source_refs"])]


@pytest.mark.asyncio
async def test_account_deletion_cycle_executes_idempotently() -> None:
    class DeletionSupabase(FakeWorkerSupabase):
        def __init__(self) -> None:
            super().__init__()
            self.anonymized: list[str] = []

        async def select_as_admin(self, table: str, params: dict[str, str]):
            assert table == "deletion_requests"
            return [{"user_id": "99999999-0000-0000-0000-000000000001"}]

        async def anonymize_auth_user(self, user_id: str) -> None:
            self.anonymized.append(user_id)

    settings = Settings()
    sb = DeletionSupabase()
    orch = BackgroundWorkerOrchestrator(
        settings,
        sb,  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    dry = await orch.run_account_deletion_cycle(dry_run=True)
    assert dry == {"due": 1, "deleted": 0, "failed": 0}
    assert sb.anonymized == []

    real = await orch.run_account_deletion_cycle(dry_run=False)
    assert real == {"due": 1, "deleted": 1, "failed": 0}
    assert sb.anonymized == ["99999999-0000-0000-0000-000000000001"]
    rpc_names = [fn for fn, _ in sb.calls]
    assert rpc_names == ["execute_account_deletion", "complete_account_deletion"]


@pytest.mark.asyncio
async def test_failing_deletions_do_not_starve_later_accounts() -> None:
    ids = [f"99999999-0000-0000-0000-{i:012d}" for i in range(13)]
    remaining = set(ids)
    blocked = set(ids[:6])
    anonymized = []

    class Queue:
        async def select_as_admin(self, table, params):
            assert table == "deletion_requests" and params["order"] == "user_id.asc"
            assert params["scheduled_at"].startswith("lte.")
            after = params.get("user_id", "").removeprefix("gt.")
            return [{"user_id": u} for u in sorted(remaining) if u > after][:int(params["limit"])]

        async def rpc_as_admin(self, fn, params):
            uid = params["p_user"]
            if fn == "execute_account_deletion":
                if uid in blocked:
                    raise RuntimeError("fixture")
            else:
                assert fn == "complete_account_deletion" and uid in anonymized
                remaining.remove(uid)

        async def anonymize_auth_user(self, uid):
            assert uid not in blocked and uid not in anonymized
            anonymized.append(uid)

    worker = BackgroundWorkerOrchestrator(Settings(), Queue(), None, None, None, None, None)
    assert (await worker.run_account_deletion_cycle())["failed"] == 5
    assert (await worker.run_account_deletion_cycle(dry_run=True))["due"] == 5
    assert not anonymized
    assert await worker.run_account_deletion_cycle() == {"failed": 1, "deleted": 4, "due": 5}
    assert (await worker.run_account_deletion_cycle())["deleted"] == 3
    assert remaining == blocked
    blocked.clear()
    assert (await worker.run_account_deletion_cycle())["deleted"] == 5
    assert (await worker.run_account_deletion_cycle())["deleted"] == 1
    assert not remaining


@pytest.mark.asyncio
async def test_chat_maintenance_continues_short_pages_and_bounds_backlog(monkeypatch) -> None:
    replies = iter([100, 92, 2, 0])

    class Maintenance(FakeWorkerSupabase):
        async def rpc_as_admin(self, fn_name, params):
            if fn_name == "prune_chat_backlog":
                return next(replies, 100)
            return await super().rpc_as_admin(fn_name, params)

    async def pause(delay):
        assert delay == 0.15

    monkeypatch.setattr(background.asyncio, "sleep", pause)
    worker = BackgroundWorkerOrchestrator(Settings(), Maintenance(), None, None, None, None, None)
    for expected in (194, 3000):
        result = await worker.run_memory_cycle(part="maintenance")
        assert result["extra_chat_nodes_pruned"] == expected
        assert not result["errors"]


@pytest.mark.asyncio
@pytest.mark.parametrize("part", ["maintenance", "extract", "vectors", "cross_source"])
async def test_dry_run_respects_selected_lane_during_beijing_night(part):
    calls = []

    class Probe(FakeWorkerSupabase):
        async def rpc_as_admin(self, name, params):
            calls.append(name)
            return []

    cfg = Settings(_env_file=None, llm_api_key="fixture", llm_model="fixture",
                   llm_api_base="https://fixture.invalid/v1")
    worker = BackgroundWorkerOrchestrator(cfg, Probe(), None, None, None, None, None)
    await worker.run_memory_cycle(part=part, dry_run=True, now=datetime(2026, 12, 19, 18, tzinfo=timezone.utc))
    assert calls == (["list_cross_source_candidates"] if part == "cross_source" else [])


@pytest.mark.asyncio
async def test_retention_budget_and_recovery_are_independent_of_chat(monkeypatch) -> None:
    calls = []
    responses = iter([500, 3, TimeoutError(), 1, 0])

    class Retention(FakeWorkerSupabase):
        async def rpc_as_admin(self, name, params):
            calls.append(name)
            if name == "prune_chat_backlog":
                raise RuntimeError("synthetic chat failure")
            if name == "prune_retention_backlog":
                answer = next(responses, 500)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return await super().rpc_as_admin(name, params)

    async def pause(delay):
        assert delay == 0.15

    monkeypatch.setattr(background.asyncio, "sleep", pause)
    worker = BackgroundWorkerOrchestrator(Settings(), Retention(), None, None, None, None, None)
    await worker.run_memory_cycle(part="maintenance", dry_run=True)
    assert not calls
    result = await worker.run_memory_cycle(part="maintenance")
    assert result["extra_retention_changes"] == 503
    assert result["errors"] == ["prune_chat_backlog:RuntimeError", "prune_retention_backlog:TimeoutError"]
    result = await worker.run_memory_cycle(part="maintenance")
    assert result["purged"] == 2 and result["extra_retention_changes"] == 1
    result = await worker.run_memory_cycle(part="maintenance")
    assert result["extra_retention_changes"] == 30 * 500
    assert calls.count("prune_retention_backlog") == 35
    assert calls.count("maintain_memory_batch") == calls.count("purge_memory_batch") == 3


@pytest.mark.asyncio
async def test_retention_stops_launching_pages_at_deadline(monkeypatch) -> None:
    now = 0.0

    class Retention(FakeWorkerSupabase):
        async def rpc_as_admin(self, name, params):
            nonlocal now
            if name == "prune_retention_backlog":
                now += 3.9
                return 12
            return await super().rpc_as_admin(name, params)

    async def pause(delay):
        nonlocal now
        now += delay

    fake = SimpleNamespace(sleep=pause, get_running_loop=lambda: SimpleNamespace(time=lambda: now))
    worker = BackgroundWorkerOrchestrator(Settings(), Retention(), None, None, None, None, None)
    monkeypatch.setattr(background, "asyncio", fake)
    result = await worker.run_memory_cycle(part="maintenance")
    assert result["extra_retention_changes"] == 24
    assert not result["errors"]


@pytest.mark.asyncio
async def test_recap_cycle_skips_when_below_biweekly_record_gate() -> None:
    class SparseRecapSupabase(FakeWorkerSupabase):
        async def rpc_as_admin(self, fn_name: str, params: dict[str, Any]):
            if fn_name == "review_job_context":
                self.calls.append((fn_name, params))
                return {
                    "scope": "memo",
                    "period_start": "2026-12-01T00:00:00Z",
                    "period_end": "2026-12-15T00:00:00Z",
                    "records": [{"content": "买牛奶"}, {"content": "去散步"}],
                    "gate": {
                        "min_records": 4,
                        "min_chars": 60,
                        "valid_records": 2,
                        "valid_chars": 6,
                        "eligible": False,
                    },
                    "previous_review": None,
                    "relationship_ids": [],
                    "confirmed_memories": [],
                }
            return await super().rpc_as_admin(fn_name, params)

    called = False

    class GuardRecap:
        async def generate_recap(self, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("Should not invoke LLM below record gate")

    settings = Settings(llm_api_key="fake-llm")
    sb = SparseRecapSupabase()
    orch = BackgroundWorkerOrchestrator(
        settings,
        sb,  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        GuardRecap(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    stats = await orch.run_recap_cycle()
    assert stats == {"done": 0, "skipped": 1, "failed": 0}
    assert called is False
    finish_call = next(p for fn, p in sb.calls if fn == "finish_review_job")
    assert finish_call["result"] is None
    assert finish_call["item_count"] == 0


@pytest.mark.asyncio
async def test_worker_does_not_dispatch_invalid_inputs() -> None:
    class Stale(FakeWorkerSupabase):
        async def rpc_as_admin(self, fn_name, params):
            if fn_name == "check_consolidation_batch":
                return False
            if fn_name == "review_job_cross_domain_enrichment":
                raise ValueError("STALE_CONTEXT")
            data = await super().rpc_as_admin(fn_name, params)
            if fn_name == "claim_advice_job" and data:
                data.pop("relationship_id")
            return data

    class NoDispatch:
        called = 0

        async def reject(self, **kwargs):
            self.called += 1
            raise AssertionError("A stale snapshot cannot reach the model")

        consolidate = generate_advice = generate_recap = reject

    settings = Settings(_env_file=None, llm_api_key="fake", memory_consolidation_offpeak_only=False)
    sb = Stale()
    guard = NoDispatch()
    orch = BackgroundWorkerOrchestrator(
        settings, sb, DualDomainMemoryService(settings), guard, guard, guard, None
    )
    assert (await orch.run_memory_cycle(part="cross_source"))["consolidation_stale"] == 1
    assert (await orch.run_recap_cycle())["failed"] == 1
    advice = await orch.run_advice_cycle()
    assert advice["failed"] == 1
    assert (advice["claim_attempts"], advice["empty_claims"]) == (2, 1)
    assert (await orch.sync_changes())["claimed"] == 0
    assert guard.called == 0
    assert not any(name in {"finish_review_job", "publish_evolved_relationship_advice",
                            "finish_cross_source_memory_batch", "vector_ledger_page"}
                   for name, _ in sb.calls)


class _SchedulerClock:
    """Only the worker sees this clock. The event loop still runs real tasks."""

    def __init__(self, stop: int) -> None:
        self.now = 0
        self.stop = stop

    def get_running_loop(self):
        return SimpleNamespace(time=lambda: self.now)

    def timeout_at(self, deadline):
        return asyncio.timeout(deadline - self.now)

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, seconds):
        await asyncio.sleep(0)
        if self.now >= self.stop:
            raise asyncio.CancelledError
        self.now += seconds


@pytest.mark.asyncio
async def test_scheduler_follows_queue_work_without_accelerating_other_lanes(monkeypatch) -> None:
    clock = _SchedulerClock(65)
    monkeypatch.setattr(background, "asyncio", clock)
    polls = []
    calls = []
    stopped = asyncio.Event()

    class Due:
        async def rpc_as_admin(self, name, params):
            if name == "set_review_runtime_ready":
                return True
            polls.append((name, clock.now))
            due = {"extract": clock.now < 55, "vectors": 17 <= clock.now < 55}
            if name == "worker_due":
                due.update(advice=True, deletion=True, recap=True)
            return due

    async def drain(name):
        calls.append((name, clock.now))
        if name == "extract":
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    worker = BackgroundWorkerOrchestrator(
        Settings(_env_file=None), Due(),
        SimpleNamespace(vector_backend="pgvector"), None, None, None, None,
    )
    monkeypatch.setattr(worker, "_drain", drain)
    with pytest.raises(asyncio.CancelledError):
        await worker._schedule()
    assert polls == [
        ("worker_due" if when in (15, 55) else "memory_worker_due", when)
        for when in [*range(15, 56, 2), 65]
    ]
    assert [when for name, when in calls if name == "extract"] == [15]
    assert stopped.is_set()
    assert [when for name, when in calls if name == "vectors"] == list(range(17, 55, 2))
    for lane in ("advice", "deletion", "recap"):
        assert [when for name, when in calls if name == lane] == [15, 55]
    for lane in ("maintenance", "cross_source"):
        assert [when for name, when in calls if name == lane] == [15]


@pytest.mark.asyncio
async def test_scheduler_backs_off_probe_and_failed_claim_independently(monkeypatch) -> None:
    clock = _SchedulerClock(95)
    monkeypatch.setattr(background, "asyncio", clock)
    polls, claims, vectors = [], [], []

    class Failing:
        async def rpc_as_admin(self, name, params):
            if name == "set_review_runtime_ready":
                return True
            if name == "process_shared_extraction":
                claims.append(clock.now)
                raise TimeoutError
            if name == "claim_vector_changes":
                vectors.append(clock.now)
                return []
            if name == "worker_lease":
                return False
            assert name == ("worker_due" if clock.now in (15, 55, 95) else "memory_worker_due")
            polls.append(clock.now)
            if len(polls) == 1:
                raise TimeoutError
            return {"extract": True, "vectors": True}

    worker = BackgroundWorkerOrchestrator(
        Settings(_env_file=None), Failing(), SimpleNamespace(vector_backend="pgvector"),
        None, None, None, None,
    )
    with pytest.raises(asyncio.CancelledError):
        await worker._schedule()
    assert polls == [15, *range(55, 96, 2)]
    assert claims == [55, 95]
    assert vectors == list(range(55, 96, 2))


@pytest.mark.asyncio
@pytest.mark.parametrize("model,limit", [("text-embedding-v3", 30), ("unknown", 32)])
async def test_background_vector_pages_follow_provider_limit_without_changing_user_sync(model, limit) -> None:
    settings = Settings(_env_file=None, embedding_model=model, embedding_api_base="https://dashscope.aliyuncs.com/v1")
    claims = []
    acknowledgements = []

    class Queue:
        async def rpc_as_admin(self, name, params):
            if name == "ack_vector_changes":
                acknowledgements.append(params["p_tickets"])
                return len(params["p_tickets"])
            assert name == "claim_vector_changes"
            claims.append((params["p_user"], params["p_limit"]))
            n = limit if len(claims) == 1 else 1
            return [
                {"id": str(i), "version": 1, "ticket": f"{len(claims)}-{i}"}
                for i in range(n)
            ]

    class Memory:
        vector_backend = "pgvector"

        async def sync_ledger_vectors(self, valid, *, prune_missing, invalid_ids):
            assert not prune_missing and not invalid_ids
            return dict(synced=len(valid), unchanged=0, stale_dropped=0)

    worker = BackgroundWorkerOrchestrator(settings, Queue(), Memory(), None, None, None, None)
    await worker._drain("vectors")
    await worker.sync_changes("user-id")
    assert claims == [(None, limit), (None, limit), ("user-id", 32)]
    assert acknowledgements == [[f"1-{i}" for i in range(limit)], ["2-0"], ["3-0"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", [False, True])
async def test_vector_worker_waits_once_before_claim_and_leaves_extraction_running(monkeypatch, hold) -> None:
    events = []
    synced = asyncio.Event()

    class Tick(_SchedulerClock):
        async def sleep(self, seconds):
            if seconds == 15:
                return
            await asyncio.wait_for(synced.wait(), 2)
            raise asyncio.CancelledError

        async def wait(self, tasks, *, timeout):
            assert timeout == 0.25
            events.append("wait")
            return await asyncio.wait(tasks, timeout=timeout)

    class Queue:
        async def rpc_as_admin(self, name, params):
            if name == "worker_due":
                return {"extract": True, "vectors": True}
            if name == "set_review_runtime_ready":
                return True
            assert name == "claim_vector_changes"
            events.append("claim")
            synced.set()
            return []

    monkeypatch.setattr(background, "asyncio", Tick(0))
    settings = Settings(_env_file=None, embedding_model="text-embedding-v3",
                        embedding_api_base="https://dashscope.aliyuncs.com/compatible-mode/v1")
    worker = BackgroundWorkerOrchestrator(
        settings, Queue(), SimpleNamespace(vector_backend="pgvector"), None, None, None, None,
    )
    original = worker._drain

    async def drain(name):
        if name == "vectors":
            await original(name)
        elif name == "extract":
            try:
                await asyncio.sleep(0)
                if hold:
                    await asyncio.Event().wait()
            finally:
                events.append("stop")

    monkeypatch.setattr(worker, "_drain", drain)
    with pytest.raises(asyncio.CancelledError):
        await worker._schedule()
    assert events == (["wait", "claim", "stop"] if hold else ["wait", "stop", "claim"])


@pytest.mark.asyncio
async def test_extraction_continues_past_obsolete_pages_before_the_next_scheduler_tick() -> None:
    claims = [{"skipped": 32}] * 4 + [{"done": True}, None]
    calls = []

    class Backlog:
        async def rpc_as_admin(self, name, params):
            calls.append(name)
            assert name == "process_shared_extraction" and params == {}
            return claims.pop(0)

    settings = Settings(_env_file=None)
    worker = BackgroundWorkerOrchestrator(
        settings, Backlog(), DualDomainMemoryService(settings), None, None, None, None
    )
    await worker._drain("extract")
    assert not claims
    assert calls == ["process_shared_extraction"] * 6


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", [
    None, {}, [], False, {"done": False}, {"done": 1}, {"failed": 1}, {"failed": False},
    {"skipped": 0}, {"skipped": -1}, {"skipped": False}, {"skipped": "1"},
    {"done": True, "extra": "bad"}, {"done": True, "failed": True},
])
async def test_extraction_tail_yields_without_reporting_a_completed_job(tail) -> None:
    claims = [{"skipped": 32}, tail]

    class Tail:
        async def rpc_as_admin(self, name, params):
            assert name == "process_shared_extraction"
            return claims.pop(0)

    settings = Settings(_env_file=None)
    worker = BackgroundWorkerOrchestrator(
        settings, Tail(), DualDomainMemoryService(settings), None, None, None, None
    )
    result = await worker.run_memory_cycle(part="extract")
    assert not claims and result["shared_jobs_done"] == result["shared_jobs_failed"] == 0
    assert result["shared_batches_skipped"] == 1


@pytest.mark.asyncio
async def test_shared_extract_failure_is_counted_once_without_claiming_a_fourth_job() -> None:
    replies = [{"failed": True}, {"done": True}, {"skipped": 32}, {"done": True}, None]

    class Queue:
        async def rpc_as_admin(self, name, params):
            assert name == "process_shared_extraction" and params == {}
            return replies.pop(0)

    settings = Settings(_env_file=None)
    worker = BackgroundWorkerOrchestrator(
        settings, Queue(), DualDomainMemoryService(settings), None, None, None, None
    )
    result = await worker.run_memory_cycle(part="extract")
    assert result["shared_jobs_done"] == result["shared_jobs_failed"] == 1
    assert result["shared_batches_skipped"] == 1
    assert len(replies) == 2
    replies[:0] = [{"failed": True}] * 3
    await worker._drain("extract")
    assert not replies


@pytest.mark.asyncio
async def test_manual_extraction_error_does_not_disclose_contents_or_stop_vector_sync(caplog) -> None:
    calls = []

    class Queue:
        async def rpc_as_admin(self, name, params):
            calls.append(name)
            if name == "process_shared_extraction":
                raise TimeoutError("synthetic-private-content")
            if name == "claim_vector_changes":
                return []
            return None

    settings = Settings(_env_file=None, llm_api_key="")
    worker = BackgroundWorkerOrchestrator(
        settings, Queue(), SimpleNamespace(vector_backend="pgvector"), None, None, None, None
    )
    result = await worker.run_memory_cycle()
    assert calls.count("process_shared_extraction") == 1
    assert "claim_vector_changes" in calls
    assert result["shared_jobs_done"] == result["shared_jobs_failed"] == 0
    assert "extract:TimeoutError" in result["errors"]
    assert "synthetic-private-content" not in caplog.text + str(result)


@pytest.mark.asyncio
async def test_cross_source_budget_continues_past_failed_page_and_short_tail() -> None:
    pages = [list(range(15)), [15], [16]]
    committed = []
    deferred = []

    class Backlog:
        async def rpc_as_admin(self, fn_name, params):
            if fn_name == "worker_lease":
                return True
            if fn_name == "list_cross_source_candidates":
                return [
                    {"user_id": str(i), "source_refs": [], "existing_memory_refs": [],
                     "checkpoint": {"has_more": i == 15}, "memos": [{"id": i}]}
                    for i in pages.pop(0)
                ]
            if fn_name == "check_consolidation_batch":
                if params["p_defer"]:
                    deferred.append(params["p_owner"])
                return True
            if fn_name == "finish_cross_source_memory_batch":
                committed.append(params["p_owner"])
                return 0
            raise AssertionError(fn_name)

    class Model:
        async def consolidate(self, *, memos, **kwargs):
            if memos[0]["id"] < 15:
                raise TimeoutError()
            return ConsolidationResult()

    settings = Settings(_env_file=None, llm_api_key="fake", memory_consolidation_offpeak_only=False)
    orch = BackgroundWorkerOrchestrator(
        settings, Backlog(), DualDomainMemoryService(settings), Model(), None, None, None
    )
    await orch._drain("cross_source")
    assert not pages
    assert deferred == [str(i) for i in range(15)]
    assert committed == ["15", "16"]
