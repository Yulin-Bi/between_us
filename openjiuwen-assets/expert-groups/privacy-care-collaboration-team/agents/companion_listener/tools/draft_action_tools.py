"""Confirmation-gated draft action manager with automatic superseding on new turns."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Literal

DraftKind = Literal["todo", "wish_card"]
DraftStatus = Literal["pending", "confirmed", "dismissed", "superseded"]


def clean_draft_text(text: str, *, single_line: bool = False) -> str:
    cleaned = re.sub(r"\\r\\n|\\n", "\n", text or "")
    cleaned = cleaned.replace("\\t", " ").replace("\r\n", "\n")
    if single_line:
        cleaned = re.sub(r"\s+", " ", cleaned)
    else:
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


@dataclass
class DraftAction:
    draft_id: str
    kind: DraftKind
    title: str
    detail: str
    turn_index: int
    requires_confirmation: bool = True
    status: DraftStatus = "pending"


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
    ) -> DraftAction:
        if solo_mode and kind == "wish_card":
            raise PermissionError("SOLO_MODE_FORBIDS_WISH_CARD")
        clean_title = clean_draft_text(title, single_line=True)[:120]
        if not clean_title:
            raise ValueError("Draft title must not be empty")
        clean_detail = clean_draft_text(detail, single_line=False)[:400]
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
        )
        self.drafts.append(item)
        return item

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

    def _find(self, draft_id: str) -> DraftAction:
        for draft in self.drafts:
            if draft.draft_id == draft_id:
                return draft
        raise KeyError(f"Unknown draft_id: {draft_id}")
