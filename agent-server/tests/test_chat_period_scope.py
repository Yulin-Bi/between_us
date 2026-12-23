"""Distinguish the dates of two subjects from the periods of a records query."""

from datetime import date

import pytest

from app.agents.chat_filters import comparison_periods
from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, plan_access
from app.agents.chat_search import record_query


TODAY = date(2027, 1, 5)
YEARS = {("2026-01-01", "2026-12-31"), ("2027-01-01", "2027-12-31")}


@pytest.mark.parametrize("message,subject", [
    ("去年的旧单据和今年的新单据分别用哪个抬头？", "单据"),
    ("我想给上月海报和本月邀请函各自配一句介绍，怎么写？", "海报"),
    ("昨天和今天的两款咖啡，比较起来哪款更适合我？", "咖啡"),
    ("对比去年的读书会和今年的展览，哪个主题更适合我们？", "读书会"),
    ("去年想看的电影和今年的剧分别怎么称呼？", "电影"),
])
def test_dated_subjects_allow_an_optional_topic_search(message, subject):
    assert not plan_access(message).required
    assert comparison_periods(message, TODAY) == set()
    query = record_query(MEMOS, message, TODAY, 8, {"topic": subject}, None, None)
    assert query.related == (subject,) and query.filters == {}


@pytest.mark.parametrize("message,tool", [
    ("去年和今年的随记分别有哪些？", MEMOS),
    ("对比去年和今年的心情记录。", EMOTIONS),
    ("去年和今年的小约定各有多少条？", AGREEMENTS),
    ("分别查去年和今年的。", MEMOS),
    ("去年和今年的笔记分别写了什么？", MEMOS),
    ("去年和今年分别有几天疲倦？", EMOTIONS),
    ("去年和今年分别记了什么？", MEMOS),
    ("仅限去年和今年，分别帮我梳理。", MEMOS),
    ("只针对去年和今年，分别给我一份。", MEMOS),
])
def test_period_comparisons_stay_bounded(message, tool):
    assert comparison_periods(message, TODAY) == YEARS
    for args in ({}, {"start_date": "2026-01-01", "end_date": "2027-12-31"}):
        with pytest.raises(ValueError, match="INVALID_SEARCH_DATE"):
            record_query(tool, message, TODAY, 8, args, None, None)
    for start, end in YEARS:
        interval = {"start_date": start, "end_date": end}
        query = record_query(tool, message, TODAY, 8, interval, None, None)
        assert interval.items() <= query.filters.items()


def test_quoted_dates_do_not_replace_an_explicit_filter_or_override_refusal():
    message = "只查昨天的备忘，关键词是“去年和今年分别统计”。"
    assert comparison_periods(message, TODAY) == set()
    query = record_query(MEMOS, message, TODAY, 8, {"topic": "其他"}, "memo", None)
    assert not query.related
    assert query.filters == dict(kind="memo", q="去年和今年分别统计",
                                 start_date="2027-01-04", end_date="2027-01-04")
    assert MEMOS in plan_access("别查备忘，去年和今年的单据分别用哪个抬头？").blocked
