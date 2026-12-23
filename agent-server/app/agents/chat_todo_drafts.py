"""Confirmable todo draft builder and read-reference tracker (zero unconfirmed DB writes)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.rails.privacy_firewall import audit_private_disclosure

MAX_TODO_LEN = 520


def clean_todo_text(text: str) -> str:
    cleaned = re.sub(r"\\r\\n|\\n", "\n", text or "")
    cleaned = cleaned.replace("\\t", " ").replace("\r\n", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def parse_due_date(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("截止日期须为 YYYY-MM-DD 格式。")
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = date.fromisoformat(raw)
        if parsed.isoformat() != raw:
            raise ValueError
    except ValueError:
        raise ValueError("截止日期无效，请使用合法的 YYYY-MM-DD 日期。") from None
    return raw


def valid_created_at(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        stamp = datetime.fromisoformat(value.strip())
    except ValueError:
        return False
    return stamp.tzinfo is not None


@dataclass(frozen=True)
class TodoTarget:
    content: str
    created_at: str
    due_date: str | None


class TodoDraftTracker:
    """Maps integer todo_ref handles from this turn's read_my_memos rows to exact DB targets."""

    def __init__(self) -> None:
        self._targets: dict[int, TodoTarget] = {}
        self._key_to_ref: dict[TodoTarget, int] = {}
        self._exposed: set[int] = set()

    def attach_refs(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Attach integer todo_ref to open todos before token-budget truncation."""
        tagged: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if (
                item.get("kind") == "todo"
                and not item.get("completed_at")
                and isinstance(item.get("content"), str)
                and item["content"]
                and valid_created_at(item.get("created_at"))
            ):
                due = item.get("due_at")
                due_str = due if isinstance(due, str) and due else None
                target = TodoTarget(
                    content=item["content"],
                    created_at=item["created_at"],
                    due_date=due_str,
                )
                ref = self._key_to_ref.get(target)
                if ref is None:
                    ref = len(self._targets) + 1
                    self._targets[ref] = target
                    self._key_to_ref[target] = ref
                item["todo_ref"] = ref
            tagged.append(item)
        return tagged

    def mark_exposed(self, delivered_rows: list[dict[str, Any]]) -> None:
        """Only rows actually shown to the model within token budget can be updated."""
        for row in delivered_rows:
            ref = row.get("todo_ref")
            if type(ref) is int and ref in self._targets:
                self._exposed.add(ref)

    def build_create(self, content: Any, due_date: Any = None) -> dict[str, Any]:
        if not isinstance(content, str):
            raise ValueError("待办内容须为文本。")
        cleaned = clean_todo_text(content)
        if not cleaned or len(cleaned) > MAX_TODO_LEN:
            raise ValueError(f"待办内容需 1–{MAX_TODO_LEN} 字。")
        due = parse_due_date(due_date)
        if not audit_private_disclosure(cleaned, [], block_attribution=False).passed:
            raise ValueError("待办草案包含无效字符或内部标识。")
        return {
            "kind": "todo",
            "title": cleaned,
            "detail": "",
            "dueDate": due,
            "requires_confirmation": True,
        }

    def build_update(
        self,
        ref: Any,
        content: Any = None,
        due_date: Any = None,
        clear_due_date: Any = False,
    ) -> tuple[dict[str, Any], TodoTarget]:
        if type(ref) is not int or ref not in self._exposed:
            raise ValueError("请先调用 read_my_memos 查询未完成待办，再使用本轮返回的 todo_ref。")
        if type(clear_due_date) is not bool:
            raise ValueError("clear_due_date 须为布尔值。")
        target = self._targets[ref]
        if content is None or content == "":
            cleaned = target.content
        else:
            if not isinstance(content, str):
                raise ValueError("待办内容须为文本。")
            cleaned = clean_todo_text(content)
        if not cleaned or len(cleaned) > MAX_TODO_LEN:
            raise ValueError(f"待办内容需 1–{MAX_TODO_LEN} 字。")
        if clear_due_date and due_date not in (None, ""):
            raise ValueError("不能同时传入 due_date 和 clear_due_date=true。")
        if clear_due_date:
            new_due = None
        elif due_date not in (None, ""):
            new_due = parse_due_date(due_date)
        else:
            new_due = target.due_date
        if cleaned == target.content and new_due == target.due_date:
            raise ValueError("修改后的内容和截止日期与原待办一致，无需重复修改。")
        if not audit_private_disclosure(
            f"{cleaned}\n{target.content}", [], block_attribution=False,
        ).passed:
            raise ValueError("待办草案包含无效字符或内部标识。")
        return (
            {
                "kind": "todo_update",
                "title": cleaned,
                "detail": "",
                "dueDate": new_due,
                "previousTitle": target.content,
                "previousDueDate": target.due_date,
                "previousCreatedAt": target.created_at,
                "requires_confirmation": True,
            },
            target,
        )
