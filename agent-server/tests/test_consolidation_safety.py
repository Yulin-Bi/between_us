"""Check model error, consent revalidation and ticket consumption in the real worker."""
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService
from app.workers.background import BackgroundWorkerOrchestrator

TEXT = "每天傍晚习惯沿着公园散步"
OTHER = "听节奏舒缓的音乐会放松下来"


def verdict(kind="new", **kwargs):
    return {"memory_type": "habit_pattern", "content": TEXT, "decision": kind,
            "related": None if kind == "new" else "m1",
            "evidence": [{"source": "s1", "quote": "沿着公园散步"}], **kwargs}


async def run_batch(reply, *, stale=False, revoke=False):
    class Model:
        calls = 0

        async def invoke(self, messages, **kwargs):
            self.calls += 1
            return SimpleNamespace(parser_content=reply)

    class Database:
        submitted = None
        deferred = False
        checks = 0

        async def rpc_as_admin(self, name, params):
            if name == "list_cross_source_candidates":
                return [{"user_id": "test-owner", "memos": [{"id": "memo", "kind": "memo", "content": TEXT}],
                         "source_refs": [{"id": "memo"}], "existing_memory_refs": [{"id": "old", "version": 5}],
                         "checkpoint": {"has_more": False},
                         "existing_memories": [{"id": "old", "content": OTHER, "version": 5}]}]
            if name == "check_consolidation_batch":
                self.checks += 1
                self.deferred = params["p_defer"]
                return not stale
            if name == "finish_cross_source_memory_batch":
                if revoke:
                    raise RuntimeError("STALE_CONTEXT")
                self.submitted = params["p_candidates"]
                return len(self.submitted)
            raise AssertionError(name)

    settings = Settings(_env_file=None, llm_api_key="fake", memory_consolidation_offpeak_only=False)
    db = Database()
    model = Model()
    orch = BackgroundWorkerOrchestrator(
        settings, db, DualDomainMemoryService(settings),
        MemoryConsolidationService(settings, llm_override=model), None, None, None,
    )
    stats = await orch.run_memory_cycle(part="cross_source")
    assert model.calls == (0 if stale else 2 if db.deferred else 1)
    return db, stats


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    [], {}, "bad", {"candidates": {}}, {"candidates": [{"content": "invalid"}]},
    {"candidates": [verdict()] * 6},
    {"candidates": [verdict("delete")]},
    {"candidates": [verdict(related="m1")]},
    {"candidates": [verdict("conflicting", related="old")]},
    {"candidates": [verdict("conflicting", related_memory_version=99)]},
    {"candidates": [verdict("redundant", related="m2")]},
    {"candidates": [verdict("redundant", evidence=[])]},
    {"candidates": [verdict(evidence=[{"source": "s1", "quote": "假冒的引用"}])]},
    {"candidates": [verdict(evidence=[{"source": "s2", "quote": TEXT}])]},
    {"candidates": [verdict(content="12345678-1234-1234-1234-1234567890ab")]},
])
async def test_invalid_output_defers_entire_batch_instead_of_acknowledging_tickets(reply):
    db, stats = await run_batch(reply)
    assert db.submitted is None
    assert db.deferred and stats["errors"] == ["consolidate:ValueError"]


@pytest.mark.asyncio
async def test_partial_malformed_candidate_is_dropped_while_valid_candidate_commits():
    db, stats = await run_batch({"candidates": [verdict(), {"decision": "new"}]})
    assert stats["batches_completed"] == 1 and not db.deferred
    assert [c["content"] for c in db.submitted] == [TEXT]


@pytest.mark.asyncio
@pytest.mark.parametrize("items", [[], [verdict("new")], [verdict("conflicting")], [verdict("redundant")]])
async def test_verified_output_commits_once_even_if_all_redundant(items):
    db, stats = await run_batch({"candidates": items})
    assert stats["batches_completed"] == 1 and not db.deferred and db.checks == 1
    expected = [] if not items or items[0]["decision"] == "redundant" else [TEXT]
    assert [c["content"] for c in db.submitted] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "after"])
async def test_grant_change_never_acknowledges_superseded_tickets(when):
    db, stats = await run_batch({"candidates": [verdict()]}, stale=when == "before", revoke=when == "after")
    assert db.submitted is None and not db.deferred
    assert stats["consolidation_stale"] == 1


@pytest.mark.asyncio
async def test_conflicting_candidate_attaches_conflict_kind_reason_and_user_authored_caution():
    class Model:
        async def invoke(self, messages, **kwargs):
            return SimpleNamespace(
                parser_content={
                    "candidates": [
                        {
                            "memory_type": "habit_pattern",
                            "content": "现在改为晚上八点去健身房慢跑了",
                            "decision": "conflicting",
                            "related": "m1",
                            "evidence": [{"source": "s1", "quote": "现在改为晚上八点去健身房"}],
                        }
                    ]
                }
            )

    svc = MemoryConsolidationService(Settings(_env_file=None), llm_override=Model())
    res = await svc.consolidate(
        memos=[{"id": "m-new", "kind": "memo", "content": "现在改为晚上八点去健身房慢跑了", "created_at": "2026-12-20T08:00:00Z"}],
        existing_memories=[{
            "id": "old-edited",
            "version": 4,
            "content": "我习惯早上七点去公园慢跑",
            "type": "preference",
            "state": "confirmed",
            "updated_at": "2026-11-01T08:00:00Z",
            "user_authored": True,
        }],
    )
    assert len(res.accepted_candidates) == 1
    cand = res.accepted_candidates[0]
    assert cand["related_memory"] == "old-edited"
    assert cand["related_memory_version"] == 4
    assert cand["conflict_kind"] == "temporal_correction"
    assert "旧记忆由你手动编辑过" in cand["conflict_reason"]


@pytest.mark.asyncio
async def test_full_25_window_triggers_hybrid_expansion_for_up_to_8_extra_memories():
    base_25 = [
        {"id": f"base-{i}", "version": 1, "content": f"日常记录第 {i} 条", "type": "pattern", "state": "confirmed"}
        for i in range(25)
    ]
    extra_old = {
        "id": "older-26",
        "version": 9,
        "content": "以前每周三喜欢去老城区喝手冲咖啡",
        "type": "preference",
        "state": "confirmed",
        "updated_at": "2026-09-01T08:00:00Z",
    }

    class Model:
        seen_existing_count = 0

        async def invoke(self, messages, **kwargs):
            import json
            payload = json.loads(messages[-1].content)
            self.seen_existing_count = len(payload["existing_memories"])
            # m26 is the expanded 26th memory
            return SimpleNamespace(
                parser_content={
                    "candidates": [
                        {
                            "memory_type": "habit_pattern",
                            "content": "现在改成周末在家里自己手冲咖啡了",
                            "decision": "conflicting",
                            "related": "m26",
                            "evidence": [{"source": "s1", "quote": "现在改成周末在家里自己手冲咖啡"}],
                        }
                    ]
                }
            )

    class Database:
        submitted = None

        async def rpc_as_admin(self, name, params):
            if name == "list_cross_source_candidates":
                return [{
                    "user_id": "test-owner",
                    "memos": [{"id": "memo-1", "kind": "memo", "content": "现在改成周末在家里自己手冲咖啡了", "created_at": "2026-12-20T08:00:00Z"}],
                    "emotions": [],
                    "source_refs": [{"id": "memo-1"}],
                    "existing_memory_refs": [{"id": r["id"], "version": r["version"]} for r in base_25],
                    "existing_memories": base_25,
                    "checkpoint": {"has_more": False, "scope": None},
                }]
            if name == "check_consolidation_batch":
                return True
            if name == "finish_cross_source_memory_batch":
                self.submitted = params["p_candidates"]
                return len(self.submitted)
            raise AssertionError(name)

    settings = Settings(_env_file=None, llm_api_key="fake", memory_consolidation_offpeak_only=False)
    mem_svc = DualDomainMemoryService(settings)
    expand_calls = []

    async def fake_expand(**kwargs):
        expand_calls.append(kwargs)
        return [extra_old]

    mem_svc.expand_personal_memories_for_consolidation = fake_expand  # type: ignore[method-assign]
    db = Database()
    model = Model()
    orch = BackgroundWorkerOrchestrator(
        settings, db, mem_svc,
        MemoryConsolidationService(settings, llm_override=model), None, None, None,
    )
    stats = await orch.run_memory_cycle(part="cross_source")
    assert stats["batches_completed"] == 1
    assert len(expand_calls) == 1
    assert expand_calls[0]["limit"] == 8
    assert model.seen_existing_count == 26
    assert db.submitted is not None and len(db.submitted) == 1
    assert db.submitted[0]["related_memory"] == "older-26"
    assert db.submitted[0]["related_memory_version"] == 9
    assert db.submitted[0]["conflict_kind"] == "temporal_correction"
