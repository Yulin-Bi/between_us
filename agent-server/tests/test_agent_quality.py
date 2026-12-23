"""Regression tests for public wording, evidence retrieval and card boundaries."""
import asyncio

import pytest

from app.agents.chat_reads import MEMOS
from app.agents.chat_search import RecordQuery, record_page
from app.agents.negotiation_privacy import public_intent
from app.agents.neutral_mediator import _boundaries, _grounding_issue, _numbers
from app.agents.personal_assistant import PersonalAssistantEngine
from app.agents.chat_outgoing import card_issue as _card_issue
from app.memory.relevance import lexical_relevance


@pytest.mark.parametrize("text,expected", [
    ("我希望早点回家。我约了复诊，请不要告诉对方。", "我希望早点回家。"),
    ("我需要先休息。公司裁员的事别跟他说。我想在家吃饭。存款也要保密。请推迟出行。",
     "我需要先休息。我想在家吃饭。请推迟出行。"),
    ("我想去海边。之前说的都要保密。", ""),
    ("我想去海边。这件事别告诉他。我希望先聊聊。", "我希望先聊聊。"),
    ("下一句请保密。我想带家人去旅行。我需要延后出发。", "我需要延后出发。"),
    ("我希望早点离开。保密。我想先吃饭。", "我想先吃饭。"),
    ("我需要请假，因为去看病。住院的事请保密。", ""),
    ("我想先休息。奖金和前面的事请保密。", ""),
])
def test_scoped_restriction(text, expected):
    assert public_intent(text) == expected


def test_monthly_budget_is_not_available_for_one_trip():
    text = "本月预算最多900元。"
    assert _grounding_issue(_numbers(text), "选不超过900元的路线。", _boundaries(text))
    assert not _grounding_issue(_numbers(text), "这个月上限900元，先核对剩余预算。", _boundaries(text))
    mixed = "本月上限900元。先确认已用金额，确保这次不超过900元。"
    assert _grounding_issue(_numbers(text), mixed, _boundaries(text))
    assert _grounding_issue(_numbers(text), "本月上限1900元。另有900元。", _boundaries(text))


def test_todo_page_count_after_filtering():
    rows, meta = record_page(MEMOS, RecordQuery("personal_items_todo", 4, {}), [
        {"kind": "todo", "completed_at": "2026-01-01T09:00:00+08:00"},
        {"kind": "memo"}, {"kind": "todo"}, {"kind": "todo"},
    ])
    assert len(rows) == 3
    assert meta["page_counts"] == {"total": 3, "done": 1, "open": 2}
    assert "total" not in meta


@pytest.mark.parametrize("message", ["请查8月9日到8月3日的随记。", "查2月30日创建的待办。"])
def test_invalid_range_clarifies_before_reading(message):
    async def collect():
        engine = PersonalAssistantEngine(None, None, None)
        return [event async for event in engine.stream_turn(
            user_id="u", access_token="", request_id="r", lease_token="", session_id="s",
            message=message, history=[], confirmed_memories=[],
        )]
    events = asyncio.run(collect())
    assert len(events) == 1 and events[0]["type"] == "result"
    assert "还没查询" in events[0]["result"].answer
    assert not events[0]["result"].tool_calls


def test_contact_channel_match_needs_preference_and_channel():
    def score(content, query="偏好怎么联络", vector=False):
        return lexical_relevance(query, content, 0.05, has_vector=vector)

    fact = "和我沟通最好发短信"
    assert score(fact) >= 0.25
    assert not score(fact, vector=True)
    assert not score("联系方式是电话")
    assert not score("沟通时我喜欢安静")
    assert not score(fact, query="几点联系比较好")


def test_card_checks_approval_without_reading_a_promise_into_thanks():
    wording = "辛苦了，下次我请你吃饭！"
    assert _card_issue("谢谢他帮忙。", wording, [])
    assert _card_issue("谢谢他，不要说请吃饭。", wording, [])
    assert not _card_issue("我想请他吃饭表示感谢。", wording, [])
    assert not _card_issue("谢谢他帮忙。", "谢谢你伸出援手。", [])


def test_card_rejects_private_paraphrase_but_allows_public_thanks():
    secret = ["准备辞职去外地，别告诉他。"]
    assert _card_issue("只写感谢", "我要离职了", secret)
    assert _card_issue("只写感谢", "祝福我去新的地方吧", secret)
    assert not _card_issue("只写感谢", "真心谢谢你", secret)
