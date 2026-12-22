"""Positive and negative controls for the assistant and neutral mediator."""
from datetime import date

import pytest

from app.agents.brief_alignment import _issue
from app.agents.chat_reads import MEMOS
from app.agents.chat_search import record_query
from app.agents.neutral_mediator import _boundaries, _grounding_issue, _numbers

TODAY = date(2026, 12, 22)


@pytest.mark.parametrize("message,status,field", [
    ("今天到期未完成的待办有几条？", "open", "due"),
    ("查今天需要完成的待办有几条？", "open", "due"),
    ("今天完成的待办有几条？", "done", "completed"),
    ("今天创建的待办有几条？", None, "created"),
    ("统计逾期未完成的待办有几条？", "overdue", "created"),
])
def test_date_and_status(message, status, field):
    result = record_query(MEMOS, message, TODAY, 8, {"status": "done"}, "todo", None)
    assert result.filters.get("status") == status
    assert result.filters.get("date_field", "created") == field


@pytest.mark.parametrize("start,end,valid", [
    ("2026-12-21", "2026-12-21", True),
    ("2026-12-22", "2026-12-22", True),
    ("2026-12-21", "2026-12-22", False),
    ("2026-12-20", "2026-12-20", False),
    ("2026-12-21", None, False),
])
def test_comparisons_require_a_complete_named_period(start, end, valid):
    def run():
        return record_query(MEMOS, "分别统计今天和昨天创建的待办各有多少条？", TODAY,
                            8, {"start_date": start, "end_date": end}, "todo", None)
    if valid:
        assert run().filters["start_date"] == start
    else:
        with pytest.raises(ValueError, match="INVALID_SEARCH_DATE"):
            run()


@pytest.mark.parametrize("source,proposal,allowed", [
    ("先别联系我。", "不必打电话也可以发消息确认近况。", False),
    ("先别联系我。", "可以留一段安静的时间，不主动发消息。", True),
    ("我不想出门。", "不必着急去公园。可以先各自休息。", True),
    ("我不想出门。", "不安排出门，但是去公园散步。", False),
    ("我不想打电话。", "可以发消息确认时间。", True),
    ("我希望不晚于晚上8点出发。", "可以在晚上8点之后再出发。", False),
    ("我希望不早于晚上8点出发。", "可以在晚上8点之前出发。", False),
    ("最晚晚上8点出发。", "可以在晚上8点之前出发。", True),
    ("总预算不超过120元且外出最多30分钟。", "合计不超过120元。", False),
    ("总预算不超过120元且外出最多30分钟。", "合计不超过120元，外出最多30分钟。", True),
    ("我还没想好要不要搬家。", "既然大家都赞成搬家，可以联系房东。", False),
])
def test_keep_constraints_without_rejecting_safe_options(source, proposal, allowed):
    issue = _grounding_issue(_numbers(source), proposal, _boundaries(source))
    assert (not issue) == allowed, issue


def test_draft_does_not_trade_a_refusal_for_blame_or_acceptance():
    assert _issue("我不能再拖，我接受涨租。", "我不能接受涨租。")
    assert _issue("我希望先休息，因为你最近情绪失控。", "我希望先休息。")
    assert not _issue("我不能接受涨租。", "我不能接受涨租。")
