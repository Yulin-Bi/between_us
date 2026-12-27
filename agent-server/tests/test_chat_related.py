"""The model may ask for related evidence via keywords array (or legacy topic). Filters and bounds still apply."""

from datetime import date

import pytest

from app.agents.chat_context import ToolBudget
from app.agents.chat_reads import EMOTIONS, MEMOS
from app.agents.chat_search import ToolSequence, record_page, record_query
from app.agents.chat_sources import record_trace

TODAY = date(2026, 7, 6)


def request_page(message="麻烦看看当时怎么说的", *, source=MEMOS, kind=None, resume=None, **fields):
    return record_query(source, message, TODAY, 15, fields, kind, resume)


def test_keywords_scope_and_candidate_format():
    query = request_page(kind="memo", keywords=[" 旅店 ", "酒店", "旅店"])
    assert query.related == ("旅店", "酒店")
    assert "旅店" not in repr(query)
    assert query.limit == 12
    assert query.source == "personal_items_memo"
    payload = dict(mode="list", page=1, limit=12, has_more=False, rows=[
        {"id": "hidden", "kind": "memo", "content": "旅店周末有早餐", "revision": 6},
        {"kind": "todo", "content": "错误类别"},
    ])
    rows, meta = record_page(MEMOS, query, payload)
    assert rows == [{"kind": "memo", "content": "旅店周末有早餐"}]
    assert meta["order"] == "relevance"
    trace = record_trace(MEMOS, query, meta, {"items": rows})
    assert trace["keyword"] is True and trace["kind"] == "memo" and not trace["hasMore"]
    assert "旅店" not in str(trace)
    with pytest.raises(RuntimeError):
        record_page(MEMOS, query, {**payload, "has_more": True})


def test_keywords_with_status_and_date_filters_work_and_invalid_combos_reject():
    # Single keyword with date/status filters seamlessly becomes exact SQL q search.
    for extra in ({"page": 2}, {"status": "open"}, {"start_date": "2026-06-19"}, {"date_field": "due"}):
        q = request_page(keywords=["停车"], **extra)
        assert not q.related and q.filters["q"] == "停车"
        assert q.filters.items() >= extra.items()
    # Multi-keyword related search supports status & date filters on list page 1 and post-filters cleanly.
    q_filtered = request_page(keywords=["搬家", "租房"], status="open", start_date="2026-06-01")
    assert q_filtered.related == ("搬家", "租房")
    assert q_filtered.source == "personal_items_todo"
    assert q_filtered.filters["status"] == "open" and q_filtered.filters["start_date"] == "2026-06-01"
    payload = dict(mode="list", page=1, limit=12, has_more=False, rows=[
        {"kind": "todo", "content": "联系搬家公司", "created_at": "2026-06-10T10:00:00+08:00", "completed_at": None},
        {"kind": "todo", "content": "已签租房合同", "created_at": "2026-06-12T10:00:00+08:00", "completed_at": "2026-06-13T09:00:00+08:00"},
        {"kind": "todo", "content": "旧搬家清单", "created_at": "2026-05-20T10:00:00+08:00", "completed_at": None},
    ])
    rows, meta = record_page(MEMOS, q_filtered, payload, today=TODAY)
    assert [r["content"] for r in rows] == ["联系搬家公司"]
    assert meta["order"] == "relevance"
    # Multi-keyword related search combined with q, count/days, or page > 1 raises a clear error.
    for bad in (
        {"keywords": ["旅行", "酒店"], "q": "自驾"},
        {"keywords": ["旅行", "酒店"], "mode": "count"},
        {"keywords": ["旅行", "酒店"], "mode": "days"},
        {"keywords": ["旅行", "酒店"], "page": 2},
    ):
        with pytest.raises(ValueError, match="INVALID_RELATED_SEARCH"):
            request_page(**bad)


def test_item_scope_prevents_conflicting_kind():
    assert request_page(keywords=["旅行"], kind="todo").source == "personal_items_todo"
    with pytest.raises(ValueError, match="INVALID_SEARCH_FILTER"):
        record_query(MEMOS, "出门带啥呢", TODAY, 6, {"keywords": ["钥匙"], "kind": "memo"}, "todo", None)


def test_short_keyword_uses_literal_or_other_indexable_clues():
    # Meaningful 1-char CJK keywords stay indexable in related search.
    query = request_page(keywords=["帆"])
    assert query.related == ("帆",) and not query.filters
    query = request_page(keywords=["帆", "风向", "帆船"])
    assert query.related == ("帆", "风向", "帆船") and not query.filters
    # 1-char non-CJK / stopword terms still fall back to literal q or are filtered out.
    ascii_only = request_page(keywords=["x"])
    assert ascii_only.filters == {"q": "x"} and not ascii_only.related
    mixed = request_page(keywords=["x", "风向", "帆船"])
    assert mixed.related == ("风向", "帆船") and not mixed.filters


@pytest.mark.parametrize("value", ["   ", "ab||cd", "x" * 33, ["a", "b", "c", "d", "e", "f"], "%%", 23])
def test_keywords_bounds(value):
    with pytest.raises(ValueError):
        request_page(keywords=value)
    with pytest.raises(ValueError):
        request_page(source=EMOTIONS, keywords=["亮点"])


def test_sequence_and_followup_do_not_advance_a_relevance_result():
    first = request_page(keywords=["展会", "会场"])
    sequence = ToolSequence()
    assert sequence.reserve_read(MEMOS, first)
    assert sequence.reserve_read(MEMOS, request_page(keywords=["剧院"]))
    assert not sequence.reserve_read(MEMOS, request_page(keywords=["会场", "展会"]))
    sequence.remember(MEMOS, first, {"items": [{}] * first.limit, "has_more": False})
    with pytest.raises(ValueError):
        sequence.next_page(MEMOS, 2, "下一页", TODAY)
    prior = {"tool": MEMOS, "has_more": True, "limit": 5, "filters": {"q": "出行", "page": 2}}
    continued = request_page("下一页", keywords=["新条件"], resume=prior)
    assert continued.filters == prior["filters"] and not continued.related


def test_each_long_record_preserves_its_own_match_and_the_correction():
    terms = ("寄件单", "快递凭证")
    rows = [{"kind": "memo", "content": "早期内容" * 450 + terms[i % 2] + "中间部分" * 450 + "最后改到服务台"}
            for i in range(8)]
    page = ToolBudget().page("items", rows, {}, keyword=terms)
    assert page["truncated"] and len(page["items"]) == 8
    for i, row in enumerate(page["items"]):
        assert terms[i % 2] in row["content"] and "服务台" in row["content"]
