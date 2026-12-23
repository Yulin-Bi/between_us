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


@pytest.mark.parametrize("kw_arg", [{"keywords": [" 旅店 ", "酒店", "旅店"]}, {"topic": " 旅店 |酒店|旅店 "}])
def test_keywords_scope_and_candidate_format(kw_arg):
    query = request_page(kind="memo", **kw_arg)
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


def test_single_keyword_with_filters_falls_back_to_q_and_multi_keyword_rejects_cleanly():
    # Single keyword with date/status filters seamlessly becomes literal q instead of being silently dropped.
    for extra in ({"page": 2}, {"status": "open"}, {"start_date": "2026-06-19"}, {"date_field": "due"}):
        q = request_page(keywords=["停车"], **extra)
        assert not q.related and q.filters["q"] == "停车"
        assert q.filters.items() >= extra.items()
    # Multi-keyword related search combined with q/count/dates raises a clear error rather than silently dropping keywords.
    for bad in (
        {"keywords": ["旅行", "酒店"], "q": "自驾"},
        {"keywords": ["旅行", "酒店"], "mode": "count"},
        {"keywords": ["旅行", "酒店"], "start_date": "2026-06-01"},
        {"keywords": ["旅行"], "topic": "旅行"},
    ):
        with pytest.raises(ValueError, match="INVALID_RELATED_SEARCH"):
            request_page(**bad)


def test_item_scope_prevents_conflicting_kind():
    assert request_page(keywords=["旅行"], kind="todo").source == "personal_items_todo"
    with pytest.raises(ValueError, match="INVALID_SEARCH_FILTER"):
        record_query(MEMOS, "出门带啥呢", TODAY, 6, {"keywords": ["钥匙"], "kind": "memo"}, "todo", None)


def test_short_keyword_uses_literal_or_other_indexable_clues():
    query = request_page(keywords=["帆"])
    assert query.filters == {"q": "帆"} and not query.related
    query = request_page(keywords=["帆", "风向", "帆船"])
    assert query.related == ("风向", "帆船") and not query.filters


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
