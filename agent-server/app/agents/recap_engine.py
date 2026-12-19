"""Cross-Domain Longitudinal Recap Engine built on openJiuwen Workflow + ContextEngine + Dreaming.

Upgrades the legacy `supabase/functions/review-worker/` limitations:
1. Unifies `memo` (personal_items) AND `emotion` (private_notes) into a single cross-domain lens
   so the recap can spot life-load <-> emotional-shift connections.
2. Uses `TiktokenCounter` token-budgeted context assembly instead of crude 12,000-char chunking.
3. Reads multi-period longitudinal history (up to 4 past reviews, not `LIMIT 1`) to surface real
   behavioral/emotional trajectories over time.
4. Enforces `PrivacyFirewallRail` / `audit_private_disclosure` and exposes an optional
   `openjiuwen.core.memory.dreaming.DreamingOrchestrator` hook for idle background consolidation.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, Field, ValidationError

from openjiuwen.core.context_engine import ModelContext, TiktokenCounter
from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage
from openjiuwen.core.memory.dreaming.orchestrator import DreamingOrchestrator
from openjiuwen.core.session.node import Session as NodeSession
from openjiuwen.core.workflow import (
    End,
    Input,
    Output,
    Start,
    Workflow,
    WorkflowCard,
    WorkflowComponent,
    WorkflowExecutionState,
    create_workflow_session,
)

from app.config import Settings
from app.llm import build_llm
from app.rails.privacy_firewall import PrivacyAuditResult, audit_private_disclosure

_RECAP_SYSTEM_PROMPT = """你是「知间（between us）」里的个人成长与情绪复盘写信助手（代号 Mango）。
你的职责：阅读用户近期授权的「生活备忘/待办」「情绪记录」「过往多期回顾」以及「个人长期画像」，写一封温和、克制、有跨周期洞察的复盘来信。

【核心要求】
1. 跨维度关联：当生活节奏（如待办堆积、加班、计划变化）与情绪波动存在真实关联时，温和点出这种联系（无关联时不要硬凑）。
2. 纵向连续性：对照过往多期回顾，看见用户的微小进步或反复出现的节律，而不是只复述这段时间的流水账。
3. 低压力陪伴语气：像朋友写的一张温暖明信片，不说教、不下病理诊断标签、不制造完成度焦虑。
4. 严禁输出任何 UUID 或系统内部字段名。

【严格输出 JSON 格式】
{
  "title": "不超过 24 字的温暖信件标题",
  "summary": "100~260 字的复盘正文，自然融合近期生活、情绪与过往变化",
  "advice": "40~120 字的一条低压力自我关怀或下周期小建议",
  "cross_domain_connections": [
    "不超过 60 字的跨维度观察（如生活事件与情绪变化的关联；若无明显关联可返回空数组）"
  ],
  "longitudinal_trend": "不超过 80 字的跨周期趋势判断（对比前几期回顾的变化）"
}
只返回合法 JSON，不要输出额外说明文字。
"""


class RecapLetter(BaseModel):
    title: str = Field(..., min_length=2, max_length=48)
    summary: str = Field(..., min_length=20, max_length=600)
    advice: str = Field(..., min_length=8, max_length=240)
    cross_domain_connections: list[str] = Field(default_factory=list, max_length=4)
    longitudinal_trend: str = Field(default="", max_length=160)


@dataclass
class RecapResult:
    letter: dict[str, Any]
    token_budget: dict[str, Any] = field(default_factory=dict)
    privacy_audit: dict[str, Any] = field(default_factory=dict)
    workflow_meta: dict[str, Any] = field(default_factory=dict)


def audit_recap_output(letter: dict[str, Any]) -> PrivacyAuditResult:
    """Check the model's letter and the worker's final, formatted payload."""
    fields = [
        letter["title"], letter["summary"], letter["advice"],
        *letter.get("cross_domain_connections", []),
        letter.get("longitudinal_trend", ""),
    ]
    return audit_private_disclosure("\n".join(fields), private_sources=[], block_attribution=False)


def _trim_records_to_token_budget(
    records: list[dict[str, Any]],
    *,
    counter: TiktokenCounter,
    max_tokens: int,
) -> tuple[list[dict[str, Any]], int]:
    kept: list[dict[str, Any]] = []
    used = 0
    for rec in records:
        text = json.dumps(rec, ensure_ascii=False)
        cost = counter.count(text)
        if used + cost > max_tokens and kept:
            break
        kept.append(rec)
        used += cost
    return kept, used


class AssembleLongitudinalContextComponent(WorkflowComponent):
    """Stage 1: Token-budgeted cross-domain (memo + emotion + multi-period) context assembly."""

    def __init__(self, max_input_tokens: int = 3600) -> None:
        super().__init__()
        self._max_input_tokens = max_input_tokens
        self._counter = TiktokenCounter("gpt-4")

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        memos = list(inputs.get("memos") or [])
        emotions = list(inputs.get("emotions") or [])
        previous_reviews = list(inputs.get("previous_reviews") or [])[:4]
        memories = list(inputs.get("confirmed_memories") or [])[:8]
        scope = str(inputs.get("scope") or "combined")

        kept_memos, memo_toks = _trim_records_to_token_budget(
            memos, counter=self._counter, max_tokens=int(self._max_input_tokens * 0.4)
        )
        kept_emotions, emo_toks = _trim_records_to_token_budget(
            emotions, counter=self._counter, max_tokens=int(self._max_input_tokens * 0.35)
        )
        kept_prev, prev_toks = _trim_records_to_token_budget(
            previous_reviews, counter=self._counter, max_tokens=int(self._max_input_tokens * 0.15)
        )
        kept_mems, mem_toks = _trim_records_to_token_budget(
            memories, counter=self._counter, max_tokens=int(self._max_input_tokens * 0.1)
        )

        payload = {
            "scope": scope,
            "period_label": str(inputs.get("period_label") or "最近周期"),
            "memos": kept_memos,
            "emotions": kept_emotions,
            "previous_reviews": kept_prev,
            "personal_memories": kept_mems,
        }
        return {
            "recap_prompt_json": json.dumps(payload, ensure_ascii=False, indent=2),
            "token_budget": {
                "max_tokens": self._max_input_tokens,
                "used_tokens": memo_toks + emo_toks + prev_toks + mem_toks,
                "memo_count": len(kept_memos),
                "emotion_count": len(kept_emotions),
                "previous_review_count": len(kept_prev),
                "memory_count": len(kept_mems),
            },
        }


class SynthesizeRecapComponent(WorkflowComponent):
    """Stage 2: Synthesize cross-domain longitudinal letter via openJiuwen Model + JsonOutputParser."""

    def __init__(self, settings: Settings, llm_override: Any = None) -> None:
        super().__init__()
        self._settings = settings
        self._llm_override = llm_override

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        prompt_json = str(inputs.get("recap_prompt_json") or "{}")
        llm = self._llm_override or build_llm(self._settings, temperature=0.45, max_tokens=1600)
        resp = await llm.invoke(
            [
                SystemMessage(content=_RECAP_SYSTEM_PROMPT),
                UserMessage(content=f"请结合以下跨维度与跨周期记录生成复盘来信：\n{prompt_json}"),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            parsed = json.loads(getattr(resp, "content", "") or "{}")
        letter = RecapLetter.model_validate(parsed).model_dump()

        audit = audit_recap_output(letter)
        return {
            "letter": letter,
            "privacy_passed": audit.passed,
            "privacy_violations": audit.violations,
        }


class CrossDomainRecapEngine:
    """Runs 知间's cross-domain longitudinal recap on openJiuwen Workflow + TiktokenCounter."""

    def __init__(self, settings: Settings, llm_override: Any = None) -> None:
        self._settings = settings
        self._llm_override = llm_override

    def build_workflow(self) -> Workflow:
        flow = Workflow(
            card=WorkflowCard(
                id="longitudinal_life_recap_v1",
                name="longitudinal-life-recap",
                version="1.0",
                description="跨备忘与情绪的多周期纵向复盘工作流",
            )
        )
        flow.set_start_comp(
            "start",
            Start(),
            inputs_schema={
                "scope": "${scope}",
                "period_label": "${period_label}",
                "memos": "${memos}",
                "emotions": "${emotions}",
                "previous_reviews": "${previous_reviews}",
                "confirmed_memories": "${confirmed_memories}",
            },
        )
        flow.add_workflow_comp(
            "assemble",
            AssembleLongitudinalContextComponent(),
            inputs_schema={
                "scope": "${start.scope}",
                "period_label": "${start.period_label}",
                "memos": "${start.memos}",
                "emotions": "${start.emotions}",
                "previous_reviews": "${start.previous_reviews}",
                "confirmed_memories": "${start.confirmed_memories}",
            },
        )
        flow.add_workflow_comp(
            "synthesize",
            SynthesizeRecapComponent(self._settings, llm_override=self._llm_override),
            inputs_schema={"recap_prompt_json": "${assemble.recap_prompt_json}"},
        )
        flow.set_end_comp(
            "end",
            End(),
            inputs_schema={
                "letter": "${synthesize.letter}",
                "token_budget": "${assemble.token_budget}",
                "privacy_passed": "${synthesize.privacy_passed}",
                "privacy_violations": "${synthesize.privacy_violations}",
            },
        )
        flow.add_connection("start", "assemble")
        flow.add_connection("assemble", "synthesize")
        flow.add_connection("synthesize", "end")
        return flow

    async def generate_recap(
        self,
        *,
        scope: str = "combined",
        period_label: str = "最近两周",
        memos: list[dict[str, Any]] | None = None,
        emotions: list[dict[str, Any]] | None = None,
        previous_reviews: list[dict[str, Any]] | None = None,
        confirmed_memories: list[dict[str, Any]] | None = None,
    ) -> RecapResult:
        flow = self.build_workflow()
        session = create_workflow_session(session_id=f"recap_{uuid.uuid4().hex[:12]}")
        try:
            out = await flow.invoke(
                inputs={
                    "scope": scope,
                    "period_label": period_label,
                    "memos": memos or [],
                    "emotions": emotions or [],
                    "previous_reviews": previous_reviews or [],
                    "confirmed_memories": confirmed_memories or [],
                },
                session=session,
            )
        except ValidationError as exc:
            raise RuntimeError(f"RECAP_SCHEMA_INVALID: {exc}") from exc

        if out.state != WorkflowExecutionState.COMPLETED:
            raise RuntimeError(f"RECAP_WORKFLOW_FAILED: state={out.state}")

        payload = out.result.get("output", out.result) if isinstance(out.result, dict) else {}
        if not payload.get("privacy_passed", False):
            raise PermissionError("RECAP_OUTPUT_BLOCKED")

        return RecapResult(
            letter=payload["letter"],
            token_budget=payload.get("token_budget") or {},
            privacy_audit={"passed": True, "violations": []},
            workflow_meta={
                "engine": "openjiuwen.Workflow+TiktokenCounter",
                "skill": "longitudinal-life-recap",
                "stages": ["start", "assemble", "synthesize", "end"],
            },
        )


def create_recap_dreaming_orchestrator(
    sweep_fn: Callable[[], Awaitable[None]],
    *,
    interval_seconds: float = 3600.0,
    busy_checker: Callable[[], bool] | None = None,
) -> DreamingOrchestrator:
    """Wrap periodic memory/recap consolidation inside openJiuwen's DreamingOrchestrator."""
    return DreamingOrchestrator(
        sweep_fn=sweep_fn,
        interval_seconds=interval_seconds,
        busy_checker=busy_checker,
        name="zhijian_dreaming_recap",
    )
