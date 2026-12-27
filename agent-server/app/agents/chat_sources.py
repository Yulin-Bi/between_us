"""Describe executed reads without copying private text or model arguments into the transcript."""

from datetime import date
from typing import Any

from app.agents.chat_reads import (
    AGREEMENTS, DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, EMOTIONS, MEMOS, RECALL,
)
from app.agents.chat_todo_drafts import DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO
from app.agents.chat_tool_schema import MOOD_ENUM

_MOOD_SET = frozenset(MOOD_ENUM)


def _outcome(result: dict, count: int) -> dict:
    if result.get("error"):
        return {"outcome": "budget"}
    return {
        "outcome": "ok" if count else "empty",
        **({"truncated": True} if result.get("truncated") is True else {}),
    }


def memory_trace(result: dict) -> dict:
    rows = result.get("memories", [])
    details = {"mode": "memory", **_outcome(result, len(rows))}
    personal = sum(m.get("domain") in ("personal_inferred", "personal_ltm", "personal_chat") for m in rows)
    shared = sum(m.get("domain") in ("shared_fact", "shared_ltm") for m in rows)
    if personal + shared == len(rows):
        details.update(personalCount=personal, sharedCount=shared)
    return details


def record_trace(name: str, query: Any, meta: dict, result: dict) -> dict:
    """Use the normalized query and the exact page delivered within the tool budget."""
    filters = query.filters
    mode = meta.get("mode", "list")
    if mode not in ("list", "count", "days"):
        raise ValueError("Invalid record mode")
    detail: dict[str, Any] = {"mode": mode}
    if filters.get("q") or query.related:
        detail["keyword"] = True
    for field, label in (("start_date", "startDate"), ("end_date", "endDate")):
        if field in filters:
            detail[label] = date.fromisoformat(filters[field]).isoformat()
    if "startDate" in detail or "endDate" in detail or mode == "days":
        axis = filters.get("date_field", "created")
        if axis in ("created", "due", "completed"):
            detail["dateField"] = axis
    if name == MEMOS:
        kind = filters.get("kind")
        if query.source in ("personal_items_todo", "personal_items_memo"):
            kind = query.source.rsplit("_", 1)[1]
        if kind in ("memo", "todo"):
            detail["kind"] = kind
    if name in (MEMOS, AGREEMENTS) and filters.get("status") in ("open", "done", "overdue"):
        detail["status"] = filters["status"]
    if name == EMOTIONS:
        mood = filters.get("mood", "")
        if isinstance(mood, str) and mood in _MOOD_SET:
            detail["mood"] = mood
    if result.get("error"):
        return {**detail, "outcome": "budget"}
    if mode == "list":
        key = {MEMOS: "items", EMOTIONS: "notes", AGREEMENTS: "agreements"}[name]
        count = len(result[key])
        detail.update(page=meta.get("page", 1), limit=query.limit)
        if isinstance(meta.get("has_more"), bool):
            detail["hasMore"] = meta["has_more"]
    else:
        count = result["total"]
        if type(count) is not int or count < 0:
            raise ValueError("Invalid record total")
        detail["total"] = count
    return {**detail, **_outcome(result, count)}


def public_traces(result: Any) -> list[dict[str, Any]]:
    """Keep internal traces compatible with existing callers. Expose only structured fields."""
    details = getattr(result, "source_details", {})
    traces = []
    for i, raw in enumerate(result.tool_calls):
        tool = raw["tool"]
        if tool in (DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, DRAFT_NEW_MEMO, DRAFT_COMPLETE_TODO):
            traces.append({"tool": tool, "kind": raw["kind"]})
        elif tool in (RECALL, MEMOS, EMOTIONS, AGREEMENTS):
            traces.append({**details.get(i, {}), "tool": tool, "count": raw.get("count", 0)})
    return traces
