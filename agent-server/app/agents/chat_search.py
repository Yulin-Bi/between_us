"""Validate chat record filters and format a page for the model, without source IDs."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.agents.chat_filters import comparison_periods, infer_filters
from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL

BEIJING = timezone(timedelta(hours=8))
SOURCES = {
    MEMOS: ("personal_items", "items", 15),
    EMOTIONS: ("private_notes", "notes", 12),
    AGREEMENTS: ("lightweight_agreements", "agreements", 15),
}
_FIELDS = {
    MEMOS: ("kind", "content", "created_at", "due_at", "completed_at"),
    EMOTIONS: ("content", "mood", "created_at"),
    AGREEMENTS: ("title", "status", "created_at"),
}
_FILTERS = {
    MEMOS: {"kind", "status", "date_field"},
    EMOTIONS: {"mood"},
    AGREEMENTS: {"status"},
}
_COMMON = {"q", "start_date", "end_date", "mode", "page"}

MAX_ACTIONS = 4
FOLLOW_UP_RULES = (
    "追问省略了条件时，沿用获准前文中仍适用的条件，只替换用户更正的部分。只改日期时保留所问状态和日期口径。"
    "指代有歧义时分开说明或问清，换话题就放下前题。要求保留原话时逐字摘取指定版本。"
    "对话历史不包含上轮查询的原始结果。新线索可能改变之前的判断，"
    "缺少依据时可在本轮允许的范围内重新核对，别凭转述猜细节。"
)
SEARCH_RULES = """
只在用户给定的范围内查。q 是连续字面匹配。可用名称中稳定的短词。若用户没指定字面条件，动作、类别、属性容易漏掉同一对象的其他记录。
回顾最近几件事时可留空 q 看一小页。用户没限定时段，别把自选日期当成全部。空结果只代表该条件未命中。确认整类为空且没限定格式时可给起步建议。
日期按北京时间 YYYY-MM-DD，start_date 和 end_date 含首尾，默认创建日。对比多个时期时分别传入各段起止日。区分当日到期和此前已逾期，推算未来状态要说明仍未完成的前提。
条数用 mode=count，去重天数用 mode=days。按口径报告 total，含零值。page_counts 的 total、done、open 仅是本页待办总数、已完成、未完成数。
明细用 mode=list，按创建时间从新到旧。page 从 1 开始，limit 是每页条数，尽量按用户要的数量取。只展示所需条数，不提前列下一条。日期和内容逐条对应，截断处标明节选。
查找更早的内容时，以已展示的记录为界核对，避免跳过或重复。确需下一页且还有结果时，沿用原条件和每页条数。达到用户所限条数、只要一页或已找到答案时就停。"""


@dataclass(frozen=True)
class RecordQuery:
    source: str
    limit: int
    filters: dict[str, Any]
    # Hint provenance only. Never sent to the RPC or used as a search key.
    user_keyword: bool = field(default=False, compare=False, repr=False)
    # Model-supplied search expansions stay out of public traces and page filters.
    related: tuple[str, ...] = field(default=(), repr=False)
    scoped_list: bool = field(default=False, compare=False, repr=False)
    resumed: bool = field(default=False, compare=False, repr=False)


def _topic_terms(value: str) -> tuple[str, ...]:
    if not isinstance(value, str) or len(value) > 200 or "\x00" in value:
        raise ValueError("INVALID_RELATED_SEARCH")
    parts = [word.strip().lower() for word in value.split("|")]
    if not 1 <= len(parts) <= 5 or not all(
        1 <= len(word) <= 32 and any(ch.isalnum() for ch in word) for word in parts
    ):
        raise ValueError("INVALID_RELATED_SEARCH")
    return tuple(dict.fromkeys(parts))


def record_hint(tool: str, query: RecordQuery, rows: list[dict[str, Any]]) -> str:
    """Give the model context for the page it chose, without changing the search."""
    filters = query.filters
    if filters.get("mode", "list") != "list":
        return ""
    hints = []
    if query.scoped_list:
        hints.append("已按指定条件返回普通列表，没有按主题过滤。请在本页辨认相关项，不确定时可继续查。")
    if query.related:
        if not rows:
            return "关联检索未命中。若仅知道类别，近期原文中可能只有具体名称，可留空 topic 和 q 浏览一小页。"
        if len(rows) == 1:
            hints.append("只找到一条不代表对象唯一。若查的是推测的名称或属性，可用 q 查用户原话中的短名称，或向用户确认。")
        hints.append("仅为相关候选，按相关性返回，不代表全部或时间顺序。"
                     "不同对象也会有相同片段。核对编号、主体和日期再关联，缺少证据的属性保留未知。")
    if len(rows) > 1:
        hints.append("本页供筛选。用户要列几项就只答几项，剩下的别预告或举例。")
    if tool == AGREEMENTS and any(row.get("status") == "open" for row in rows):
        hints.append("open 是已有约定尚未双方完成，不能据此判断哪一方做了。")
    hints.append(_filter_hint(tool, query, rows))
    return "".join(hints)


def _filter_hint(tool: str, query: RecordQuery, rows: list[dict[str, Any]]) -> str:
    filters = query.filters
    if tool == MEMOS and any(row.get("due_at") for row in rows):
        return "due_at 是待办截止时间。活动的开始、结束和时长只取正文明确写明的部分。"
    if filters.get("page", 1) > 1:
        return ""
    if filters.get("q"):
        if query.user_keyword:
            return ("仅按指定的字面范围核对补充或更正。" if rows else
                    "指定的字面条件未命中，不扩大范围。")
        if not rows:
            field = "q 只搜正文，不含情绪标签。可用 mood 核对标签。" if tool == EMOTIONS else ""
            return field + "字面未命中。保留用户限定，自选词可留空。若资料类型不对，可以换个来源，不要来回试同类词。"
        return "只匹配 q 整串。动作、类别或属性可能换了说法。若线索不全，可只用对象名的稳定片段核对补充或更正。"
    if tool == EMOTIONS and rows:
        return "结合标签和正文判断，排除否定和无关项。按天比较时各主题分开列日期，同日多条只代表一天，按去重后的天数比较。自选时段之外的情况未知。"
    if len(rows) > 1:
        return "仅合并能确定属于同一事件的记录。对象有歧义时先区分。"
    return ""


class ToolSequence:
    """One request only. Reserve before awaiting a tool so duplicates cannot race."""

    def __init__(self):
        self.seen: set[tuple] = set()
        self.pages: dict[str, tuple[RecordQuery, bool]] = {}
        self.stop = False
        self.answer_only = False
        self.read_failed = False

    def reserve(self, *key: Any) -> bool:
        if len(self.seen) >= MAX_ACTIONS:
            self.stop = True
            return False
        if key in self.seen:
            # Deduplicate one read, not the rest of the turn. Attempts still
            # consume model iterations and every distinct action uses a slot.
            if key[0] != RECALL and key[0] not in SOURCES:
                self.stop = True
            return False
        self.seen.add(key)
        return True

    def reserve_read(self, tool: str, query: RecordQuery) -> bool:
        # Changing the page size cannot turn a repeat into another page.
        if query.related:
            return self.reserve(tool, query.source, "related", tuple(sorted(query.related)))
        f = dict(query.filters)
        if f.get("mode") == "list":
            f.pop("mode")
        if f.get("date_field") == "created":
            f.pop("date_field")
        if f.get("page") == 1:
            f.pop("page")
        if "q" in f:
            f["q"] = f["q"].lower()  # same literal search as the RPC
        if query.source.startswith("personal_items_"):
            f.pop("kind", None)
        return self.reserve(tool, query.source, tuple(sorted(f.items())))

    def remember(self, tool: str, query: RecordQuery, result: dict) -> None:
        # A standalone “next page” turn authorizes exactly one saved page.
        if query.resumed or "error" in result:
            self.stop = True
        elif query.filters.get("mode", "list") == "list":
            # The legacy unfiltered RPC returns only rows. A full legacy
            # page may have older matches, so allow a single next-page probe.
            full = len(result.get(SOURCES[tool][1], [])) == query.limit
            self.pages[tool] = query, result.get("has_more", full)

    def next_page(self, tool: str, page: int, message: str, today: date) -> RecordQuery:
        previous, more = self.pages[tool]
        hints = infer_filters(message, tool, today)
        if (not more or "page" in hints or ("limit" in hints and "每页" not in message)
                or type(page) is not int or page != previous.filters.get("page", 1) + 1 or page > 10000):
            raise ValueError("INVALID_CONTINUATION")
        return replace(previous, filters={**previous.filters, "page": page})


def record_query(
    tool: str, message: str, today: date, limit: int, model: dict[str, Any],
    item_kind: str | None, resume: dict[str, Any] | None,
) -> RecordQuery:
    source, _, maximum = SOURCES[tool]
    user_keyword = False
    topic = None
    if resume is not None:
        # Only the server's validated preceding snapshot can advance its page.
        if (resume.get("tool") != tool or resume.get("has_more") is not True
                or not isinstance(resume.get("filters"), dict)):
            raise ValueError("INVALID_SEARCH_RESUME")
        filters = {k: v for k, v in resume["filters"].items() if v not in ("", None)}
        limit = resume.get("limit")
        if (filters.get("mode", "list") != "list" or type(filters.get("page")) is not int
                or filters["page"] < 2):
            raise ValueError("INVALID_SEARCH_RESUME")
    else:
        filters = {k: v for k, v in model.items() if v not in ("", None)}
        if tool == MEMOS:
            topic = filters.pop("topic", None)
        if filters.get("page") == 1:
            filters.pop("page")
        if filters.get("mode") == "list":
            filters.pop("mode")
        if filters.get("date_field") == "created":
            filters.pop("date_field")
        hints = infer_filters(message, tool, today)
        user_keyword = bool(hints.get("q"))
        if not ({"start_date", "end_date"} & hints.keys()):
            periods = comparison_periods(message, today)
            if periods:
                interval = filters.get("start_date"), filters.get("end_date")
                if not all(isinstance(d, str) for d in interval) or interval not in periods:
                    raise ValueError("INVALID_SEARCH_DATE")
                hints.update(start_date=interval[0], end_date=interval[1])
                if tool == MEMOS and hints.get("kind") == "todo":
                    if any(word in message for word in ("创建", "新建", "添加", "新增")):
                        hints["date_field"] = "created"
                    elif any(word in message for word in ("到期", "截止", "需要完成")):
                        hints["date_field"] = "due"
                    elif hints.get("status") == "done":
                        hints["date_field"] = "completed"
        limit = hints.pop("limit", limit)
        if hints:
            # Never add a guessed second date boundary, or filter the body
            # again by the label/status being counted.
            preserve_literal = (
                not {"mood", "status"} & hints.keys() and hints.get("mode", "list") == "list"
                and isinstance(filters.get("q"), str) and filters["q"] in message
            )
            filters = {"q": filters["q"]} if preserve_literal else {}
        filters.update(hints)

    if type(limit) is not int or filters.keys() - (_COMMON | _FILTERS[tool]):
        raise ValueError("INVALID_SEARCH_FILTER")
    limit = min(maximum, max(1, limit))
    if tool == MEMOS and item_kind:
        source += "_" + item_kind
        if "kind" in filters or resume is not None:
            filters["kind"] = item_kind
    for field, max_length in (("mood", 48), ("q", 200)):
        if field in filters:
            value = filters[field]
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= max_length or "\x00" in value:
                raise ValueError("INVALID_SEARCH_FILTER")
            filters[field] = value.strip()
    for field in ("start_date", "end_date"):
        if field in filters:
            value = filters[field]
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError("INVALID_SEARCH_DATE")
    if filters.get("start_date", "") > filters.get("end_date", "9999-12-31"):
        raise ValueError("INVALID_SEARCH_DATE")
    mode, page = filters.get("mode", "list"), filters.get("page", 1)
    if (mode not in ("list", "count", "days") or type(page) is not int
            or not 1 <= page <= 10000 or (mode != "list" and page != 1)):
        raise ValueError("INVALID_SEARCH_PAGE")
    status = filters.get("status")
    date_field = filters.get("date_field", "created")
    if (status not in (None, "open", "done", "overdue") or date_field not in ("created", "due", "completed")
            or (status == "overdue" and tool != MEMOS)
            or (date_field == "completed" and status in ("open", "overdue"))):
        raise ValueError("INVALID_SEARCH_FILTER")
    if tool == MEMOS:
        kind = item_kind or filters.get("kind")
        if kind not in (None, "memo", "todo") or (kind == "memo" and (status or date_field != "created")):
            raise ValueError("INVALID_SEARCH_FILTER")
        if status or date_field != "created":
            filters["kind"] = "todo"
        # A literal keyword or statistic always wins. Never turn a bounded
        # date/status request into a search of the entire account.
        if topic is not None and mode == "list" and "q" not in filters:
            if filters.keys() - {"kind"}:
                return RecordQuery(source, limit, filters, scoped_list=True)
            parts = _topic_terms(topic)
            # A one-character headword explicitly supplied by the model
            # and the user is a literal clue, not an indexable bigram.
            # Do not silently replace it with a narrower guessed name.
            literal_head = len(parts[0]) == 1 and parts[0] in message.lower()
            terms = tuple(word for word in parts if len(word) >= 2)
            if terms and not literal_head:
                scoped = "personal_items_" + kind if kind else source
                return RecordQuery(scoped, min(limit, 12), filters, related=terms)
            filters["q"] = topic.split("|", 1)[0].strip()
    return RecordQuery(source, limit, filters, user_keyword=user_keyword, resumed=resume is not None)


def _local(value: Any) -> Any:
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is not None:
                return stamp.astimezone(BEIJING).isoformat(timespec="seconds")
        except ValueError:
            pass
    return value


def record_page(
    tool: str, query: RecordQuery, payload: Any, *, today: date | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    filters = query.filters
    mode = filters.get("mode", "list")
    meta: dict[str, Any] = {}
    if filters or query.related:
        page = filters.get("page", 1)
        if (not isinstance(payload, dict) or payload.get("mode") != mode
                or payload.get("page") != page or payload.get("limit") != query.limit
                or not isinstance(payload.get("has_more"), bool)):
            raise RuntimeError("Invalid chat search response")
        if query.related and payload["has_more"]:
            raise RuntimeError("Invalid related search response")
        rows = payload.get("rows")
        meta = {"mode": mode, "filters": {k: v for k, v in filters.items() if k not in ("mode", "page")}}
        if mode == "list":
            meta.update(page=page, limit=query.limit, has_more=payload["has_more"])
        else:
            total = payload.get("total")
            if type(total) is not int or total < 0 or rows != [] or payload["has_more"]:
                raise RuntimeError("Invalid chat statistic")
            meta.update(total=total, unit="北京时间去重天数" if mode == "days" else "条")
        if filters.get("mood") == "distress":
            meta["scope"] = "仅统计疲倦、哭泣、纠结、生气、愤怒、CPU烧了、做错事七个情绪标签"
        elif filters.get("mood"):
            meta["scope"] = "按情绪标签筛选"
        if tool == AGREEMENTS and ("start_date" in filters or "end_date" in filters):
            meta["scope"] = "按创建日期筛选，完成代表目前双方已完成，未记录完成时间。回答时必须说明此范围。"
        if filters.get("date_field") == "due" and filters.get("status") == "open":
            same_day = today and filters.get("start_date") == filters.get("end_date") == today.isoformat()
            meta["scope"] = "今天到期且未完成" if same_day else "未完成，按截止日期筛选（含首尾）"
        if filters.get("status") == "overdue":
            meta["scope"] = "未完成且截止日在北京今天之前的待办"
    else:
        rows = payload
        if isinstance(rows, list) and len(rows) == query.limit:
            meta["limit"] = query.limit
            meta["scope"] = "最近一页，可能还有更早记录"
    if not isinstance(rows, list) or len(rows) > query.limit or any(not isinstance(r, dict) for r in rows):
        raise RuntimeError("Invalid chat page")
    kind = query.source.removeprefix("personal_items_") if query.source.startswith("personal_items_") else filters.get("kind")
    if kind:
        rows = [r for r in rows if r.get("kind") == kind]
        if filters or query.related:
            meta["filters"]["kind"] = kind
    if rows and all(r.get("kind") == "todo" for r in rows):
        done = sum(bool(r.get("completed_at")) for r in rows)
        meta["page_counts"] = {"total": len(rows), "done": done, "open": len(rows) - done}
    # Never relay source IDs, revisions, continuation state or extra fields.
    return [
        {k: _local(r[k]) if k.endswith("_at") else r[k] for k in _FIELDS[tool] if k in r}
        for r in rows
    ], meta
