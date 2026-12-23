"""Check evidence guidance without any provider, database or mandatory tool path."""

from copy import deepcopy
from datetime import date

import pytest

from app.agents.chat_filters import requested_list_size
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


def test_self_chosen_word_may_miss_other_references_without_changing_scope():
    question = "换热水器那次后来付了多少？"
    hint = page_hint(MEMOS, question, {"q": "换热水器"}, [{"content": "换热水器要付上门费"}])
    assert "补充或更正" in hint and "上门费" not in hint
    missing = page_hint(MEMOS, question, {"q": "换热水器"}, [])
    assert "留空" in missing and "用户限定" in missing


def test_emotion_text_is_not_a_mood_filter_or_duration_evidence():
    question = "前阵子是不是老这样？"
    assert "mood" in page_hint(EMOTIONS, question, {"q": "开心"}, [])
    rows = [{"mood": "期待", "content": "签证下来了"}]
    hint = page_hint(EMOTIONS, question, {"start_date": "2026-08-01"}, rows)
    assert "同日" in hint and "自选时段" in hint
    assert "签证" not in hint


def test_unfiltered_records_support_comparison_not_a_forced_followup():
    records = [{"content": "客厅灯泡是暖白"}, {"content": "书房灯泡是日光色"}]
    hint = page_hint(MEMOS, "那盏灯是什么颜色？", {}, records)
    assert "对象" in hint and "补查" not in hint
    assert not page_hint(MEMOS, "那盏灯是什么颜色？", {}, records[:1])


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


def test_an_answer_can_be_shorter_than_the_evidence_page():
    rows = [{"title": str(i), "status": "open"} for i in range(5)]
    hint = page_hint(AGREEMENTS, "最近定下来的三件事呢？", {}, rows)
    assert "筛选" in hint and "已有约定" in hint
    assert len(rows) == 5
    assert "已有约定" not in page_hint(AGREEMENTS, "约好了什么？", {}, [{"status": "done"}])


@pytest.mark.parametrize("question,expected", [
    ("最近让我骄傲的三件事是什么？", 3),
    ("往前四条呢", 4),
    ("列出十二项", 12),
    ("最近两个月哪天最忙", None),
    ("最近那两件大衣都洗了吗", None),
    ("只看两条新闻和三条评论", None),
    ("最近有没有写过‘往前五条’", None),
])
def test_display_size_is_advisory_only(question, expected):
    assert requested_list_size(question) == expected
    if expected == 3:
        page = record_query(MEMOS, question, TODAY, 9, {}, None, None)
        assert page.limit == 9 and "limit" not in page.filters
