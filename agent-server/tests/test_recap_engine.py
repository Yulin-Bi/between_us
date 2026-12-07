from types import SimpleNamespace

import pytest

from app.agents.recap_engine import CrossDomainRecapEngine, create_recap_dreaming_orchestrator
from app.config import Settings


class FakeRecapLLM:
    async def invoke(self, messages, **kwargs):
        return SimpleNamespace(
            parser_content={
                "title": "在忙碌的缝隙里，你慢慢学会了停一下",
                "summary": "这周你的待办排得很满，连续三天加班让晚上的疲惫感更明显；但和上个月总是硬撑相比，你已经开始主动在周三晚上留出散步的空档。",
                "advice": "下周试着把最耗神的一件事放在上午，晚上留出 20 分钟完全不看工作消息。",
                "cross_domain_connections": ["连续加班待办堆积与夜间疲惫情绪存在明显同步"],
                "longitudinal_trend": "相比前三期回顾，你在忙碌时为自己留缓冲的主动性在稳步增强。",
            },
            content="",
        )


@pytest.mark.asyncio
async def test_cross_domain_longitudinal_recap_workflow() -> None:
    engine = CrossDomainRecapEngine(Settings(), llm_override=FakeRecapLLM())
    res = await engine.generate_recap(
        scope="combined",
        period_label="2026-11-30 ~ 2026-12-06",
        memos=[{"title": "连续三天加班准备周报", "status": "open"}],
        emotions=[{"content": "晚上回家只想安静发呆", "mood": "tired"}],
        previous_reviews=[
            {"period": "第 1 期", "summary": "工作压力大时容易整周紧绷"},
            {"period": "第 2 期", "summary": "开始尝试写下情绪记录"},
            {"period": "第 3 期", "summary": "周中散步后睡眠有所改善"},
        ],
        confirmed_memories=[{"content": "散步和独处有助于恢复精力"}],
    )
    assert res.privacy_audit["passed"] is True
    assert res.token_budget["memo_count"] == 1
    assert res.token_budget["emotion_count"] == 1
    assert res.token_budget["previous_review_count"] == 3
    assert len(res.letter["cross_domain_connections"]) == 1
    assert res.workflow_meta["skill"] == "longitudinal-life-recap"


def test_dreaming_orchestrator_factory_wraps_openjiuwen_dreaming() -> None:
    from openjiuwen.core.memory.dreaming.orchestrator import DreamingOrchestrator

    async def noop() -> None:
        return None

    orch = create_recap_dreaming_orchestrator(noop, interval_seconds=1800.0)
    assert isinstance(orch, DreamingOrchestrator)
