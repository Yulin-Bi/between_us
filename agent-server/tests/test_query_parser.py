"""Unit tests for query sanitization, attribute-query gating, and Beijing-timezone Chinese time parsing."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.agents.chat_search import resolve_relative_date_range
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.query_parser import (
    BEIJING_TZ,
    content_matches_time_window,
    is_attribute_query,
    parse_chinese_time_window,
    parse_memory_query,
    sanitize_query,
)


def test_sanitize_query_strips_invisible_control_and_chat_headers_preserving_quotes():
    raw = (
        "\ufeffSender (untrusted metadata): bot\n"
        "[2026-06-08 14:30:00 UTC] \u200b\u200f我\x07想查「去年12月」\u200c的\t\n旅行计划  "
    )
    assert sanitize_query(raw) == "我想查「去年12月」的 旅行计划"

    copied_wechat = "小红 2026-06-08 19:20:05\n明天去哪儿吃饭？"
    assert sanitize_query(copied_wechat) == "明天去哪儿吃饭?"

    inline_date = "2026-06-08 去西湖发生了什么"
    assert sanitize_query(inline_date) == "2026-06-08 去西湖发生了什么"

    assert sanitize_query("") == ""
    assert sanitize_query(None) == ""


@pytest.mark.parametrize(
    "query",
    [
        "我今年多大了",
        "她几岁了",
        "我今年爱好是什么",
        "王芳是谁",
        "我叫什么名字",
        "我住址在哪",
        "我今年生日是什么时候",
        "我的年龄是多少",
        "我平时沟通偏好是什么",
        "我有什么喝咖啡习惯",
        "我上周喜欢吃什么",
        "我的忌口是什么",
        "我对什么食物过敏",
        "我聊天有什么雷区",
        "我们的纪念日是哪天",
        "我的性格怎么样",
        "我最怕什么",
    ],
)
def test_attribute_query_gate_suppresses_time_window(query: str):
    assert is_attribute_query(query) is True
    now = datetime(2026, 6, 8, 12, 0, tzinfo=BEIJING_TZ)
    assert parse_chinese_time_window(query, now=now) is None
    parsed = parse_memory_query(query, now=now)
    assert parsed.is_attribute_query is True
    assert parsed.time_window is None
    assert parsed.semantic_text == parsed.sanitized


def test_beijing_utc8_day_boundary_cutoff():
    # 2026-06-08 17:00 UTC == 2026-06-09 01:00 Beijing time (UTC+8)!
    utc_late = datetime(2026, 6, 8, 17, 0, tzinfo=timezone.utc)
    win_today = parse_chinese_time_window("今天去了哪儿", now=utc_late)
    assert win_today is not None
    assert win_today.start == datetime(2026, 6, 9, 0, 0, tzinfo=BEIJING_TZ)
    assert win_today.end == datetime(2026, 6, 10, 0, 0, tzinfo=BEIJING_TZ)
    assert win_today.date_range() == (date(2026, 6, 9), date(2026, 6, 9))

    win_yesterday = parse_chinese_time_window("昨天加班了吗", now=utc_late)
    assert win_yesterday is not None
    assert win_yesterday.date_range() == (date(2026, 6, 8), date(2026, 6, 8))


@pytest.mark.parametrize(
    ("query", "expected_range"),
    [
        # Anchor: Wednesday 2026-06-10 14:00+08:00 (week Mon Jun 8 .. Sun Jun 14)
        ("前天干嘛了", (date(2026, 6, 8), date(2026, 6, 8))),
        ("昨天去了哪", (date(2026, 6, 9), date(2026, 6, 9))),
        ("今天有什么安排", (date(2026, 6, 10), date(2026, 6, 10))),
        ("明天要做什么", (date(2026, 6, 11), date(2026, 6, 11))),
        ("后天出差去哪", (date(2026, 6, 12), date(2026, 6, 12))),
        ("前两天买了什么", (date(2026, 6, 8), date(2026, 6, 9))),
        ("上周开会内容", (date(2026, 6, 1), date(2026, 6, 7))),
        ("本周安排", (date(2026, 6, 8), date(2026, 6, 14))),
        ("这周去了哪里", (date(2026, 6, 8), date(2026, 6, 14))),
        ("下周出差计划", (date(2026, 6, 15), date(2026, 6, 21))),
        ("这周末约了谁", (date(2026, 6, 13), date(2026, 6, 14))),
        ("下周末去露营", (date(2026, 6, 20), date(2026, 6, 21))),
        ("上个月花了多少钱", (date(2026, 5, 1), date(2026, 5, 31))),
        ("本月工作复盘", (date(2026, 6, 1), date(2026, 6, 30))),
        ("下个月体检安排", (date(2026, 7, 1), date(2026, 7, 31))),
        ("去年12月去北海道", (date(2025, 12, 1), date(2025, 12, 31))),
        ("去年去过哪些城市", (date(2025, 1, 1), date(2025, 12, 31))),
        ("今年去了几次医院", (date(2026, 1, 1), date(2026, 12, 31))),
        ("明年搬家打算", (date(2027, 1, 1), date(2027, 12, 31))),
        ("最近三天睡得好吗", (date(2026, 6, 7), date(2026, 6, 10))),
        ("近两周运动记录", (date(2026, 5, 27), date(2026, 6, 10))),
        ("最近10天加班情况", (date(2026, 5, 31), date(2026, 6, 10))),
        ("最近半个月买菜开销", (date(2026, 5, 26), date(2026, 6, 10))),
        ("2026年6月8日去哪了", (date(2026, 6, 8), date(2026, 6, 8))),
        ("2026-06-08 会议纪要", (date(2026, 6, 8), date(2026, 6, 8))),
        ("6月8号吃了什么", (date(2026, 6, 8), date(2026, 6, 8))),
        ("8月休假计划", (date(2026, 8, 1), date(2026, 8, 31))),
        ("2026年8月旅行预算", (date(2026, 8, 1), date(2026, 8, 31))),
    ],
)
def test_relative_and_absolute_chinese_time_windows(query: str, expected_range: tuple[date, date]):
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    win = parse_chinese_time_window(query, now=anchor)
    assert win is not None
    assert win.date_range() == expected_range


@pytest.mark.parametrize(
    "bad_query",
    [
        "6月32日去哪儿了",
        "2026-02-30 开会记录",
        "2026年13月1日发生的事",
        "宝宝3月龄体检记录",
        f"最近{'9' * 5000}天发生的事",
        "最近0天发生了什么",
    ],
)
def test_invalid_dates_and_huge_numbers_do_not_crash_or_misfire(bad_query: str):
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    assert parse_chinese_time_window(bad_query, now=anchor) is None


def test_parse_memory_query_strips_framing_time_words_with_short_fallback():
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    parsed = parse_memory_query("上周去西湖划船的记录", now=anchor)
    assert parsed.time_window is not None
    assert parsed.time_stripped is True
    assert "上周" not in parsed.semantic_text
    assert "西湖划船" in parsed.semantic_text

    # Pure time expression falls back to sanitized rather than emptying semantic_text
    short_parsed = parse_memory_query("昨天", now=anchor)
    assert short_parsed.time_window is not None
    assert short_parsed.time_stripped is False
    assert short_parsed.semantic_text == "昨天"

    # Respects time_filter_enabled=False grayscale flag
    disabled = parse_memory_query("上周去西湖划船", now=anchor, time_filter_enabled=False)
    assert disabled.time_window is None
    assert disabled.semantic_text == disabled.sanitized


def test_chat_search_relative_date_range_helper():
    today = date(2026, 6, 10)
    assert resolve_relative_date_range("上周加班记录", today=today) == ("2026-06-01", "2026-06-07")
    assert resolve_relative_date_range("这周末约了什么", today=today) == ("2026-06-13", "2026-06-14")
    assert resolve_relative_date_range("我今年爱好是什么", today=today) is None


@pytest.mark.asyncio
async def test_time_window_soft_boost_never_hard_filters_updated_at():
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    svc = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        # Content mentions June 8, even though updated_at is from 100 days ago!
        {
            "id": "m-june8",
            "scope_type": "personal",
            "owner_id": "u1",
            "content": "2026年6月8日去西湖划船看荷花",
            "updated_at": (anchor - timedelta(days=100)).isoformat(),
        },
        # Newer updated_at, but content is about March 1
        {
            "id": "m-march1",
            "scope_type": "personal",
            "owner_id": "u1",
            "content": "2026年3月1日去西湖看梅花",
            "updated_at": anchor.isoformat(),
        },
    ]
    win = parse_chinese_time_window("6月8号去西湖干嘛了", now=anchor)
    assert content_matches_time_window(rows[0]["content"], win, now=anchor) is True
    assert content_matches_time_window(rows[1]["content"], win, now=anchor) is False

    out = await svc.recall_for_chat(
        query="6月8号去西湖干嘛了",
        user_id="u1",
        relationship_id=None,
        confirmed_memories=rows,
        now=anchor,
    )
    hits = [m for m in out if m.score >= 0.25]
    # Both stay recallable (updated_at NOT hard-filtered!), with June 8 boosted cleanly to #1.
    assert [m.mem_id for m in hits] == ["m-june8", "m-march1"]


def test_past_event_query_with_modifier_like_keeps_time_window() -> None:
    anchor = datetime(2026, 12, 25, 12, 0, tzinfo=BEIJING_TZ)
    parsed = parse_memory_query("去年12月旅行住过什么喜欢的酒店？", now=anchor)
    assert parsed.is_attribute_query is False
    assert parsed.time_window is not None
    assert parsed.time_window.date_range() == (date(2025, 12, 1), date(2025, 12, 31))

    durable = parse_memory_query("我今年喜欢喝什么咖啡？", now=anchor)
    assert durable.is_attribute_query is True
    assert durable.time_window is None
