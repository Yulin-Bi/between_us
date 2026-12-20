from types import SimpleNamespace

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL
from app.agents.chat_search import RecordQuery
from app.agents.chat_sources import memory_trace, public_traces, record_trace


def test_sources_omit_search_terms_user_text_and_internal_identifiers():
    q = RecordQuery("private_notes", 6, dict(q="private", mood="unlisted label", start_date="2026-11-01"))
    detail = record_trace(EMOTIONS, q, {"mode": "days"}, {"total": 13})
    assert detail == dict(mode="days", total=13, outcome="ok", keyword=True, dateField="created", startDate="2026-11-01")
    details = memory_trace({"memories": [
        dict(id="p", content="private", domain="personal_ltm"),
        dict(id="s", content="shared", domain="shared_fact"),
    ]})
    assert details == dict(mode="memory", outcome="ok", personalCount=1, sharedCount=1)
    calls = [dict(tool=EMOTIONS, count=0, q="private"), dict(tool=RECALL, count=2)]
    assert public_traces(SimpleNamespace(tool_calls=calls, source_details={0: detail, 1: details})) == [
        dict(tool=EMOTIONS, count=0, **detail), dict(tool=RECALL, count=2, **details),
    ]


def test_zero_and_truncation_have_distinct_meanings():
    q = RecordQuery("personal_items_todo", 5, dict(status="overdue"))
    assert record_trace(MEMOS, q, {"mode": "count"}, {"total": 0}) == dict(
        kind="todo", status="overdue", mode="count", total=0, outcome="empty",
    )
    assert record_trace(MEMOS, q, {"mode": "count"}, {"error": "unavailable"}) == dict(
        kind="todo", status="overdue", mode="count", outcome="budget",
    )
    dates = RecordQuery("lightweight_agreements", 2, {"end_date": "2026-11-30"})
    assert record_trace(AGREEMENTS, dates, dict(has_more=True, page=2), dict(
        agreements=[{"title": "text"}], truncated=True,
    )) == dict(mode="list", limit=2, page=2, truncated=True, hasMore=True, outcome="ok",
               dateField="created", endDate="2026-11-30")
