"""Check evidence guidance without any provider, database or mandatory tool path."""

from copy import deepcopy
from datetime import date

import pytest

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS
from app.agents.chat_search import RecordQuery, record_hint, record_query

TODAY = date(2026, 8, 5)


def page_hint(tool, message, args, rows):
    query = record_query(tool, message, TODAY, 6, args, None, None)
    before = deepcopy((query, rows))
    hint = record_hint(tool, query, rows)
    assert (query, rows) == before
    return hint


@pytest.mark.parametrize("tool,message", [
    (MEMOS, "只查随记中含“灯泡”的记录"),
    (AGREEMENTS, "找一下含“白色”的约定"),
])
def test_literal_given_by_user_is_not_an_invitation_to_widen(tool, message):
    for rows in ([], [{"content": "壹号合成数据"}]):
        hint = page_hint(tool, message, {"q": "别的词"}, rows)
        assert "指定" in hint and "留空" not in hint and "壹号" not in hint


@pytest.mark.parametrize("options", [{"mode": "count"}, {"mode": "days"}, {"page": 2}])
def test_counts_and_continuations_do_not_suggest_changing_filters(options):
    query = RecordQuery("personal_items", 5, {"q": "外卖", **options})
    assert not record_hint(MEMOS, query, [])


def test_due_dates_keep_their_meaning_across_pages():
    query = RecordQuery("personal_items_todo", 8, {"page": 2})
    hint = record_hint(MEMOS, query, [{"due_at": "2026-08-07"}])
    assert "截止时间" in hint and "留空" not in hint


def test_keyword_origin_is_local_and_does_not_reparse_the_message(monkeypatch):
    from app.agents import chat_search

    query = record_query(MEMOS, "只查随记中含“灯泡”的记录", TODAY, 5, {"q": "颜色"}, None, None)
    assert query.user_keyword and query.filters == {"q": "灯泡", "kind": "memo"}
    assert "user_keyword" not in repr(query)
    monkeypatch.setattr(chat_search, "infer_filters", lambda *args: pytest.fail("duplicate parsing"))
    assert "指定" in record_hint(MEMOS, query, [])


def test_agreement_results_explain_open_status_without_answer_instructions():
    rows = [{"title": str(i), "status": "open"} for i in range(5)]
    hint = page_hint(AGREEMENTS, "最近定下来的三件事呢？", {}, rows)
    assert hint == "open 表示尚未双方完成。"
    assert len(rows) == 5
    assert not page_hint(AGREEMENTS, "约好了什么？", {}, [{"status": "done"}])
