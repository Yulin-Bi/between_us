"""Chinese chat search constraints, isolated from model guesses and unrelated disclosures."""

from datetime import date

import pytest

from app.agents.chat_filters import infer_filters, wants_next_page
from app.agents.chat_reads import AGREEMENTS, DRAFT, EMOTIONS, MEMOS, RECALL, TODO, plan_access


TODAY = date(2026, 1, 1)  # Thursday in Beijing
LAST_MONTH = {"start_date": "2025-12-01", "end_date": "2025-12-31"}


def test_rescheduling_uses_original_deadline_unless_user_specifies_creation_date():
    for scope, field in [("", "due"), ("创建", "created")]:
        assert infer_filters(f"把明天{scope}的待办改到后天", MEMOS, TODAY) == {
            "start_date": "2026-01-02", "end_date": "2026-01-02",
            "date_field": field, "status": "open", "kind": "todo",
        }


def test_new_task_deadline_does_not_restrict_a_separate_count():
    assert infer_filters("记个待办，明天去修车，另外看看我还有多少条待办", MEMOS, TODAY) == {
        "kind": "todo", "mode": "count",
    }


@pytest.mark.parametrize(("question", "tool", "expected"), [
    ("上月有几天疲倦", EMOTIONS, dict(**LAST_MONTH, mode="days", mood="疲倦")),
    ("上个月心情是“疲倦”的有几天？", EMOTIONS, dict(**LAST_MONTH, mode="days", mood="疲倦")),
    ("我上个月有多少天心情不好？", EMOTIONS, dict(**LAST_MONTH, mode="days", mood="distress")),
    ("只统计上月情绪", EMOTIONS, dict(**LAST_MONTH, mode="count")),
    ("我们今年一共完成了多少个约定？", AGREEMENTS,
     dict(mode="count", status="done", start_date="2026-01-01", end_date="2026-12-31")),
    ("本年完成多少个小约定", AGREEMENTS,
     dict(mode="count", status="done", start_date="2026-01-01", end_date="2026-12-31")),
    ("上个月未完成的约定数量", AGREEMENTS, dict(**LAST_MONTH, status="open", mode="count")),
    ("还有哪些超过截止日期的待办？", MEMOS, dict(kind="todo", status="overdue", mode="list")),
    ("上月完成了几项待办", MEMOS, dict(**LAST_MONTH, kind="todo", mode="count", status="done", date_field="completed")),
    ("查上个月创建且已完成的待办", MEMOS, dict(**LAST_MONTH, kind="todo", status="done", date_field="created")),
    ("只查上个月到期的未完成待办", MEMOS, dict(**LAST_MONTH, kind="todo", status="open", date_field="due")),
    ("帮我找一下三个月前关于旅游的备忘。", MEMOS,
     dict(kind="memo", q="旅游", start_date="2025-10-01", end_date="2025-10-31")),
    ("只查备忘，检索三个月前关于旅游的第2页", MEMOS,
     dict(kind="memo", q="旅游", start_date="2025-10-01", end_date="2025-10-31", page=2, mode="list")),
    ("只查备忘，统计2025年6月3日到2025年6月30日出现‘旅游’的总条数", MEMOS,
     dict(kind="memo", q="旅游", start_date="2025-06-03", end_date="2025-06-30", mode="count")),
    ("只查备忘，列出最新15条", MEMOS, dict(kind="memo", limit=15, mode="list")),
    ("只查备忘中的“100%_ 旅行”，第二页，每页五条", MEMOS,
     dict(kind="memo", q="100%_ 旅行", page=2, limit=5, mode="list")),
    ("只查我的备忘，提到房租的是哪几条？", MEMOS, dict(q="房租", mode="list", kind="memo")),
    ("查小约定里关于电影的记录", AGREEMENTS, dict(q="电影")),
    ("统计情绪记录中出现“下周”的条数", EMOTIONS, dict(q="下周", mode="count")),
    ("只查备忘，关键词是“上月列出她的情绪，第3页”", MEMOS,
     dict(kind="memo", q="上月列出她的情绪，第3页")),
])
def test_explicit_constraints(question, tool, expected):
    assert plan_access(question).required == (tool,)
    assert infer_filters(question, tool, TODAY) == expected
    for other in {MEMOS, EMOTIONS, AGREEMENTS, RECALL, DRAFT, TODO} - {tool}:
        assert infer_filters(question, other, TODAY) == {}


@pytest.mark.parametrize(("period", "start", "end"), [
    ("昨天", "2025-12-31", "2025-12-31"),
    ("本周", "2025-12-29", "2026-01-04"),
    ("上个星期", "2025-12-22", "2025-12-28"),
    ("上周三", "2025-12-24", "2025-12-24"),
    ("近七天", "2025-12-26", "2026-01-01"),
    ("最近两周", "2025-12-19", "2026-01-01"),
    ("近三个月", "2025-10-02", "2026-01-01"),
    ("2周前", "2025-12-15", "2025-12-21"),
    ("去年", "2025-01-01", "2025-12-31"),
    ("上个月3号", "2025-12-03", "2025-12-03"),
    ("2024年2月", "2024-02-01", "2024-02-29"),
    ("2024年2月1日至2月29日", "2024-02-01", "2024-02-29"),
    ("去年12月30日到1月1号", "2025-12-30", "2026-01-01"),
    ("2025/06/01～2025/06/03", "2025-06-01", "2025-06-03"),
    ("2025-07-01到2025-07-01", "2025-07-01", "2025-07-01"),
    ("2025年12月一日至十五日", "2025-12-01", "2025-12-15"),
])
def test_beijing_calendar_boundaries(period, start, end):
    assert infer_filters(f"查{period}的备忘", MEMOS, TODAY) == {
        "kind": "memo", "start_date": start, "end_date": end,
    }


@pytest.mark.parametrize("period", ["2025年2月29日", "2025-02-30", "2026-03-03至2026-03-02", "2026年13月", "近0天"])
def test_bad_dates_do_not_become_an_unfiltered_query(period):
    with pytest.raises(ValueError, match="INVALID_SEARCH_DATE"):
        infer_filters(f"查{period}的备忘", MEMOS, TODAY)


def test_source_scopes_do_not_inherit_each_others_dates_or_terms():
    message = "只查上月备忘和本月情绪"
    assert plan_access(message).required == (MEMOS, EMOTIONS)
    assert infer_filters(message, MEMOS, TODAY) == dict(**LAST_MONTH, kind="memo")
    assert infer_filters(message, EMOTIONS, TODAY) == dict(start_date="2026-01-01", end_date="2026-01-31")
    message = "不要查昨天的备忘，帮我统计上个月的情绪"
    assert infer_filters(message, MEMOS, TODAY) == {}
    assert infer_filters(message, EMOTIONS, TODAY) == dict(**LAST_MONTH, mode="count")


@pytest.mark.parametrize("message", ["查备忘", "只查备忘", "只看待办", "查备忘和待办"])
def test_unfiltered_reads_keep_existing_contract(message):
    assert infer_filters(message, MEMOS, TODAY) == {}


@pytest.mark.parametrize("message", [
    "请查对方上月的备忘", "帮我找她2025年12月的待办", "他上周有几天疲倦", "别人的待办总数",
    "帮我查他上个月的情绪记录", "只统计我的待办，别调用任何工具", "只根据本条消息，查昨天的情绪",
])
def test_other_subject_or_no_read_conditions_cannot_substitute_personal_records(message):
    access = plan_access(message)
    assert not access.required
    assert {EMOTIONS, AGREEMENTS, MEMOS, RECALL} <= access.blocked


def test_statistics_respect_the_scope_and_refusals():
    access = plan_access("只统计本月待办")
    assert access.item_kind == "todo" and access.required == (MEMOS,)
    assert access.blocked == {EMOTIONS, AGREEMENTS, RECALL, DRAFT, TODO}
    access = plan_access("别统计我的心情记录，只列出我的待办")
    assert access.item_kind == "todo" and access.required == (MEMOS,)
    assert EMOTIONS in access.blocked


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
def test_ordinary_or_quoted_mood_phrases_do_not_force_a_lookup(message):
    assert not plan_access(message).required
