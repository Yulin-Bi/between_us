"""Single Objective Third-Party Neutral Mediator powered by openJiuwen Workflow.

Design principle (aligned with 知间's original proposal & competition guidance):
- Uses ONE objective neutral mediator rather than adversarial multi-agent debate, avoiding
  endless back-and-forth loops and unnecessary complexity.
- Deterministic 4-stage openJiuwen `Workflow`:
    Start -> SanitizeBriefsComponent -> NeutralMediateLLM -> PrivacyAuditComponent -> End
- Enforces strict zero-verbatim-disclosure privacy boundaries (fixing the production bug in
  `supabase/functions/_shared/privacy-filter.ts`) while allowing natural numbers & quotes in
  constructive proposals (e.g. "每周留出 30 分钟散步").
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from openjiuwen.core.context_engine import ModelContext
from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage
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
from app.rails.privacy_firewall import audit_private_disclosure

_MEDIATOR_SYSTEM_PROMPT = """你是「知间（between us）」里的客观中立第三方调解专家（neutral-privacy-mediator）。
你的职责：站在双方共同关系的角度，客观权衡两份已授权的诉求摘要、沟通偏好信号与共同事实，生成一份温和、可执行、双方都能接受的平衡提案。

【严格隐私红线（必须遵守）】
1. 严禁直接复述、照抄或引用任何一方的原始句子（连续 8 个字以上相似即视为泄漏）。
2. 严禁出现「一方提到 / 对方抱怨 / TA 觉得你 / 另一方原话」等归因指代，必须用「双方都希望 / 这次安排可以 / 建议我们先…」的共同视角表达。
3. 严禁输出任何 UUID 或系统内部字段名。
4. 可以使用正常的具体时间、时长或数字（例如「每周留出 30 分钟」「先试行两周」），让方案真正可落地。

【严格输出 JSON 格式】
{
  "title": "不超过 28 字的温和方案标题",
  "summary": "60~160 字的共同视角平衡总结，说明方案如何兼顾双方核心关切",
  "reason": "60~140 字的权衡依据，不指责、不归因到具体某一方原文",
  "steps": [
    "具体可执行步骤 1（<= 60 字）",
    "具体可执行步骤 2（<= 60 字）",
    "具体可执行步骤 3（<= 60 字）"
  ]
}
只返回合法 JSON，不要输出额外说明文字。
"""


class MediationProposal(BaseModel):
    title: str = Field(..., min_length=2, max_length=60)
    summary: str = Field(..., min_length=10, max_length=400)
    reason: str = Field(..., min_length=10, max_length=400)
    steps: list[str] = Field(..., min_length=1, max_length=6)


@dataclass
class MediationOutput:
    proposal: dict[str, Any]
    privacy_audit: dict[str, Any] = field(default_factory=dict)
    workflow_meta: dict[str, Any] = field(default_factory=dict)


def _extract_private_texts(briefs: Any) -> list[str]:
    texts: list[str] = []
    if isinstance(briefs, list):
        for item in briefs:
            if isinstance(item, str) and item.strip():
                texts.append(item.strip())
            elif isinstance(item, dict):
                for key in ("approved_brief", "brief", "content", "text", "draft"):
                    val = item.get(key)
                    if isinstance(val, str) and val.strip():
                        texts.append(val.strip())
    elif isinstance(briefs, dict):
        for val in briefs.values():
            texts.extend(_extract_private_texts(val))
    return texts


class SanitizeBriefsComponent(WorkflowComponent):
    """Stage 1: Normalize authorized briefs & shared facts into neutral anonymized mediator input."""

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        briefs = inputs.get("briefs") or []
        shared_facts = inputs.get("shared_facts") or []
        revision_feedback = str(inputs.get("revision_feedback") or "").strip()

        raw_private_texts = _extract_private_texts(briefs)
        anonymized_needs: list[dict[str, Any]] = []
        if isinstance(briefs, list):
            for idx, item in enumerate(briefs, start=1):
                if isinstance(item, dict):
                    anonymized_needs.append(
                        {
                            "perspective": f"视角 {idx}",
                            "needs_summary": str(
                                item.get("approved_brief")
                                or item.get("brief")
                                or item.get("content")
                                or ""
                            ).strip(),
                            "communication_signals": item.get("communication_signals") or [],
                        }
                    )
                elif isinstance(item, str):
                    anonymized_needs.append({"perspective": f"视角 {idx}", "needs_summary": item.strip()})

        fact_lines = [
            str(f.get("content") if isinstance(f, dict) else f).strip()
            for f in (shared_facts if isinstance(shared_facts, list) else [])
            if str(f.get("content") if isinstance(f, dict) else f).strip()
        ]
        user_payload = {
            "perspectives": anonymized_needs,
            "shared_facts": fact_lines[:8],
        }
        if revision_feedback:
            user_payload["revision_feedback"] = revision_feedback

        return {
            "mediator_prompt_json": json.dumps(user_payload, ensure_ascii=False, indent=2),
            "raw_private_texts": raw_private_texts,
        }


class NeutralMediateComponent(WorkflowComponent):
    """Stage 2: Single objective third-party weighing via openJiuwen Model + JsonOutputParser."""

    def __init__(self, settings: Settings, llm_override: Any = None) -> None:
        super().__init__()
        self._settings = settings
        self._llm_override = llm_override

    async def _call_mediator(self, prompt_text: str, extra_instruction: str = "") -> dict[str, Any]:
        llm = self._llm_override or build_llm(self._settings, temperature=0.35, max_tokens=1500)
        system_msg = _MEDIATOR_SYSTEM_PROMPT + (f"\n\n【补充约束】\n{extra_instruction}" if extra_instruction else "")
        resp = await llm.invoke(
            [
                SystemMessage(content=system_msg),
                UserMessage(content=f"请基于以下双方授权信息，给出客观中立的平衡提案：\n{prompt_text}"),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            raw_content = getattr(resp, "content", "") or ""
            parsed = json.loads(raw_content)
        validated = MediationProposal.model_validate(parsed)
        return validated.model_dump()

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        prompt_json = str(inputs.get("mediator_prompt_json") or "{}")
        raw_private_texts: list[str] = list(inputs.get("raw_private_texts") or [])

        proposal = await self._call_mediator(prompt_json)
        public_blob = "\n".join(
            [proposal["title"], proposal["summary"], proposal["reason"], *proposal["steps"]]
        )
        audit = audit_private_disclosure(
            public_blob,
            raw_private_texts,
            window_size=8,
            block_attribution=True,
        )
        rewrote = False
        forbidden_snippets: list[str] = []
        for _ in range(2):
            if audit.passed:
                break
            # Deterministic self-redaction pass when draft echoes private wording
            rewrote = True
            for sn in audit.redacted_snippets:
                if sn and sn not in forbidden_snippets:
                    forbidden_snippets.append(sn)
            ban_hint = (
                f"禁止再出现任何包含以下连续字词的片段：{'、'.join(forbidden_snippets[:6])}。"
                if forbidden_snippets
                else ""
            )
            proposal = await self._call_mediator(
                prompt_json,
                extra_instruction=(
                    f"上一版草稿触发了隐私防火墙（违规项：{', '.join(audit.violations)}）。"
                    f"{ban_hint}"
                    "请彻底换一种更概括、抽象的双方共同视角重写措辞，绝不沿用输入中的连续词组，绝不出现「一方/对方提到或抱怨」。"
                ),
            )
            public_blob = "\n".join(
                [proposal["title"], proposal["summary"], proposal["reason"], *proposal["steps"]]
            )
            audit = audit_private_disclosure(
                public_blob,
                raw_private_texts,
                window_size=8,
                block_attribution=True,
            )

        return {
            "proposal": proposal,
            "privacy_passed": audit.passed,
            "privacy_violations": audit.violations,
            "privacy_rewrote": rewrote,
        }


class NeutralMediatorEngine:
    """Executes the deterministic openJiuwen Workflow for single third-party mediation."""

    def __init__(self, settings: Settings, llm_override: Any = None) -> None:
        self._settings = settings
        self._llm_override = llm_override

    def build_workflow(self) -> Workflow:
        flow = Workflow(
            card=WorkflowCard(
                id="neutral_privacy_mediator_v1",
                name="neutral-privacy-mediator",
                version="1.0",
                description="隐私守护型客观第三方调解工作流（单点权衡 + 双层脱敏审计）",
            )
        )
        flow.set_start_comp(
            "start",
            Start(),
            inputs_schema={
                "briefs": "${briefs}",
                "shared_facts": "${shared_facts}",
                "revision_feedback": "${revision_feedback}",
            },
        )
        flow.add_workflow_comp(
            "sanitize",
            SanitizeBriefsComponent(),
            inputs_schema={
                "briefs": "${start.briefs}",
                "shared_facts": "${start.shared_facts}",
                "revision_feedback": "${start.revision_feedback}",
            },
        )
        flow.add_workflow_comp(
            "mediate",
            NeutralMediateComponent(self._settings, llm_override=self._llm_override),
            inputs_schema={
                "mediator_prompt_json": "${sanitize.mediator_prompt_json}",
                "raw_private_texts": "${sanitize.raw_private_texts}",
            },
        )
        flow.set_end_comp(
            "end",
            End(),
            inputs_schema={
                "proposal": "${mediate.proposal}",
                "privacy_passed": "${mediate.privacy_passed}",
                "privacy_violations": "${mediate.privacy_violations}",
                "privacy_rewrote": "${mediate.privacy_rewrote}",
            },
        )
        flow.add_connection("start", "sanitize")
        flow.add_connection("sanitize", "mediate")
        flow.add_connection("mediate", "end")
        return flow

    async def generate_proposal(
        self,
        *,
        briefs: Any,
        shared_facts: list[Any] | None = None,
        revision_feedback: str = "",
    ) -> MediationOutput:
        flow = self.build_workflow()
        wf_session = create_workflow_session(session_id=f"med_{uuid.uuid4().hex[:12]}")
        try:
            wf_out = await flow.invoke(
                inputs={
                    "briefs": briefs,
                    "shared_facts": shared_facts or [],
                    "revision_feedback": revision_feedback,
                },
                session=wf_session,
            )
        except ValidationError as exc:
            raise RuntimeError(f"MEDIATION_SCHEMA_INVALID: {exc}") from exc

        if wf_out.state != WorkflowExecutionState.COMPLETED:
            raise RuntimeError(f"MEDIATION_WORKFLOW_FAILED: state={wf_out.state}")

        payload = wf_out.result.get("output", wf_out.result) if isinstance(wf_out.result, dict) else {}
        if not payload.get("privacy_passed", False):
            violations = payload.get("privacy_violations") or ["PRIVACY_BLOCKED"]
            raise PermissionError(f"PRIVACY_DISCLOSURE_BLOCKED: {','.join(violations)}")

        return MediationOutput(
            proposal=payload["proposal"],
            privacy_audit={
                "passed": True,
                "rewrote_for_privacy": bool(payload.get("privacy_rewrote", False)),
                "violations": [],
            },
            workflow_meta={
                "engine": "openjiuwen.Workflow",
                "agent_template": "neutral-privacy-mediator",
                "stages": ["start", "sanitize", "mediate", "end"],
            },
        )
