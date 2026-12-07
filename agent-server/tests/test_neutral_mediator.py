from types import SimpleNamespace

import pytest

from app.agents.neutral_mediator import NeutralMediatorEngine
from app.config import Settings


class FakeMediatorLLM:
    """Simulates an openJiuwen Model returning structured JSON (tests leak-rewrite & pass)."""

    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def invoke(self, messages, **kwargs):
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return SimpleNamespace(parser_content=self._responses[idx], content="")


@pytest.mark.asyncio
async def test_neutral_mediator_workflow_passes_clean_proposal() -> None:
    fake_llm = FakeMediatorLLM(
        [
            {
                "title": "先留出 30 分钟彼此安心聊聊",
                "summary": "双方都看重未来生活的稳定与被倾听的感觉，建议先用两周做低压力准备，再共同做决定。",
                "reason": "把一次性大决定拆成小步试行，既照顾对变化的顾虑，也保留共同前进的空间。",
                "steps": [
                    "本周日晚饭后留出 30 分钟，不急着下结论，只写下各自最在意的 2 件事",
                    "下周末一起去目标区域散步半天，实地感受生活节奏",
                    "两周后复盘一次，双方都认可再推进下一步",
                ],
            }
        ]
    )
    engine = NeutralMediatorEngine(Settings(), llm_override=fake_llm)
    out = await engine.generate_proposal(
        briefs=[
            {"brief": "我害怕换城市以后完全没有朋友，每天下班都很孤单"},
            {"brief": "新机会的成长空间很大，我很想一起试试看"},
        ],
        shared_facts=[{"content": "双方都习惯在重要决定前留出缓冲期"}],
    )
    assert fake_llm.calls == 1
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is False
    assert out.workflow_meta["engine"] == "openjiuwen.Workflow"
    assert "30 分钟" in out.proposal["title"]


@pytest.mark.asyncio
async def test_neutral_mediator_auto_rewrites_when_first_draft_leaks_private_quote() -> None:
    fake_llm = FakeMediatorLLM(
        [
            # First draft accidentally echoes private wording & attribution
            {
                "title": "关于搬家的平衡方案",
                "summary": "一方提到害怕换城市以后完全没有朋友，另一方想争取工作机会。",
                "reason": "希望在这次重要决定中兼顾双方各自的现实需求与感受。",
                "steps": ["周末一起聊聊"],
            },
            # Second draft after self-redaction pass is clean
            {
                "title": "分阶段试探的新生活方案",
                "summary": "双方既看重职业发展，也希望维系熟悉的支持网络，建议先用三个月做低压力评估。",
                "reason": "分阶段试行可以在不草率做决定的前提下，同时尊重安全感与成长期待。",
                "steps": ["每月留出一次共同短途体验", "三个月后再一起确认最终安排"],
            },
        ]
    )
    engine = NeutralMediatorEngine(Settings(), llm_override=fake_llm)
    out = await engine.generate_proposal(
        briefs=[{"brief": "我害怕换城市以后完全没有朋友，每天下班都很孤单"}],
    )
    assert fake_llm.calls == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True
    assert "分阶段" in out.proposal["title"]
