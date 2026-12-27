"""Validate model-supplied chat record filters and format pages cleanly without internal IDs."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL
from app.agents.chat_tool_schema import MOOD_ENUM
from app.memory.query_parser import parse_chinese_time_window

BEIJING = timezone(timedelta(hours=8))
SOURCES = {
    MEMOS: ("personal_items", "items", 15),
    EMOTIONS: ("private_notes", "notes", 12),
    AGREEMENTS: ("lightweight_agreements", "agreements", 15),
}
_FIELDS = {
    MEMOS: ("kind", "content", "created_at", "due_at", "completed_at"),
    EMOTIONS: ("content", "mood", "created_at"),
    AGREEMENTS: ("title", "status", "my_done", "partner_done", "progress", "created_at"),
}
_FILTERS = {
    MEMOS: {"kind", "status", "date_field"},
    EMOTIONS: {"mood"},
    AGREEMENTS: {"status"},
}
_COMMON = {"q", "start_date", "end_date", "mode", "page"}
_MOOD_SET = frozenset(MOOD_ENUM)
RELATED_PUSHDOWN_KEYS = ("p_status", "p_date_field", "p_start", "p_end")
_CJK_STOP_SINGLE = frozenset(
    "的了是在我你他她它有和与也都就不这那啊呢吧吗哦嗯个要会很把被给对从到为得地着过呀嘛啦么之其"
)


def _is_indexable_keyword(word: str) -> bool:
    """Allow >=2-char terms AND meaningful 1-char CJK nouns/verbs (e.g. 猫/狗/茶/药/车)."""
    if len(word) >= 2:
        return True
    return (
        len(word) == 1
        and "\u3400" <= word <= "\u9fff"
        and word not in _CJK_STOP_SINGLE
    )

MAX_ACTIONS = 6
FOLLOW_UP_RULES = (
    "续聊沿用仍有效的条件，换题时放下旧条件；指代不清就问。历史不含上轮查询原始结果，需要时可重新查询。"
)
SEARCH_RULES = (
    "日期按北京时间 YYYY-MM-DD（含首尾），默认按创建日；对比多个时期请分别查询。"
    "查具体物品、地点或事项时，优先用 keywords 同时传入 2–5 个常见同义词、别名或口语说法（如「充电宝」同时查「移动电源」）；若首查为空且未达操作上限，可换近义词或省去关键词查看近期记录后再作答。"
    "total 是完整范围统计值，page_counts 仅统计本页；列表按创建时间倒序。"
)


@dataclass(frozen=True)
class RecordQuery:
    source: str
    limit: int
    filters: dict[str, Any]
    # Model-supplied related search terms stay out of public traces and page filters.
    related: tuple[str, ...] = field(default=(), repr=False)
    resumed: bool = field(default=False, compare=False, repr=False)


def resolve_relative_date_range(
    text: str,
    today: date | None = None,
) -> tuple[str, str] | None:
    """Resolve Chinese relative/absolute time expressions into inclusive Beijing `YYYY-MM-DD` bounds.

    Pure helper for callers and diagnostics; never overwrites model-supplied SQL tool filters.
    """
    if not text or not text.strip():
        return None
    ref_day = today or datetime.now(BEIJING).date()
    ref_now = datetime(ref_day.year, ref_day.month, ref_day.day, 12, 0, tzinfo=BEIJING)
    window = parse_chinese_time_window(text, now=ref_now, respect_attribute_gate=True)
    if window is None:
        return None
    start_d, end_d = window.date_range()
    return start_d.isoformat(), end_d.isoformat()


def _normalize_keywords(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        if len(value) > 200 or "\x00" in value:
            raise ValueError("INVALID_RELATED_SEARCH")
        raw_parts = [word.strip() for word in value.split("|")]
    elif isinstance(value, list):
        if not 1 <= len(value) <= 5 or any(not isinstance(w, str) or "\x00" in w for w in value):
            raise ValueError("INVALID_RELATED_SEARCH")
        raw_parts = [word.strip() for word in value]
    else:
        raise ValueError("INVALID_RELATED_SEARCH")
    parts = [word.lower() for word in raw_parts]
    if not 1 <= len(parts) <= 5 or not all(
        1 <= len(word) <= 32 and any(ch.isalnum() for ch in word) for word in parts
    ):
        raise ValueError("INVALID_RELATED_SEARCH")
    return tuple(dict.fromkeys(parts))


class ToolSequence:
    """One request only. Reserve before awaiting a tool so duplicates cannot race."""

    def __init__(self):
        self.seen: set[tuple] = set()
        self.pages: dict[str, tuple[RecordQuery, bool]] = {}
        self._budget_limits: dict[tuple, int] = {}
        self.stop = False
        self.answer_only = False
        self.read_failed = False

    def reserve(self, *key: Any) -> bool:
        if len(self.seen) >= MAX_ACTIONS:
            self.stop = True
            return False
        if key in self.seen:
            if key[0] != RECALL and key[0] not in SOURCES:
                self.stop = True
            return False
        self.seen.add(key)
        return True

    @staticmethod
    def _read_key(tool: str, query: RecordQuery) -> tuple:
        f = dict(query.filters)
        if f.get("mode") == "list":
            f.pop("mode")
        if f.get("date_field") == "created":
            f.pop("date_field")
        if f.get("page") == 1:
            f.pop("page")
        if "q" in f:
            f["q"] = f["q"].lower()
        if query.source.startswith("personal_items_"):
            f.pop("kind", None)
        if query.related:
            return (tool, query.source, "related", tuple(sorted(query.related)), tuple(sorted(f.items())))
        return (tool, query.source, tuple(sorted(f.items())))

    def reserve_read(self, tool: str, query: RecordQuery) -> bool:
        key = self._read_key(tool, query)
        if key in self.seen and key in self._budget_limits and query.limit < self._budget_limits[key]:
            return self.reserve(*key, "narrow", query.limit)
        return self.reserve(*key)

    def remember(self, tool: str, query: RecordQuery, result: dict) -> None:
        if query.resumed:
            self.stop = True
        elif "error" in result:
            # Budget overflow returns a retryable error; let the model narrow scope or limit instead of locking stop.
            key = self._read_key(tool, query)
            prev = self._budget_limits.get(key)
            self._budget_limits[key] = query.limit if prev is None else min(prev, query.limit)
        elif query.filters.get("mode", "list") == "list" and not query.related:
            full = len(result.get(SOURCES[tool][1], [])) == query.limit
            self.pages[tool] = query, result.get("has_more", full)

    def next_page(self, tool: str, page: int, _message: str = "", _today: date | None = None) -> RecordQuery:
        if tool not in self.pages:
            raise ValueError("INVALID_CONTINUATION")
        previous, more = self.pages[tool]
        if (not more or type(page) is not int
                or page != previous.filters.get("page", 1) + 1 or page > 10000):
            raise ValueError("INVALID_CONTINUATION")
        return replace(previous, filters={**previous.filters, "page": page})


def record_query(
    tool: str, message: str, today: date, limit: int, model: dict[str, Any],
    item_kind: str | None, resume: dict[str, Any] | None,
) -> RecordQuery:
    """Validate structural bounds and authorized item scope without overwriting model intent."""
    source, _, maximum = SOURCES[tool]
    raw_keywords = None
    if resume is not None:
        if (resume.get("tool") != tool or resume.get("has_more") is not True
                or not isinstance(resume.get("filters"), dict)):
            raise ValueError("INVALID_SEARCH_RESUME")
        filters = {k: v for k, v in resume["filters"].items() if v not in ("", None)}
        limit = resume.get("limit")
        if (filters.get("mode", "list") != "list" or type(filters.get("page")) is not int
                or filters["page"] < 2):
            raise ValueError("INVALID_SEARCH_RESUME")
    else:
        filters = {k: v for k, v in model.items() if v not in ("", None, [])}
        if tool == MEMOS:
            raw_keywords = filters.pop("keywords", None)
        if filters.get("page") == 1:
            filters.pop("page")
        if filters.get("mode") == "list":
            filters.pop("mode")
        if filters.get("date_field") == "created":
            filters.pop("date_field")

    if type(limit) is not int or filters.keys() - (_COMMON | _FILTERS[tool]):
        raise ValueError("INVALID_SEARCH_FILTER")
    limit = min(maximum, max(1, limit))
    if tool == MEMOS and item_kind:
        source += "_" + item_kind
        if "kind" in filters and filters["kind"] != item_kind:
            raise ValueError("INVALID_SEARCH_FILTER")
        if "kind" in filters or resume is not None:
            filters["kind"] = item_kind
    for field_name, max_length in (("mood", 48), ("q", 200)):
        if field_name in filters:
            value = filters[field_name]
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= max_length or "\x00" in value:
                raise ValueError("INVALID_SEARCH_FILTER")
            cleaned = value.strip()
            if field_name == "mood" and cleaned not in _MOOD_SET:
                raise ValueError("INVALID_SEARCH_FILTER")
            filters[field_name] = cleaned
    for field_name in ("start_date", "end_date"):
        if field_name in filters:
            value = filters[field_name]
            if not isinstance(value, str):
                raise ValueError("INVALID_SEARCH_DATE")
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise ValueError("INVALID_SEARCH_DATE") from None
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
            kind = "todo"
        if raw_keywords is not None:
            parts = _normalize_keywords(raw_keywords)
            has_other_filters = bool(filters.keys() - {"kind"})
            if mode != "list" or page != 1 or "q" in filters:
                # Single keyword alongside count/days/pagination becomes literal q cleanly.
                if "q" not in filters and len(parts) == 1:
                    filters["q"] = parts[0]
                else:
                    raise ValueError("INVALID_RELATED_SEARCH")
            elif len(parts) == 1 and has_other_filters:
                # Single keyword with date/status filters uses exact full-table SQL q search.
                filters["q"] = parts[0]
            else:
                terms = tuple(word for word in parts if _is_indexable_keyword(word))
                if terms:
                    scoped = "personal_items_" + kind if kind else source
                    return RecordQuery(scoped, min(limit, 12), filters, related=terms)
                filters["q"] = parts[0]
    return RecordQuery(source, limit, filters, resumed=resume is not None)


def related_rpc_args(
    request_id: str,
    lease_token: str,
    query: RecordQuery,
) -> dict[str, Any]:
    """Build RPC arguments for `chat_related_items`, pushing down status & Beijing date bounds."""
    args: dict[str, Any] = {
        "p_request": request_id,
        "p_token": lease_token,
        "p_tool": query.source,
        "p_limit": query.limit,
        "p_terms": list(query.related),
    }
    status = query.filters.get("status")
    date_field = query.filters.get("date_field")
    start_date = query.filters.get("start_date")
    end_date = query.filters.get("end_date")
    if status or date_field or start_date or end_date:
        # The 9-arg PostgreSQL overload requires non-defaulted p_status to resolve unambiguously.
        args["p_status"] = status or "all"
    if date_field:
        args["p_date_field"] = date_field
    if start_date:
        args["p_start"] = f"{start_date}T00:00:00+08:00"
    if end_date:
        next_day = (date.fromisoformat(end_date) + timedelta(days=1)).isoformat()
        args["p_end"] = f"{next_day}T00:00:00+08:00"
    return args


def _row_day(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        if len(raw) == 10:
            return date.fromisoformat(raw)
        stamp = datetime.fromisoformat(raw)
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone(BEIJING)
        return stamp.date()
    except ValueError:
        return None


def _matches_related_filters(row: dict[str, Any], filters: dict[str, Any], today: date) -> bool:
    status = filters.get("status")
    if status == "open" and row.get("completed_at"):
        return False
    if status == "done" and not row.get("completed_at"):
        return False
    if status == "overdue":
        due_day = _row_day(row.get("due_at"))
        if row.get("completed_at") or due_day is None or due_day >= today:
            return False
    start_str, end_str = filters.get("start_date"), filters.get("end_date")
    date_field = filters.get("date_field", "created")
    if start_str or end_str or date_field != "created":
        field_key = {"created": "created_at", "due": "due_at", "completed": "completed_at"}[date_field]
        day = _row_day(row.get(field_key))
        if day is None:
            return False
        if start_str and day < date.fromisoformat(start_str):
            return False
        if end_str and day > date.fromisoformat(end_str):
            return False
    return True


def _local(value: Any) -> Any:
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is not None:
                return stamp.astimezone(BEIJING).isoformat(timespec="seconds")
        except ValueError:
            pass
    return value


def record_page_with_ids(
    tool: str, query: RecordQuery, payload: Any, *, today: date | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[str | None]]:
    """Return objective rows, factual metadata, and aligned internal row IDs (never relayed to model)."""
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
        if query.related:
            meta["order"] = "relevance"
        if mode == "list":
            meta.update(page=page, limit=query.limit, has_more=payload["has_more"])
        else:
            total = payload.get("total")
            if type(total) is not int or total < 0 or rows != [] or payload["has_more"]:
                raise RuntimeError("Invalid chat statistic")
            meta.update(total=total, unit="北京时间去重天数" if mode == "days" else "条")
        if tool == AGREEMENTS and ("start_date" in filters or "end_date" in filters):
            meta["date_field"] = "created"
    else:
        rows = payload
        if isinstance(rows, list) and len(rows) == query.limit:
            meta["limit"] = query.limit
    if not isinstance(rows, list) or len(rows) > query.limit or any(not isinstance(r, dict) for r in rows):
        raise RuntimeError("Invalid chat page")
    kind = query.source.removeprefix("personal_items_") if query.source.startswith("personal_items_") else filters.get("kind")
    if kind:
        rows = [r for r in rows if r.get("kind") == kind]
        if filters or query.related:
            meta["filters"]["kind"] = kind
    if query.related and (filters.keys() - {"kind"}):
        ref_today = today or datetime.now(BEIJING).date()
        rows = [r for r in rows if _matches_related_filters(r, filters, ref_today)]
    if rows and all(r.get("kind") == "todo" for r in rows):
        done = sum(bool(r.get("completed_at")) for r in rows)
        meta["page_counts"] = {"total": len(rows), "done": done, "open": len(rows) - done}
    row_ids = [
        r["id"].strip() if isinstance(r.get("id"), str) and r["id"].strip() else None
        for r in rows
    ]
    # Never relay source IDs, revisions, continuation state or extra fields.
    sanitized = [
        {k: _local(r[k]) if k.endswith("_at") else r[k] for k in _FIELDS[tool] if k in r}
        for r in rows
    ]
    return sanitized, meta, row_ids


def record_page(
    tool: str, query: RecordQuery, payload: Any, *, today: date | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return objective rows and factual pagination/count metadata without answer instructions."""
    sanitized, meta, _ = record_page_with_ids(tool, query, payload, today=today)
    return sanitized, meta
