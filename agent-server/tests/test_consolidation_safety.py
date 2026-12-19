"""Exercise the installed checker and real worker, without an external model."""
import json
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService
from app.workers.background import BackgroundWorkerOrchestrator

TEXT = "每天傍晚习惯沿着公园散步"
OTHER = "听节奏舒缓的音乐会放松下来"
OLD = "工作忙碌时更希望收到文字消息"


def verdict(ident="new_1", kind="none"):
    return {"info_id": ident, "result": kind, "info_text": TEXT,
            "related_infos": {} if kind == "none" else {"old_1": OLD}}


async def run_batch(reply, *, multiple=False):
    class Model:
        calls = 0

        async def invoke(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(parser_content={"candidates": [
                    {"memory_type": "habit_pattern", "content": text, "source_kind": "memo"}
                    for text in ([TEXT, OTHER] if multiple else [TEXT])
                ]})
            return SimpleNamespace(content=json.dumps(reply, ensure_ascii=False))

    class Database:
        submitted = None
        deferred = False

        async def rpc_as_admin(self, name, params):
            if name == "list_cross_source_candidates":
                return [{"user_id": "test-owner", "memos": [{"content": TEXT}],
                         "source_refs": [{"id": "memo"}], "existing_memory_refs": [{"id": "old_1"}],
                         "checkpoint": {"has_more": False},
                         "existing_memories": [{"id": "old_1", "content": OLD}]}]
            if name == "check_consolidation_batch":
                self.deferred = params["p_defer"]
                return True
            if name == "finish_cross_source_memory_batch":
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
    assert model.calls >= 2
    return db, stats


@pytest.mark.asyncio
@pytest.mark.parametrize("reply,multiple", [
    ([], False), ("bad", False), ({"result": "none"}, False), ([verdict("unknown")], False),
    ([verdict(), verdict()], False), ([verdict()], True),
    ([{**verdict(kind="redundant"), "related_infos": {"unknown": OLD}}], False),
])
async def test_unverified_comparison_defers_source_tickets(reply, multiple):
    db, stats = await run_batch(reply, multiple=multiple)
    assert db.submitted is None
    assert db.deferred and stats["errors"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["none", "conflicting", "redundant"])
async def test_verified_comparison_commits_once_even_if_all_redundant(kind):
    db, stats = await run_batch([verdict(kind=kind)])
    assert stats["batches_completed"] == 1 and not db.deferred
    assert [c["content"] for c in db.submitted] == ([] if kind == "redundant" else [TEXT])
