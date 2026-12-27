"""Leader coordinator & privacy-scoped delegation router for the Expert Team (v1.2.0)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

TOOL_VERSION = "1.2.0"

RouteTarget = Literal["companion_listener", "care_strategist", "mediation_handoff"]
ScopeMode = Literal["solo_private", "shared_space"]

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_MEDIATION_HINTS = (
    "协商",
    "分歧",
    "吵架",
    "意见不一",
    "各自想法",
    "中立提案",
    "折中方案",
    "mediate",
    "conflict",
    "disagreement",
)
_CARE_STRATEGY_HINTS = (
    "关系建议",
    "主动关怀",
    "怎么关心",
    "提醒对方",
    "反馈策略",
    "playbook",
    "proactive_care",
    "advice_feedback",
)


@dataclass(frozen=True)
class DelegationEnvelope:
    """Privacy-minimized handoff envelope constructed by the team leader."""

    target_agent: RouteTarget
    scope_mode: ScopeMode
    actor_role: str
    sanitized_goal: str
    allowed_context_keys: tuple[str, ...]
    allow_shared_context: bool
    stripped_fields: tuple[str, ...] = field(default_factory=tuple)
    reason: str = ""


def _scrub_identifiers(text: str) -> str:
    return _UUID_RE.sub("[redacted-id]", text or "").strip()


def route_collaboration_request(
    *,
    intent_text: str,
    scope_mode: ScopeMode,
    has_peer: bool = False,
    incoming_context: dict[str, Any] | None = None,
    actor_role: str = "member",
) -> DelegationEnvelope:
    """Deterministically route an incoming request to the right team member.

    Enforces strict domain boundaries:
    - `solo_private` mode NEVER grants shared context or cross-user escalation.
    - Cross-member `care_strategist` handoffs strip raw private note excerpts so
      only authorized abstract trends, shared memories, and ACE playbook rules pass.
    """
    cleaned = _scrub_identifiers(intent_text)
    lowered = cleaned.lower()
    ctx = dict(incoming_context or {})

    if scope_mode == "solo_private" or not has_peer:
        stripped = tuple(
            sorted(k for k in ctx if k.startswith(("shared_", "peer_", "partner_")))
        )
        return DelegationEnvelope(
            target_agent="companion_listener",
            scope_mode="solo_private",
            actor_role=actor_role,
            sanitized_goal=cleaned,
            allowed_context_keys=(
                "baseline_preferences",
                "personal_memos",
                "personal_memories",
                "personal_style_guidance",
                "active_drafts",
            ),
            allow_shared_context=False,
            stripped_fields=stripped,
            reason="solo_private_domain_isolated",
        )

    if any(hint in lowered for hint in _MEDIATION_HINTS):
        stripped = tuple(
            sorted(k for k in ctx if "raw_" in k or "private_note" in k)
        )
        return DelegationEnvelope(
            target_agent="mediation_handoff",
            scope_mode="shared_space",
            actor_role=actor_role,
            sanitized_goal=cleaned,
            allowed_context_keys=(
                "approved_briefs",
                "shared_memories",
                "neutral_constraints",
            ),
            allow_shared_context=True,
            stripped_fields=stripped,
            reason="two_party_conflict_requires_neutral_mediation",
        )

    if any(hint in lowered for hint in _CARE_STRATEGY_HINTS):
        stripped = tuple(
            sorted(
                k
                for k in ctx
                if k in {"raw_private_notes", "private_draft", "peer_private_memos"}
                or "raw_" in k
            )
        )
        return DelegationEnvelope(
            target_agent="care_strategist",
            scope_mode="shared_space",
            actor_role=actor_role,
            sanitized_goal=cleaned,
            allowed_context_keys=(
                "authorized_trend_signals",
                "shared_memories",
                "ace_playbook_rules",
                "personal_style_guidance",
                "recent_feedback",
            ),
            allow_shared_context=True,
            stripped_fields=stripped,
            reason="proactive_care_and_ace_strategy_routing",
        )

    stripped = tuple(sorted(k for k in ctx if k.startswith("peer_private")))
    return DelegationEnvelope(
        target_agent="companion_listener",
        scope_mode="shared_space",
        actor_role=actor_role,
        sanitized_goal=cleaned,
        allowed_context_keys=(
            "baseline_preferences",
            "personal_memos",
            "personal_memories",
            "personal_style_guidance",
            "shared_agreements",
            "active_drafts",
        ),
        allow_shared_context=True,
        stripped_fields=stripped,
        reason="default_1on1_companion_and_draft_routing",
    )


def build_sanitized_handoff_payload(
    envelope: DelegationEnvelope,
    raw_context: dict[str, Any],
) -> dict[str, Any]:
    """Filter context strictly to keys allowed by the leader's DelegationEnvelope."""
    allowed = set(envelope.allowed_context_keys)
    return {
        key: value
        for key, value in raw_context.items()
        if key in allowed and key not in envelope.stripped_fields
    }
