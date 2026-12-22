import json
from types import SimpleNamespace

import pytest

from app.agents.negotiation_privacy import public_intent
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.config import Settings


def _perspectives(message):
    return json.loads(message[message.index("{"):])["perspectives"]


@pytest.mark.parametrize("text,expected", [
    ("我准备换工作，千万别让对方知道换工作的事情。我只是想早点安排晚饭。", "我只是想早点安排晚饭。"),
    ("帮我保密，家里有变故。", ""),
    ("这段不要告诉她：我换了工作。", ""),
    ("不要打电话，也不想出门。", "不要打电话，也不想出门。"),
    ("这周预算两人加起来不超120元。", "这周预算两人加起来不超120元。"),
    ("下面这件事请保密。周五要复诊。我希望改到周六。", "我希望改到周六。"),
    ("下面这件事请保密。\n我想辞职。我希望房租别涨。", "我希望房租别涨。"),
    ("只和你说。周三我有面试。我希望租金保持不变。", "我希望租金保持不变。"),
    ("别告诉她我还在还债。我希望她不知道我还有欠款。", ""),
    ("公司裁员，想先瞒着对方。但我也想一起换房。", "但我也想一起换房。"),
    ("工作有变，别跟另一半说。我也想早点回家，只是房租真不能再涨了。",
     "我也想早点回家，只是房租真不能再涨了。"),
    ("我准备辞职，这个先放在咱们之间。只谈租一间有窗的房子。", "只谈租一间有窗的房子。"),
    ("工作有变，先不要对他说。房租上限是3500元，不能再高。", "房租上限是3500元，不能再高。"),
    ("落选了，帮我保密。我希望房租别涨。我希望通勤少于45分钟。", "我希望房租别涨。我希望通勤少于45分钟。"),
    ("家里有事请保密。我希望把聚会改到周六，因为周五要复诊。", "我希望把聚会改到周六。"),
    ("以下全部保密。我想换个房子。我希望早点搬。", ""),
    ("这段请保密。我希望别让她知道是我借的钱。", ""),
    ("请你不要取消约定。我也不想离职。", "请你不要取消约定。我也不想离职。"),
])
def test_explicit_private_context(text, expected):
    assert public_intent(text) == expected


@pytest.mark.asyncio
async def test_full_private_brief_and_separate_public_constraint():
    seen = []

    class Model:
        async def invoke(self, messages, **kwargs):
            seen.append(messages[1].content)
            return SimpleNamespace(parser_content={
                "title":"给晚饭留点弹性", "summary":"可以提前说一声，来不及也能各自先吃。",
                "reason":"把确认时间留得早一点，方便彼此安排。", "steps":["先确认能否一起吃。"]
            })
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=Model())
    await engine.generate_proposal(
        briefs=[{"approved_brief":"我准备换工作，千万别让对方知道换工作的事情。我只是想早点安排晚饭。"},
                {"approved_brief":"还不确定时间"}], topic="晚饭",
        shared_facts=[{"content":"可能换工作"}], previous_proposal={"description":"换工作"},
    )
    assert len(seen) == 1
    side = _perspectives(seen[0])[0]
    assert "换工作" in side["approved_brief"] and side["needs_summary"] == "我只是想早点安排晚饭。"
    out=await engine.generate_proposal(briefs=["最近失业，这件事请保密。", "一起去买车"])
    assert len(seen)==1 and "买车" not in str(out.proposal) and out.privacy_audit["passed"]


@pytest.mark.asyncio
async def test_mediator_gets_private_context_but_never_releases_it_in_output():
    seen = []

    class Model:
        async def invoke(self, messages, **kwargs):
            seen.append([m.content for m in messages])
            return SimpleNamespace(parser_content={
                "title": "重新安排聚会", "summary": "可以等复诊之后再定时间。" if len(seen) == 1 else "可以先看看周六是否有空。",
                "reason": "先核对时间，方便两个人都提前做准备。", "steps": ["确认时间。"],
            })

    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=Model())
    out = await engine.generate_proposal(
        briefs=["下面这件事请保密。周五要复诊。我希望聚会改到周六。", "周末见面。"], topic="聚会",
        shared_facts=["复诊"], previous_proposal={"description": "复诊"},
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
    ("steps", ["先留出周五的时间。"]),
    ("steps", ["先准备好紫色风筝。"]),
])
async def test_both_private_originals_never_escape_in_public_fields(field, leak):
    seen = []
    approved = "我希望周六见面。"
    first = "周五要复诊，帮我保密。我希望周六见面。"
    second = "我打算辞职，另外准备了紫色风筝。"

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
        assert sides[1]["private_original"] == second and sides[1]["needs_summary"] == "我也想见面。"
    assert "复诊" not in str(blocked.value) and "辞职" not in str(blocked.value)
