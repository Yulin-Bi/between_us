from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService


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


class FakeUpdateCheckerWhitelist:
    async def check(self, *, new_memories, old_memories, base_chat_model, retries=2):
        assert "old_1" in old_memories
        assert "new_1" in new_memories
        return [
            SimpleNamespace(
                status=SimpleNamespace(value="add"),
                id="new_1",
                memory="连续高强度加班后更需要独处放空来恢复精力",
            )
        ]


class FakeUpdateCheckerAllRedundant:
    """Mimics openjiuwen MemUpdateChecker.check() omitting all redundant new memories."""

    async def check(self, *, new_memories, old_memories, base_chat_model, retries=2):
        return []


@pytest.mark.asyncio
async def test_revocation_between_extraction_and_comparison_prevents_second_dispatch() -> None:
    checker = AsyncMock()
    service = MemoryConsolidationService(
        Settings(_env_file=None), llm_override=FakeConsolidationLLM(), checker_override=checker
    )
    check = AsyncMock(return_value=False)
    with pytest.raises(PermissionError, match="STALE_CONTEXT"):
        await service.consolidate(
            memos=[{"content": "连续三天加班赶项目"}],
            existing_memories=[{"id": "old_1", "content": "工作忙的时候容易累"}],
            before_comparison=check,
        )
    check.assert_awaited_once()
    checker.check.assert_not_awaited()


@pytest.mark.asyncio
async def test_cross_source_consolidation_includes_chat_and_resolves_conflicts() -> None:
    settings = Settings()
    svc = MemoryConsolidationService(
        settings,
        llm_override=FakeConsolidationLLM(),
        checker_override=FakeUpdateCheckerWhitelist(),
    )
    res = await svc.consolidate(
        memos=[{"title": "连续三天加班赶项目"}],
        emotions=[{"content": "回家后只想安静一会儿"}],
        chat_messages=[{"role": "user", "content": "每次忙完大项目我都不想社交，只想躺着放空"}],
        existing_memories=[{"id": "old_1", "content": "工作忙的时候容易累"}],
    )
    assert len(res.candidates) == 1
    assert len(res.accepted_candidates) == 1
    assert res.checker_ran is True
    assert res.candidates[0]["source_kind"] == "cross_source"
    assert len(res.conflict_actions) == 1
    assert res.conflict_actions[0]["action"] == "add"
    assert res.meta["source_counts"]["chat_messages"] == 1


@pytest.mark.asyncio
async def test_mem_update_checker_empty_whitelist_drops_all_redundant_candidates() -> None:
    settings = Settings()
    svc = MemoryConsolidationService(
        settings,
        llm_override=FakeConsolidationLLM(),
        checker_override=FakeUpdateCheckerAllRedundant(),
    )
    res = await svc.consolidate(
        memos=[{"title": "连续三天加班赶项目"}],
        emotions=[{"content": "回家后只想安静一会儿"}],
        chat_messages=[{"role": "user", "content": "每次忙完大项目我都不想社交，只想躺着放空"}],
        existing_memories=[{"id": "old_1", "content": "工作忙完之后习惯安静独处恢复状态"}],
    )
    assert res.checker_ran is True
    assert res.candidates  # LLM produced a candidate
    # MemUpdateChecker omitted it as REDUNDANT -> accepted_candidates MUST be empty!
    assert res.accepted_candidates == []


@pytest.mark.asyncio
async def test_local_near_duplicate_guard_blocks_minor_rephrasing() -> None:
    settings = Settings()
    svc = MemoryConsolidationService(
        settings,
        llm_override=FakeConsolidationLLM(),
        checker_override=FakeUpdateCheckerWhitelist(),
    )
    res = await svc.consolidate(
        memos=[{"title": "连续三天加班赶项目"}],
        existing_memories=[
            {"id": "old_1", "content": "连续高强度加班后更需要独处放空来恢复精力。"}
        ],
    )
    assert res.candidates == []
    assert res.accepted_candidates == []
    assert res.checker_ran is False


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"candidates": {}}, {"candidates": [{"content": "x"}]}])
async def test_invalid_extraction_is_not_a_valid_empty_batch(payload):
    class Invalid:
        async def invoke(self, *args, **kwargs):
            return SimpleNamespace(parser_content=payload)

    service = MemoryConsolidationService(Settings(_env_file=None), llm_override=Invalid())
    with pytest.raises(ValueError):
        await service.consolidate(memos=[{"content": "synthetic input"}])
