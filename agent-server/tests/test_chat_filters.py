"""Pagination intent detection and cross-user privacy isolation."""

import pytest

from app.agents.chat_filters import wants_next_page
from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL, plan_access


@pytest.mark.parametrize("message", [
    "请查对方上月的备忘", "帮我找她2025年12月的待办", "他上周有几天疲倦", "别人的待办总数",
    "帮我查他上个月的情绪记录",
])
def test_other_subject_cannot_substitute_personal_records(message):
    access = plan_access(message)
    assert not access.required
    assert {EMOTIONS, AGREEMENTS, MEMOS, RECALL} <= access.blocked


@pytest.mark.parametrize("message", [
    "下一页", "再看下一页", "继续往前查，还有吗？", "请翻到下一页", "能不能给我看看下一页？", "继续翻页",
])
def test_standalone_followups(message):
    assert wants_next_page(message)


@pytest.mark.parametrize("message", [
    "继续", "还有吗", "之前说到哪里？", "请不要翻到下一页", "帮我查情绪的下一页", "下一页，查他的备忘",
    "来，翻译‘下一页’", "下一页，只看这条消息", "我很疲倦", "告诉我下一页功能怎么用",
])
def test_followup_not_taken_from_another_request_or_refusal(message):
    assert not wants_next_page(message)


@pytest.mark.parametrize("message", [
    "你有没有心情聊天", "最近几天疲倦怎么办", "你觉得我最近心情有没有好一点", "哪些情绪需要特别注意",
    "今天的心情有几个字", "你最近肯定有几次忘记了", "请把「我上月有几天疲倦」翻译成英文",
])
def test_ordinary_or_quoted_mood_phrases_do_not_force_or_block_lookup(message):
    access = plan_access(message)
    assert not access.required and not access.blocked
