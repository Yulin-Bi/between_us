from types import SimpleNamespace

import pytest

from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService


class FakeConsolidationLLM:
    async def invoke(self, messages, **kwargs):
        return SimpleNamespace(
            parser_content={
                "candidates": [
                    {
                        "memory_type": "habit_pattern",
                        "content": "连续高强度加班后更需要独处放空来恢复精力",
                        "source_kind": "cross_source",
                        "evidence_quote": "连续三天加班 + 回家只想安静一会儿",
                    },
                    # Malformed entry should be skipped individually without dropping valid ones
                    {"memory_type": "invalid_type", "content": "x"},
                ]
            },
            content="",
        )


class FakeUpdateChecker:
    async def check(self, *, new_memories, old_memories, base_chat_model, retries=2):
        assert "old_1" in old_memories
        assert "new_1" in new_memories
        return [
            SimpleNamespace(
                action="UPDATE",
                id="old_1",
                memory="连续高强度加班后更需要独处放空来恢复精力",
            )
        ]


@pytest.mark.asyncio
async def test_cross_source_consolidation_includes_chat_and_resolves_conflicts() -> None:
    settings = Settings()
    mem = DualDomainMemoryService(settings)
    svc = MemoryConsolidationService(
        settings,
        mem,
        llm_override=FakeConsolidationLLM(),
        checker_override=FakeUpdateChecker(),
    )
    res = await svc.consolidate(
        user_id="u1",
        memos=[{"title": "连续三天加班赶项目"}],
        emotions=[{"content": "回家后只想安静一会儿"}],
        chat_messages=[{"role": "user", "content": "每次忙完大项目我都不想社交，只想躺着放空"}],
        existing_memories=[{"id": "old_1", "content": "工作忙的时候容易累"}],
    )
    assert len(res.candidates) == 1
    assert res.candidates[0]["source_kind"] == "cross_source"
    assert len(res.conflict_actions) == 1
    assert res.conflict_actions[0]["action"] == "UPDATE"
    assert res.meta["source_counts"]["chat_messages"] == 1
