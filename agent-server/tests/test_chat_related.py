"""The model may ask for related evidence. Filters, leases and chronology still apply."""

from datetime import date

import pytest

from app.agents.chat_context import ToolBudget
from app.agents.chat_reads import EMOTIONS, MEMOS
from app.agents.chat_search import ToolSequence, record_hint, record_page, record_query
from app.agents.chat_sources import record_trace

TODAY = date(2026, 7, 6)


def request_page(message="麻烦看看当时怎么说的", *, source=MEMOS, kind=None, resume=None, **fields):
    return record_query(source, message, TODAY, 15, fields, kind, resume)


def test_topic_scope_and_candidate_format():
    query = request_page(topic=" 旅店 |酒店|旅店 ", kind="memo")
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
    assert "相关候选" in record_hint(MEMOS, query, rows)
    trace = record_trace(MEMOS, query, meta, {"items": rows})
    assert trace["keyword"] is True and trace["kind"] == "memo" and not trace["hasMore"]
    assert "旅店" not in str(trace)
    with pytest.raises(RuntimeError):
        record_page(MEMOS, query, {**payload, "has_more": True})


def test_exact_keyword_and_statistics_cannot_turn_into_related_search():
    query = request_page("只查随记中含“书架”的记录", topic="柜子")
    assert not query.related and query.filters["q"] == "书架"
    assert not request_page(topic="旅行", q="自驾").related
    assert not request_page(topic="旅行", mode="count").related
    assert not request_page(topic="旅行", mode="days").related
    assert request_page(topic="旅行", kind="todo").source == "personal_items_todo"
    constrained = record_query(MEMOS, "出门带啥呢", TODAY, 6, {"topic": "钥匙", "kind": "memo"}, "todo", None)
    assert constrained.source == "personal_items_todo" and constrained.filters["kind"] == "todo"


@pytest.mark.parametrize("fields", [
    {"page": 2}, {"status": "open"}, {"start_date": "2026-06-19"}, {"date_field": "due"},
])
def test_topic_never_drops_date_page_or_status(fields):
    query = request_page(topic="停车", **fields)
    assert not query.related and query.scoped_list
    assert query.filters.items() >= fields.items()
    assert "没有按主题过滤" in record_hint(MEMOS, query, [])


def test_short_topic_uses_literal_or_other_indexable_clues():
    query = request_page(topic="帆")
    assert query.filters == {"q": "帆"} and not query.related
    query = request_page("那张帆换好了没", topic="帆|船帆|风帆")
    assert query.filters == {"q": "帆"} and not query.related
    query = request_page(topic="帆|风向|帆船")
    assert query.related == ("风向", "帆船") and not query.filters


@pytest.mark.parametrize("value", ["   ", "ab||cd", "x"*33, "旅行|酒店|收据|交通|行程|日期", "%%", 23])
def test_topic_bounds(value):
    with pytest.raises(ValueError):
        request_page(topic=value)
    with pytest.raises(ValueError):
        request_page(source=EMOTIONS, topic="亮点")


def test_sequence_and_followup_do_not_advance_a_relevance_result():
    first = request_page(topic="展会|会场")
    sequence = ToolSequence()
    assert sequence.reserve_read(MEMOS, first)
    assert sequence.reserve_read(MEMOS, request_page(topic="剧院"))
    assert not sequence.reserve_read(MEMOS, request_page(topic="会场|展会"))
    sequence.remember(MEMOS, first, {"items": [{}] * first.limit, "has_more": False})
    with pytest.raises(ValueError):
        sequence.next_page(MEMOS, 2, "下一页", TODAY)
    prior = {"tool": MEMOS, "has_more": True, "limit": 5, "filters": {"q": "出行", "page": 2}}
    continued = request_page("下一页", topic="新条件", resume=prior)
    assert continued.filters == prior["filters"] and not continued.related


def test_each_long_record_preserves_its_own_match_and_the_correction():
    terms = ("寄件单", "快递凭证")
    rows = [{"kind": "memo", "content": "早期内容" * 450 + terms[i % 2] + "中间部分" * 450 + "最后改到服务台"}
            for i in range(8)]
    page = ToolBudget().page("items", rows, {}, keyword=terms)
    assert page["truncated"] and len(page["items"]) == 8
    for i, row in enumerate(page["items"]):
        assert terms[i % 2] in row["content"] and "服务台" in row["content"]
