"""Confirmation-gated draft action manager with automatic superseding on new turns (v1.2.0).

Supports `todo`, `memo`, `todo_complete` (check/reopen), and `wish_card` drafts while
strictly stripping internal `target_id` / `targetId` fields from public payloads to prevent
UUID leakage to clients or model text.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import re
from typing import Any, Literal
import uuid

TOOL_VERSION = "1.2.0"

DraftKind = Literal["todo", "memo", "todo_complete", "wish_card"]
DraftStatus = Literal["pending", "confirmed", "dismissed", "superseded"]

_VALID_KINDS: frozenset[str] = frozenset({"todo", "memo", "todo_complete", "wish_card"})
_INTERNAL_ID_KEYS: frozenset[str] = frozenset({"target_id", "targetId"})
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)


def clean_draft_text(text: str, *, single_line: bool = False) -> str:
    cleaned = _CONTROL_CHAR_RE.sub("", text or "")
    cleaned = re.sub(r"\\r\\n|\\n", "\n", cleaned)
    cleaned = cleaned.replace("\\t", " ").replace("\r\n", "\n")
    if single_line:
        cleaned = re.sub(r"\s+", " ", cleaned)
    else:
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def preview_draft_title(text: str, *, max_len: int = 40) -> str:
    """Build a concise single-line title preview from memo/todo body text."""
    first_line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    compact = re.sub(r"\s+", " ", first_line).strip()
    if len(compact) <= max_len:
        return compact
    return compact[: max(1, max_len - 1)].rstrip() + "…"


@dataclass
class DraftAction:
    draft_id: str
    kind: DraftKind
    title: str
    detail: str
    turn_index: int
    requires_confirmation: bool = True
    status: DraftStatus = "pending"
    done: bool | None = None
    target_id: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize a client-safe draft dict with internal `target_id` strictly stripped."""
        payload: dict[str, Any] = {
            "draft_id": self.draft_id,
            "kind": self.kind,
            "title": self.title,
            "detail": self.detail,
            "turn_index": self.turn_index,
            "requires_confirmation": self.requires_confirmation,
            "status": self.status,
        }
        if self.kind == "todo_complete":
            payload["done"] = True if self.done is None else bool(self.done)
        return payload

    def to_internal_dict(self) -> dict[str, Any]:
        """Server-side persistence payload retaining internal `target_id` for confirmation."""
        payload = self.to_public_dict()
        if self.target_id is not None:
            payload["target_id"] = self.target_id
        return payload


def strip_internal_target_id(draft: DraftAction | Mapping[str, Any]) -> dict[str, Any]:
    """Strip internal `target_id` / `targetId` from a draft before emitting to clients or SSE."""
    if isinstance(draft, DraftAction):
        return draft.to_public_dict()
    if isinstance(draft, Mapping):
        return {k: v for k, v in draft.items() if k not in _INTERNAL_ID_KEYS}
    raise TypeError("draft must be a DraftAction or Mapping")


def serialize_public_drafts(drafts: Sequence[DraftAction | Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Convert a sequence of drafts into client-safe dicts free of internal target UUIDs."""
    return [strip_internal_target_id(item) for item in drafts]


def _validate_target_id(target_id: str | None) -> str | None:
    if target_id is None:
        return None
    if not isinstance(target_id, str):
        raise ValueError("target_id must be a string")
    cleaned = target_id.strip()
    if not cleaned or len(cleaned) > 64 or _CONTROL_CHAR_RE.search(cleaned):
        raise ValueError("Invalid internal target_id")
    return cleaned


@dataclass
class DraftSessionLedger:
    """Tracks confirmation-gated drafts inside one conversation session.

    Unconfirmed drafts from earlier turns are automatically marked `superseded`
    whenever a newer user turn arrives or a fresh draft is proposed, eliminating
    the UX deadlock where users must explicitly dismiss an old card before re-drafting.
    """

    drafts: list[DraftAction] = field(default_factory=list)

    def advance_user_turn(self, new_turn_index: int) -> list[str]:
        """Auto-discard unconfirmed pending drafts from strictly earlier turns."""
        expired_ids: list[str] = []
        for draft in self.drafts:
            if draft.status == "pending" and draft.turn_index < new_turn_index:
                draft.status = "superseded"
                expired_ids.append(draft.draft_id)
        return expired_ids

    def propose(
        self,
        *,
        kind: DraftKind,
        title: str,
        detail: str = "",
        turn_index: int,
        solo_mode: bool = False,
        done: bool | None = None,
        target_id: str | None = None,
        current_done: bool | None = None,
    ) -> DraftAction:
        if kind not in _VALID_KINDS:
            raise ValueError(f"Unsupported draft kind: {kind!r}")
        if solo_mode and kind == "wish_card":
            raise PermissionError("SOLO_MODE_FORBIDS_WISH_CARD")

        max_detail = 500 if kind == "memo" else 400
        clean_detail = clean_draft_text(detail, single_line=False)[:max_detail]
        clean_title = clean_draft_text(title, single_line=True)[:120]
        if kind == "memo":
            if not clean_title and clean_detail:
                clean_title = preview_draft_title(clean_detail)
            if not clean_detail and clean_title:
                clean_detail = clean_title
        if not clean_title:
            raise ValueError("Draft title must not be empty")
        if _UUID_RE.search(clean_title) or _UUID_RE.search(clean_detail):
            raise ValueError("UUID_LEAK_IN_DRAFT_TEXT")

        resolved_done: bool | None = None
        internal_target: str | None = None
        if kind == "todo_complete":
            target_done = True if done is None else done
            if type(target_done) is not bool:
                raise ValueError("todo_complete draft requires boolean 'done'")
            if current_done is not None:
                if target_done and current_done:
                    raise ValueError("Todo is already completed")
                if not target_done and not current_done:
                    raise ValueError("Todo is already open")
            resolved_done = target_done
            internal_target = _validate_target_id(target_id)

        # Supersede any prior unconfirmed draft so the user always sees one clear proposal.
        for prior in self.drafts:
            if prior.status == "pending":
                prior.status = "superseded"
        item = DraftAction(
            draft_id=f"draft_{uuid.uuid4().hex[:10]}",
            kind=kind,
            title=clean_title,
            detail=clean_detail,
            turn_index=turn_index,
            requires_confirmation=True,
            status="pending",
            done=resolved_done,
            target_id=internal_target,
        )
        self.drafts.append(item)
        return item

    def propose_memo(
        self,
        *,
        content: str,
        turn_index: int,
        title: str = "",
        solo_mode: bool = False,
    ) -> DraftAction:
        """Convenience helper to propose a confirmation-gated memo draft."""
        return self.propose(
            kind="memo",
            title=title,
            detail=content,
            turn_index=turn_index,
            solo_mode=solo_mode,
        )

    def propose_todo_complete(
        self,
        *,
        title: str,
        turn_index: int,
        done: bool = True,
        detail: str = "",
        target_id: str | None = None,
        current_done: bool | None = None,
        solo_mode: bool = False,
    ) -> DraftAction:
        """Convenience helper to propose a check/reopen todo draft with internal target_id stripped on public export."""
        return self.propose(
            kind="todo_complete",
            title=title,
            detail=detail or title,
            turn_index=turn_index,
            solo_mode=solo_mode,
            done=done,
            target_id=target_id,
            current_done=current_done,
        )

    def confirm(self, draft_id: str) -> DraftAction:
        target = self._find(draft_id)
        if target.status != "pending":
            raise ValueError(f"Cannot confirm draft in state '{target.status}'")
        target.status = "confirmed"
        return target

    def dismiss(self, draft_id: str) -> DraftAction:
        target = self._find(draft_id)
        if target.status == "pending":
            target.status = "dismissed"
        return target

    def active_pending(self) -> list[DraftAction]:
        return [d for d in self.drafts if d.status == "pending"]

    def public_pending(self) -> list[dict[str, Any]]:
        """Return client-safe pending draft cards with internal `target_id` strictly stripped."""
        return serialize_public_drafts(self.active_pending())

    def _find(self, draft_id: str) -> DraftAction:
        for draft in self.drafts:
            if draft.draft_id == draft_id:
                return draft
        raise KeyError(f"Unknown draft_id: {draft_id}")
