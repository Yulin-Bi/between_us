"""Self-Evolving Dynamic Relationship Advice Engine built on openJiuwen ContextEvolver (ACEMemory).

Replaces the legacy `supabase/functions/_shared/advice/` design (3-enum classifier -> 6 static
hardcoded Chinese templates + dumb 3-strike downgrade) with:
1. Context-aware, low-pressure, privacy-preserving dynamic advice generation via openJiuwen `Model`
   + `JsonOutputParser` + `PrivacyFirewallRail` (zero raw private emotion disclosure to recipient!).
2. Real **Self-Evolution Playbook** backed by `openjiuwen.extensions.context_evolver.ACEMemory` and
   `JSONFileConnector`:
   - Every relationship maintains an evolving ACE playbook (`helpful / harmful / neutral` scores).
   - User feedback (`helpful` / `not_helpful` / `not_now` + optional reason tags) directly updates
     strategy scores AND distills new generalized ACE strategy rules (reflector + curator step)
     so subsequent suggestions visibly adapt in tone, timing, and action style!
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage
from openjiuwen.extensions.context_evolver import ACEMemory, JSONFileConnector

from app.config import Settings
from app.llm import build_llm
from app.rails.privacy_firewall import audit_private_disclosure, normalize_for_leak_check

logger = logging.getLogger(__name__)

FeedbackVote = Literal["helpful", "not_helpful", "not_now"]

_DEFAULT_ACE_RULES: list[tuple[str, str]] = [
    (
        "tone",
        "建议语气始终温和简短、零说教感，用「可以试试 / 顺手…」代替「你应该 / 必须」。",
    ),
    (
        "privacy",
        "绝不透露触发方任何具体情绪原文、具体疲惫原因或私密事件，只给出自然轻巧的关心行动。",
    ),
    (
        "action_strategy",
        "优先提出 10 分钟内可完成、无压力的小行动（如倒杯温水、一起散步、留一点安静空间）。",
    ),
]

_ADVICE_SYSTEM_PROMPT = """你是「知间（between us）」里的隐私守护型关系关怀助手。
你的任务是根据触发方授权的情绪趋势、接收方近期反馈、关系共同记忆和本关系的「ACE 策略手册」，判断此刻是否适合给接收方发送低压力的关心建议。不得猜测、引用或转述任何一方的私人问卷或私密事件。

【绝对隐私红线与策略优先级】
1. 严禁引用或泄露触发方私密情绪笔记里的任何原句（连续 8 字以上相似即违规）。
2. 严禁出现「对方提到 / 对方抱怨 / TA 私下说 / 另一方觉得你」等归因句式。
3. 严禁使用审问、说教或道德绑架语气。
4. 策略优先级：若 `ace_playbook_rules` 中通过用户反馈新进化出的规则（特别是 `avoidance` / `action_strategy` / `timing`）与 `shared_memories` 存在冲突，必须严格遵守最新进化的 ACE 策略规则，不得继续推荐被用户否决的活动形式。

【严格输出 JSON 格式】
{
  "should_suggest": true,
  "category": "offer_company | give_space | light_activity | gentle_check_in | none",
  "tone": "gentle | brief | playful",
  "title": "不超过 20 字的温和建议标题（should_suggest 为 false 时可为空）",
  "suggestion": "30~110 字给接收方的具体低压力行动建议（不泄露任何触发方原文）",
  "why_now": "20~60 字的隐私脱敏理由说明（仅面向内部可观测性，同样不可含原文）",
  "applied_rule_ids": ["实际参考的 ACE 策略规则 id 列表"]
}
只返回合法 JSON，不要输出额外说明文字。
"""

_REFLECTOR_SYSTEM_PROMPT = """你是「知间」自进化策略提炼器（ACE Reflector & Curator）。
根据用户对一条历史关系建议给出的真实反馈（helpful / not_helpful / not_now 及原因），提炼出 **1 条通用、可复用、不含任何个人隐私细节** 的策略规则，用于改进该关系后续的建议风格或时机。

【严格输出 JSON 格式】
{
  "section": "tone | timing | action_strategy | avoidance",
  "content": "15~60 字的清晰、可执行策略规则（不含姓名、日期或私人事件原文）"
}
只返回合法 JSON。
"""


class DynamicAdvicePayload(BaseModel):
    should_suggest: bool
    category: Literal["offer_company", "give_space", "light_activity", "gentle_check_in", "none"]
    tone: Literal["gentle", "brief", "playful"] = "gentle"
    title: str = Field(default="", max_length=40)
    suggestion: str = Field(default="", max_length=240)
    why_now: str = Field(default="", max_length=120)
    applied_rule_ids: list[str] = Field(default_factory=list, max_length=6)


class DistilledRulePayload(BaseModel):
    section: Literal["tone", "timing", "action_strategy", "avoidance"]
    content: str = Field(..., min_length=8, max_length=100)


@dataclass
class AdviceGenerationResult:
    advice: dict[str, Any]
    active_playbook: list[dict[str, Any]] = field(default_factory=list)
    privacy_audit: dict[str, Any] = field(default_factory=dict)
    evolution_meta: dict[str, Any] = field(default_factory=dict)


class ACEPlaybookStore:
    """Persists per-relationship `openjiuwen` `ACEMemory` rules via `JSONFileConnector`."""

    def __init__(self, data_dir: Path | str) -> None:
        self._dir = Path(data_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._connector = JSONFileConnector(indent=2, ensure_ascii=False)

    def _path(self, workspace_id: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in workspace_id)
        return str(self._dir / f"{safe}.json")

    def load(self, workspace_id: str) -> list[ACEMemory]:
        path = self._path(workspace_id)
        if not self._connector.exists(path):
            seeded = self._seed_defaults(workspace_id)
            self.save(workspace_id, seeded)
            return seeded
        raw = self._connector.load_from_file(path)
        items = raw.get("rules", []) if isinstance(raw, dict) else []
        rules: list[ACEMemory] = []
        for entry in items:
            try:
                rules.append(ACEMemory.model_validate(entry))
            except Exception:
                continue
        if not rules:
            rules = self._seed_defaults(workspace_id)
            self.save(workspace_id, rules)
        return rules

    def save(self, workspace_id: str, rules: list[ACEMemory]) -> None:
        payload = {
            "workspace_id": workspace_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "rules": [r.model_dump(mode="json") for r in rules],
        }
        self._connector.save_to_file(self._path(workspace_id), payload)

    @staticmethod
    def _seed_defaults(workspace_id: str) -> list[ACEMemory]:
        now = datetime.now(timezone.utc)
        return [
            ACEMemory(
                workspace_id=workspace_id,
                id=f"seed_{idx}",
                section=section,
                content=content,
                helpful=1,
                harmful=0,
                neutral=0,
                created_at=now,
                updated_at=now,
            )
            for idx, (section, content) in enumerate(_DEFAULT_ACE_RULES, start=1)
        ]

    @staticmethod
    def rank_rules(rules: list[ACEMemory], limit: int = 8) -> list[ACEMemory]:
        # Higher net helpfulness (helpful - 1.5*harmful) ranks first; heavily harmful rules demoted
        scored = [r for r in rules if (r.harmful - r.helpful) < 3]
        scored.sort(
            key=lambda r: (r.helpful - 1.5 * r.harmful, r.updated_at.timestamp()),
            reverse=True,
        )
        return scored[:limit]


class SelfEvolvingAdviceEngine:
    """Generates privacy-safe contextual advice and evolves ACE strategy rules from feedback."""

    def __init__(
        self,
        settings: Settings,
        *,
        supabase: Any = None,
        playbook_dir: Path | str | None = None,
        llm_override: Any = None,
    ) -> None:
        self._settings = settings
        self._supabase = supabase
        self._llm_override = llm_override
        default_dir = Path(__file__).resolve().parents[2] / "data" / "ace_playbooks"
        self._store = ACEPlaybookStore(playbook_dir or default_dir)

    @staticmethod
    def workspace_id(relationship_id: str) -> str:
        return f"rel_{relationship_id}"

    @staticmethod
    def _is_valid_uuid(value: str) -> bool:
        try:
            uuid.UUID(str(value))
            return True
        except Exception:
            return False

    async def _load_rules_async(self, relationship_id: str, *, strict: bool = False) -> list[ACEMemory]:
        ws = self.workspace_id(relationship_id)
        if (
            self._supabase is not None
            and self._settings.supabase_configured
            and self._is_valid_uuid(relationship_id)
        ):
            try:
                raw_rows = await self._supabase.rpc_as_admin(
                    "get_ace_playbook", {"p_relationship": str(relationship_id)}
                )
                if not isinstance(raw_rows, list):
                    raise ValueError("Invalid ACE playbook from PostgreSQL")
                if not raw_rows:
                    return self._store._seed_defaults(ws)
                return [ACEMemory.model_validate({"workspace_id": ws, **entry}) for entry in raw_rows]
            except Exception as exc:
                if strict:
                    raise
                logger.warning("Postgres ACE playbook load fallback to JSONFileConnector: %s", exc)
        return self._store.load(ws)

    async def _save_rules_async(self, relationship_id: str, rules: list[ACEMemory]) -> None:
        ws = self.workspace_id(relationship_id)
        # Keep local JSON mirror as best-effort fallback cache
        try:
            self._store.save(ws, rules)
        except Exception:
            pass
        if (
            self._supabase is not None
            and self._settings.supabase_configured
            and self._is_valid_uuid(relationship_id)
        ):
            try:
                payload = [r.model_dump(mode="json") for r in rules]
                await self._supabase.rpc_as_admin(
                    "save_ace_playbook",
                    {"p_relationship": str(relationship_id), "p_rules": payload},
                )
            except Exception as exc:
                logger.warning("Postgres ACE playbook save failed (kept local JSON): %s", exc)

    def get_playbook(self, relationship_id: str) -> list[dict[str, Any]]:
        ws = self.workspace_id(relationship_id)
        rules = self._store.rank_rules(self._store.load(ws), limit=12)
        return [r.model_dump(mode="json") for r in rules]

    async def get_playbook_async(self, relationship_id: str) -> list[dict[str, Any]]:
        rules = self._store.rank_rules(await self._load_rules_async(relationship_id), limit=12)
        return [r.model_dump(mode="json") for r in rules]

    async def _invoke_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.4) -> dict[str, Any]:
        llm = self._llm_override or build_llm(self._settings, temperature=temperature, max_tokens=1024)
        resp = await llm.invoke(
            [SystemMessage(content=system_prompt), UserMessage(content=user_prompt)],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if isinstance(parsed, dict):
            return parsed
        return json.loads(getattr(resp, "content", "") or "{}")

    async def generate_advice(
        self,
        *,
        relationship_id: str,
        sender_private_signals: list[str],
        private_note_texts: list[str] | None = None,
        before_dispatch: Callable[[], Awaitable[bool]] | None = None,
        shared_memories: list[str] | None = None,
        recent_feedback_summary: str = "",
    ) -> AdviceGenerationResult:
        # The database leases precisely these events. Never acknowledge a
        # larger page after silently trimming it in the model prompt.
        if not 1 <= len(sender_private_signals) <= 10:
            raise ValueError("INVALID_ADVICE_BATCH")
        ws = self.workspace_id(relationship_id)
        active_rules = self._store.rank_rules(await self._load_rules_async(relationship_id), limit=8)

        # Build privacy-conscious input: LLM sees signals to infer care need,
        # but output MUST pass strict verbatim + attribution firewall against sender_private_signals.
        payload_in = {
            "sender_recent_context_for_abstraction_only": sender_private_signals,
            "shared_memories": (shared_memories or [])[:6],
            "recent_feedback_summary": recent_feedback_summary,
            "ace_playbook_rules": [
                {
                    "id": r.id,
                    "section": r.section,
                    "content": r.content,
                    "helpful": r.helpful,
                    "harmful": r.harmful,
                }
                for r in active_rules
            ],
        }
        user_msg = (
            "请结合以下上下文和本关系已进化的 ACE 策略手册，决定是否发送关系关心建议：\n"
            + json.dumps(payload_in, ensure_ascii=False, indent=2)
        )

        async def draft(prompt: str, temperature: float) -> dict[str, Any]:
            if before_dispatch is not None and await before_dispatch() is not True:
                raise PermissionError("STALE_CONTEXT")
            return await self._invoke_json(prompt, user_msg, temperature=temperature)

        def audit_draft(result: dict[str, Any]):
            blob = f"{result['title']}\n{result['suggestion']}\n{result['why_now']}"
            audit = audit_private_disclosure(
                blob, sender_private_signals, window_size=8, block_attribution=True,
            )
            # A mood prefix can make a short note look longer than the
            # quote window. Also check its entire normalized text separately.
            public = normalize_for_leak_check(blob)
            if audit.passed and any(
                4 <= len(note) < 8 and note in public
                for note in map(normalize_for_leak_check, private_note_texts or sender_private_signals)
            ):
                audit.passed = False
                audit.violations.append("VERBATIM_QUOTE_LEAK")
            return audit

        parsed = await draft(_ADVICE_SYSTEM_PROMPT, 0.45)
        advice = DynamicAdvicePayload.model_validate(parsed).model_dump()

        rewrote = False
        audit_passed = True
        violations: list[str] = []
        if advice["should_suggest"]:
            audit = audit_draft(advice)
            audit_passed = audit.passed
            violations = audit.violations
            if not audit.passed:
                rewrote = True
                retry_sys = (
                    _ADVICE_SYSTEM_PROMPT
                    + f"\n\n【隐私重审指令】上一版触发违规：{', '.join(audit.violations)}。"
                    "请完全重写为面向接收方的中性、温暖、简短小建议，绝不出现触发方原文或「对方提到/抱怨」。"
                )
                parsed2 = await draft(retry_sys, 0.25)
                advice = DynamicAdvicePayload.model_validate(parsed2).model_dump()
                audit2 = audit_draft(advice)
                audit_passed = audit2.passed
                violations = audit2.violations
                if not audit_passed:
                    raise PermissionError(f"ADVICE_PRIVACY_BLOCKED: {','.join(violations)}")

        return AdviceGenerationResult(
            advice=advice,
            active_playbook=[r.model_dump(mode="json") for r in active_rules],
            privacy_audit={
                "passed": audit_passed,
                "rewrote_for_privacy": rewrote,
                "violations": violations,
            },
            evolution_meta={
                "engine": "openjiuwen.ContextEvolver(ACEMemory)+PrivacyFirewallRail",
                "workspace_id": ws,
                "active_rule_count": len(active_rules),
            },
        )

    async def record_feedback(
        self,
        *,
        relationship_id: str,
        vote: FeedbackVote,
        applied_rule_ids: list[str] | None = None,
        suggestion_text: str = "",
        reason: str = "",
        commit: Callable[[list[ACEMemory]], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Ingest user feedback and evolve the relationship's ACEMemory playbook."""
        ws = self.workspace_id(relationship_id)
        rules = await self._load_rules_async(relationship_id, strict=commit is not None)
        now = datetime.now(timezone.utc)
        target_ids = set(applied_rule_ids or [])

        # 1) Update helpful / harmful / neutral counters on applied rules
        updated_ids: list[str] = []
        for rule in rules:
            if rule.id in target_ids:
                if vote == "helpful":
                    rule.helpful += 1
                elif vote == "not_helpful":
                    rule.harmful += 1
                else:
                    rule.neutral += 1
                rule.updated_at = now
                updated_ids.append(rule.id)

        # 2) Distill a new generalized ACE strategy rule when feedback carries actionable signal
        distilled: ACEMemory | None = None
        should_distill = bool(reason.strip()) or vote == "not_helpful"
        if should_distill and (self._llm_override is not None or self._settings.llm_configured):
            fb_prompt = json.dumps(
                {
                    "vote": vote,
                    "reason": reason.strip() or ("用户认为该建议不太合适" if vote == "not_helpful" else ""),
                    "suggestion_text": suggestion_text[:200],
                    "existing_rules": [r.content for r in rules[-6:]],
                },
                ensure_ascii=False,
                indent=2,
            )
            parsed = await self._invoke_json(_REFLECTOR_SYSTEM_PROMPT, fb_prompt, temperature=0.2)
            rule_data = DistilledRulePayload.model_validate(parsed)
            # Deduplicate exact or near-identical rule text
            if not any(r.content.strip() == rule_data.content.strip() for r in rules):
                distilled = ACEMemory(
                    workspace_id=ws,
                    id=f"ace_{uuid.uuid4().hex[:8]}",
                    section=rule_data.section,
                    content=rule_data.content.strip(),
                    helpful=2 if vote == "helpful" else 1,
                    harmful=0,
                    neutral=0,
                    created_at=now,
                    updated_at=now,
                )
                rules.append(distilled)

        # Cap playbook size cleanly by keeping top 20 rules
        if len(rules) > 20:
            rules = self._store.rank_rules(rules, limit=20)
        if commit is None:
            await self._save_rules_async(relationship_id, rules)
        else:
            await commit(rules)

        return {
            "workspace_id": ws,
            "vote": vote,
            "updated_rule_ids": updated_ids,
            "distilled_rule": distilled.model_dump(mode="json") if distilled else None,
            "total_rules": len(rules),
        }
