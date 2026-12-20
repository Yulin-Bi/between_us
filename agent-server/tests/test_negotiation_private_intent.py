from types import SimpleNamespace

import pytest

from app.agents.negotiation_privacy import public_intent
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.config import Settings


@pytest.mark.parametrize("text,expected", [
    ("我准备换工作，千万别让对方知道换工作的事情。我只是想早点安排晚饭。", "我只是想早点安排晚饭。"),
    ("帮我保密，家里有变故。", ""),
    ("这段不要告诉她：我换了工作。", ""),
    ("不要打电话，也不想出门。", "不要打电话，也不想出门。"),
    ("这周预算两人加起来不超120元。", "这周预算两人加起来不超120元。"),
])
def test_explicit_private_context(text, expected):
    assert public_intent(text) == expected


@pytest.mark.asyncio
async def test_confidential_topic_not_reimported_from_history_or_earlier_proposal():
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
    assert len(seen)==1 and "换工作" not in seen[0] and "早点安排" in seen[0]
    out=await engine.generate_proposal(briefs=["最近失业，这件事请保密。", "一起去买车"])
    assert len(seen)==1 and "买车" not in str(out.proposal) and out.privacy_audit["passed"]
