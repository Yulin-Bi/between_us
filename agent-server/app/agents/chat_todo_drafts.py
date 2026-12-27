"""Confirmable todo & memo draft builder and read-reference tracker (zero unconfirmed DB writes)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.rails.credential_guard import has_credentials
from app.rails.privacy_firewall import audit_private_disclosure

MAX_TODO_LEN = 520
MAX_MEMO_LEN = 500
MAX_PREVIEW_LEN = 40
DRAFT_NEW_MEMO = "draft_new_memo"
DRAFT_COMPLETE_TODO = "draft_complete_todo"


def clean_todo_text(text: str) -> str:
    cleaned = re.sub(r"\\r\\n|\\n", "\n", text or "")
    cleaned = cleaned.replace("\\t", " ").replace("\r\n", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def preview_title(text: str, max_len: int = MAX_PREVIEW_LEN) -> str:
    """Build a concise single-line title preview from cleaned memo or todo content."""
    first_line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    compact = re.sub(r"\s+", " ", first_line).strip()
    if len(compact) <= max_len:
        return compact
    return compact[: max(1, max_len - 1)].rstrip() + "…"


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
    completed_at: str | None = None
    target_id: str | None = None


class TodoDraftTracker:
    """Maps integer todo_ref handles from this turn's read_my_memos rows to exact DB targets."""

    def __init__(self) -> None:
        self._targets: dict[int, TodoTarget] = {}
        self._key_to_ref: dict[TodoTarget, int] = {}
        self._exposed: set[int] = set()

    def attach_refs(
        self,
        rows: list[dict[str, Any]],
        *,
        row_ids: Sequence[str | None] | None = None,
    ) -> list[dict[str, Any]]:
        """Attach integer todo_ref to open and completed todos before token-budget truncation."""
        tagged: list[dict[str, Any]] = []
        for idx, row in enumerate(rows):
            item = dict(row)
            raw_id = (
                row_ids[idx]
                if (row_ids is not None and idx < len(row_ids))
                else item.get("id")
            )
            item.pop("id", None)
            target_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None
            has_created = valid_created_at(item.get("created_at"))
            if (
                item.get("kind") == "todo"
                and isinstance(item.get("content"), str)
                and item["content"]
                and (has_created or target_id is not None)
            ):
                due = item.get("due_at")
                due_str = due if isinstance(due, str) and due else None
                completed = item.get("completed_at")
                completed_str = completed if isinstance(completed, str) and completed else None
                target = TodoTarget(
                    content=item["content"],
                    created_at=item["created_at"] if has_created else "",
                    due_date=due_str,
                    completed_at=completed_str,
                    target_id=target_id,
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
        """Only rows actually shown to the model within token budget can be updated or toggled."""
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
        if has_credentials(cleaned) or not audit_private_disclosure(cleaned, [], block_attribution=False).passed:
            raise ValueError("待办草案包含无效字符、敏感凭据或内部标识。")
        return {
            "kind": "todo",
            "title": cleaned,
            "detail": "",
            "dueDate": due,
            "requires_confirmation": True,
        }

    def build_memo(self, content: Any) -> dict[str, Any]:
        if not isinstance(content, str):
            raise ValueError("随记内容须为文本。")
        cleaned = clean_todo_text(content)
        if not cleaned or len(cleaned) > MAX_MEMO_LEN:
            raise ValueError(f"随记内容需 1–{MAX_MEMO_LEN} 字。")
        title = preview_title(cleaned)
        if (
            not title
            or has_credentials(cleaned)
            or not audit_private_disclosure(f"{title}\n{cleaned}", [], block_attribution=False).passed
        ):
            raise ValueError("随记草案包含无效字符、敏感凭据或内部标识。")
        return {
            "kind": "memo",
            "title": title,
            "detail": cleaned,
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
        if target.completed_at:
            raise ValueError("已完成的待办不能直接修改内容或截止日期，如需重新打开请使用 draft_complete_todo。")
        if not valid_created_at(target.created_at):
            raise ValueError("该待办缺少创建时间信息，无法生成修改草案。")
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
        if has_credentials(cleaned) or not audit_private_disclosure(
            f"{cleaned}\n{target.content}", [], block_attribution=False,
        ).passed:
            raise ValueError("待办草案包含无效字符、敏感凭据或内部标识。")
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

    def build_complete(
        self,
        todo_ref: Any,
        done: Any = True,
    ) -> tuple[dict[str, Any], TodoTarget]:
        if type(todo_ref) is not int or todo_ref not in self._exposed:
            raise ValueError("请先调用 read_my_memos 查询待办，再使用本轮返回的 todo_ref。")
        if type(done) is not bool:
            raise ValueError("done 须为布尔值。")
        target = self._targets[todo_ref]
        is_done = bool(target.completed_at)
        if done and is_done:
            raise ValueError("该待办已是已完成状态，无需重复标记完成。")
        if not done and not is_done:
            raise ValueError("该待办目前为未完成状态，无需重新打开。")
        title = preview_title(target.content)
        if (
            not title
            or has_credentials(target.content)
            or not audit_private_disclosure(f"{title}\n{target.content}", [], block_attribution=False).passed
        ):
            raise ValueError("待办草案包含无效字符、敏感凭据或内部标识。")
        draft: dict[str, Any] = {
            "kind": "todo_complete",
            "title": title,
            "detail": target.content,
            "targetId": target.target_id,
            "done": done,
            "requires_confirmation": True,
        }
        if target.created_at:
            draft["previousTitle"] = target.content
            draft["previousCreatedAt"] = target.created_at
        if target.due_date is not None:
            draft["previousDueDate"] = target.due_date
        return draft, target
