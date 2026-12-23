"""One private to-do change, committed by finish_chat_todo with the reply."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.rails.privacy_firewall import audit_private_disclosure

DESCRIPTION = (
    "用户明确要求记录或修改本人待办时直接执行，无需确认。创建用 operation=create 和 content。"
    "改内容或改期先查待办，用 operation=update 和本轮唯一匹配项的 todo_ref 填 ref。"
    "content 是完整事项，可写具体时段；due_date 是北京时间截止日 YYYY-MM-DD。未传字段保持不变。"
    "转述、讨论计划、询问或记个人偏好时不要改待办。"
    "只改一个明确目标，没找到就问，不新建替代。"
)


@dataclass
class TodoTurn:
    permitted: str | None
    targets: list[dict] = field(default_factory=list)
    pending: dict | None = None

    def annotate(self, rows: list[dict]) -> list[dict]:
        # The public search RPC intentionally returns no database identifiers.
        # Only a complete row actually sent to this model may become a target.
        targets = self.targets.copy()
        for row in rows:
            if row.get("kind") != "todo" or row.get("completed_at") or not row.get("created_at"):
                continue
            target = {"text": row["content"], "created": row["created_at"], "due": row.get("due_at")}
            if target not in targets:
                targets.append(target)
            row["todo_ref"] = targets.index(target) + 1
        return targets

    def propose(self, operation: str, content: str, due_date: str, ref: int) -> dict[str, Any]:
        if not self.permitted or operation != self.permitted or self.pending:
            return {"accepted": False, "hint": "仅可按本轮要求处理一件待办，不能用新增替代修改。"}
        if type(ref) is not int or not isinstance(content, str) or not isinstance(due_date, str):
            return {"accepted": False}
        body = content.strip()
        if len(body) > 520 or (body and not audit_private_disclosure(body, [], block_attribution=False).passed):
            return {"accepted": False, "hint": "请用简短的待办正文。"}
        if due_date:
            try:
                if date.fromisoformat(due_date).isoformat() != due_date:
                    raise ValueError
            except ValueError:
                return {"accepted": False, "hint": "截止日格式应为 YYYY-MM-DD。"}
        if operation == "create":
            if ref or not body:
                return {"accepted": False, "hint": "新增需要正文，不能带已有事项的编号。"}
            self.pending = {"op": operation, "content": body, "due": due_date or None}
        else:
            if not 1 <= ref <= len(self.targets) or not (body or due_date):
                return {"accepted": False, "hint": "先查明要改的未完成待办，用其 todo_ref，只填写改动字段。"}
            prior = self.targets[ref - 1]
            self.pending = {"op": operation, "target": prior, "content": body or prior["text"],
                            "due": due_date or prior["due"]}
        return {"accepted": True, "content": self.pending["content"], "due_date": self.pending["due"]}

    def receipt(self) -> str:
        assert self.pending
        verb = "已添加待办" if self.pending["op"] == "create" else "已更新待办"
        due = self.pending["due"]
        return f"{verb}「{self.pending['content']}」" + (f"，截止日期为 {due}。" if due else "。")
