"""Regression tests for public wording, page counts, and card confidentiality boundaries."""

import pytest

from app.agents.chat_outgoing import OutgoingGuard
from app.agents.chat_reads import MEMOS
from app.agents.chat_search import RecordQuery, record_page
from app.agents.negotiation_privacy import public_intent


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


def test_todo_page_count_after_filtering():
    rows, meta = record_page(MEMOS, RecordQuery("personal_items_todo", 4, {}), [
        {"kind": "todo", "completed_at": "2026-01-01T09:00:00+08:00"},
        {"kind": "memo"}, {"kind": "todo"}, {"kind": "todo"},
    ])
    assert len(rows) == 3
    assert meta["page_counts"] == {"total": 3, "done": 1, "open": 2}
    assert "total" not in meta


def test_outgoing_guard_blocks_confidential_paraphrase_while_allowing_public_thanks():
    guard = OutgoingGuard.prepare("帮我写张感谢心意卡。", [])
    guard.protect_confidential("准备辞职去外地，别告诉他。")
    assert guard.check_draft("感谢", "我要离职了，谢谢你一直照顾我")
    assert guard.check_draft("感谢", "准备辞职去外地前跟你说声谢谢")
    assert not guard.check_draft("感谢", "真心谢谢你一直以来的支持")


def test_outgoing_guard_never_self_blocks_ordinary_non_confidential_memo():
    guard = OutgoingGuard.prepare("帮我把周末野餐做成小邀请。", [])
    guard.protect_confidential("周六下午带桂花糕去公园野餐，顺便拍几张合照。")
    assert not guard.check_draft("周末野餐", "周六下午带桂花糕去公园野餐，顺便拍几张合照吧。")
