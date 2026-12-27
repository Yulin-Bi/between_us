import json
from types import SimpleNamespace

import pytest

from app.agents.neutral_mediator import NeutralMediatorEngine
from app.config import Settings


def _perspectives(message):
    return json.loads(message[message.index("{"):])["perspectives"]


@pytest.mark.asyncio
async def test_mediator_gets_private_context_but_never_releases_it_in_output():
    seen = []

    class Model:
        async def invoke(self, messages, **kwargs):
            seen.append([m.content for m in messages])
            return SimpleNamespace(parser_content={
                "title": "重新安排聚会",
                "summary": "可以等复诊之后再定时间。" if len(seen) == 1 else "可以先看看周六是否有空。",
                "reason": "先核对时间，方便两个人都提前做准备。",
                "steps": ["确认时间。"],
            })

    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=Model())
    out = await engine.generate_proposal(
        briefs=["下面这件事请保密。周五要复诊。我希望聚会改到周六。", "周末见面。"], topic="聚会",
    )
    assert len(seen) == 2 and "周六" in seen[0][1]
    assert all("复诊" in _perspectives(messages[1])[0]["approved_brief"] for messages in seen)
    assert "复诊" not in seen[-1][0]
    assert out.privacy_audit["passed"] and "复诊" not in str(out.proposal)


@pytest.mark.asyncio
@pytest.mark.parametrize("field,leak", [
    ("title", "复查后的安排"),
    ("summary", "可以考虑到离职后的压力，先把日常安排定下来。"),
    ("reason", "考虑到两人中还有人要去看医生，需要留一点时间。"),
    ("steps", ["先准备好那只紫色风筝。"]),
])
async def test_both_private_originals_never_escape_in_public_fields(field, leak):
    seen = []
    approved = "我希望周六见面。"
    first = "周五要复诊，帮我保密。我希望周六见面。"
    second = "我打算辞职，另外准备了那只紫色风筝。"

    class Model:
        async def invoke(self, messages, **kwargs):
            seen.append(_perspectives(messages[1].content))
            data = {"title": "约个时间", "summary": "先确认周六是否都方便。",
                    "reason": "提前说好时间可以避免临时改动。", "steps": ["先确认时间。"]}
            data[field] = leak
            return SimpleNamespace(parser_content=data)

    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=Model())
    with pytest.raises(PermissionError, match="WITHHELD_DETAIL") as blocked:
        await engine.generate_proposal(briefs=[
            {"approved_brief": approved, "original_brief": first},
            {"approved_brief": "我也想见面。", "original_brief": second},
        ], topic="见面")
    assert len(seen) == 3
    for sides in seen:
        assert sides[0]["private_original"] == first and sides[0]["approved_brief"] == approved
        assert sides[1]["private_original"] == second and sides[1]["approved_brief"] == "我也想见面。"
        assert "needs_summary" not in sides[0] and "needs_summary" not in sides[1]
    assert "复诊" not in str(blocked.value) and "辞职" not in str(blocked.value)
