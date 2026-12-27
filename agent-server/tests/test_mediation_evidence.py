"""Privacy-boundary and context-scope checks for neutral mediation."""
import json
from types import SimpleNamespace

import pytest

from app.agents.neutral_mediator import NeutralMediatorEngine, SanitizeBriefsComponent, _rewrite_focus
from app.config import Settings


class Responses:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.turns = []

    async def invoke(self, messages, **kwargs):
        self.turns.append([m.content for m in messages])
        return SimpleNamespace(parser_content=next(self.replies))


async def test_sanitize_preserves_both_editions_and_honors_reference_context_flag():
    first = {"approved_brief": "这周交通最多花九百", "original_brief": "这个月交通最多花3000元，我怕失业。"}
    second = {"approved_brief": "想去郊外", "original_brief": "我想去郊外看花"}
    paid = "本周交通已支出350元"
    for allow, older in [(True, True), (False, False), (True, False)]:
        result = await SanitizeBriefsComponent().invoke({
            "briefs": [dict(first, reference_context=allow), second],
            "shared_facts": [{"content": paid, "older": older}],
        }, None, None)
        payload = json.loads(result["mediator_prompt_json"])
        for source, view in zip((first, second), payload["perspectives"], strict=True):
            assert source["original_brief"] == view["private_original"]
            assert source["approved_brief"] == view["approved_brief"]
        if not allow:
            assert paid not in str(payload)
        else:
            key = "older_shared_facts" if older else "shared_facts"
            assert paid in payload[key]


def test_feedback_identifies_only_a_position_without_repeating_private_strings():
    prompt = {"perspectives": [
        {"needs_summary": "周日可以一起去游泳"},
        {"needs_summary": "改天再约", "private_original": "考试准备得不充分，不想解释"},
    ]}
    hint = _rewrite_focus(prompt, ["考试准备得不充分"])
    assert "第2份原稿" in hint and "考试" not in hint and "改天" not in hint
    assert _rewrite_focus(prompt, ["不在输入中"]) == ""


async def test_retry_focus_never_echoes_private_strings_into_system_prompt():
    phrase = "想找周围比较安静的图书馆"
    echo = dict(title="周末安排", summary=phrase, reason="安静的环境方便两个人一起阅读。", steps=["先查开放时间"])
    safe = dict(echo, summary="优先找一间安静的自习室。")
    model = Responses(echo, safe)
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=model)
    result = await engine.generate_proposal(
        briefs=[{"approved_brief": "想找安静地方学习。", "original_brief": phrase}, {"approved_brief": "想一起看书"}]
    )
    assert result.proposal == safe
    assert len(model.turns) == 2
    assert phrase[:8] not in model.turns[1][0]
    model = Responses(echo, echo, echo)
    with pytest.raises(PermissionError):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=model).generate_proposal(
            briefs=[{"approved_brief": "想找安静地方学习。", "original_brief": phrase}, {"approved_brief": "想一起看书"}],
        )
    assert len(model.turns) == 3
