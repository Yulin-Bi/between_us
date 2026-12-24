"""Standalone openJiuwen Workflow for the `neutral-privacy-mediator` Expert."""

from __future__ import annotations

import json
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from openjiuwen.core.context_engine import ModelContext
from openjiuwen.core.foundation.llm import (
    JsonOutputParser,
    Model,
    ModelClientConfig,
    ModelRequestConfig,
    SystemMessage,
    UserMessage,
)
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

_EXPERT_ROOT = Path(__file__).resolve().parents[1]
if str(_EXPERT_ROOT) not in sys.path:
    sys.path.insert(0, str(_EXPERT_ROOT))

from rails.privacy_audit_rail import audit_mediation_output  # noqa: E402

_SYSTEM_PROMPT = """你是客观中立第三方调解专家（neutral-privacy-mediator）。
你的职责：站在双方共同目标的角度，权衡已授权的各方诉求摘要、沟通信号与共同事实，输出一份温和、可执行、双方都有回旋空间的平衡提案。

【严格隐私红线】
1. 双方已确认的公开诉求（needs_summary）与授权对方可见的原稿（shared_original）中的具体地点、时间、预算可直接保留用于生成可执行方案。
2. 严禁泄露、照抄或复述未授权共享的私密原稿（private_context_only）与单方修改意见（revision_feedback），连续 8 字以上相似即视为泄漏。
3. 严禁出现「一方提到 / 对方抱怨 / TA 觉得你 / 甲方原话 / 视角 1」等逐人归因指代，必须使用共同视角表达。
4. 严禁输出任何 UUID 或系统内部字段名。
5. 可以使用正常的具体时间、时长、地点或预算数字（如「周六下午两点」「傍晚 17:30」「散步 30 分钟」「人均 150 元」）。

【严格输出 JSON】
{
  "title": "不超过 28 字的温和方案标题",
  "summary": "60~160 字的共同视角平衡总结",
  "reason": "60~140 字的权衡依据",
  "steps": ["具体可执行步骤 1", "具体可执行步骤 2", "具体可执行步骤 3"]
}
只返回合法 JSON。
"""


class MediationProposal(BaseModel):
    title: str = Field(..., min_length=2, max_length=60)
    summary: str = Field(..., min_length=10, max_length=400)
    reason: str = Field(..., min_length=10, max_length=400)
    steps: list[str] = Field(..., min_length=1, max_length=6)


@dataclass
class MediationResult:
    proposal: dict[str, Any]
    privacy_audit: dict[str, Any] = field(default_factory=dict)
    workflow_meta: dict[str, Any] = field(default_factory=dict)


def _extract_private_texts(briefs: Any, revision_feedback: str = "") -> list[str]:
    """Collect ONLY unshared private texts that must never be echoed verbatim.

    - Confirmed public `approved_brief` and peer-shared originals (`share_with_peer=True`
      and `share_original=True`) are intentionally shareable constraints and MUST NOT
      trigger false-positive 8-gram verbatim blocks.
    - Unshared `private_original` / `original_brief`, single-party `revision_feedback`,
      and plain legacy string briefs remain strictly protected.
    """
    texts: list[str] = []
    if isinstance(briefs, list):
        for item in briefs:
            if isinstance(item, str) and item.strip():
                texts.append(item.strip())
            elif isinstance(item, dict):
                share_with_peer = bool(item.get("share_with_peer"))
                share_original = bool(item.get("share_original"))
                has_confirmed_public = any(
                    isinstance(item.get(k), str) and str(item.get(k)).strip()
                    for k in ("approved_brief", "brief", "content", "text")
                )
                for priv_key in ("private_original", "original_brief", "private_draft"):
                    val = item.get(priv_key)
                    if isinstance(val, str) and val.strip():
                        if not (share_with_peer and share_original):
                            texts.append(val.strip())
                if not has_confirmed_public:
                    draft_val = item.get("draft")
                    if isinstance(draft_val, str) and draft_val.strip():
                        texts.append(draft_val.strip())
    if isinstance(revision_feedback, str) and revision_feedback.strip():
        texts.append(revision_feedback.strip())
    return texts


class SanitizeBriefsComponent(WorkflowComponent):
    """Stage 1: Anonymize and normalize multi-party inputs with explicit share visibility."""

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        briefs = inputs.get("briefs") or []
        shared_facts = inputs.get("shared_facts") or []
        revision_feedback = str(inputs.get("revision_feedback") or "").strip()

        raw_private = _extract_private_texts(briefs, revision_feedback=revision_feedback)
        perspectives: list[dict[str, Any]] = []
        if isinstance(briefs, list):
            for idx, item in enumerate(briefs, start=1):
                if isinstance(item, dict):
                    entry: dict[str, Any] = {
                        "perspective": f"视角 {idx}",
                        "needs_summary": str(
                            item.get("approved_brief")
                            or item.get("brief")
                            or item.get("content")
                            or item.get("text")
                            or ""
                        ).strip(),
                        "communication_signals": item.get("communication_signals") or [],
                    }
                    original_val = str(
                        item.get("private_original")
                        or item.get("original_brief")
                        or item.get("private_draft")
                        or ""
                    ).strip()
                    if original_val:
                        if bool(item.get("share_with_peer")) and bool(item.get("share_original")):
                            entry["shared_original"] = original_val
                        else:
                            entry["private_context_only"] = original_val
                    perspectives.append(entry)
                elif isinstance(item, str):
                    perspectives.append({"perspective": f"视角 {idx}", "needs_summary": item.strip()})

        facts = [
            str(f.get("content") if isinstance(f, dict) else f).strip()
            for f in (shared_facts if isinstance(shared_facts, list) else [])
            if str(f.get("content") if isinstance(f, dict) else f).strip()
        ]
        payload: dict[str, Any] = {"perspectives": perspectives, "shared_facts": facts[:8]}
        if revision_feedback:
            payload["revision_feedback"] = revision_feedback
        return {
            "mediator_prompt_json": json.dumps(payload, ensure_ascii=False, indent=2),
            "raw_private_texts": raw_private,
        }


class NeutralMediateComponent(WorkflowComponent):
    """Stage 2 + 3: Generate balanced proposal and auto-redact if privacy audit flags a leak."""

    def __init__(self, model: Any) -> None:
        super().__init__()
        self._model = model

    async def _call(self, prompt_text: str, extra_instruction: str = "") -> dict[str, Any]:
        sys_prompt = _SYSTEM_PROMPT + (f"\n\n【补充脱敏约束】\n{extra_instruction}" if extra_instruction else "")
        resp = await self._model.invoke(
            [
                SystemMessage(content=sys_prompt),
                UserMessage(content=f"请基于以下各方授权信息，给出客观中立的平衡提案：\n{prompt_text}"),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            parsed = json.loads(getattr(resp, "content", "") or "{}")
        return MediationProposal.model_validate(parsed).model_dump()

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        prompt_json = str(inputs.get("mediator_prompt_json") or "{}")
        raw_private = list(inputs.get("raw_private_texts") or [])

        try:
            proposal = await self._call(prompt_json)
        except (ValidationError, ValueError, RuntimeError):
            proposal = {
                "title": "先用两周试行一份折中方案",
                "summary": "各方都看重互相尊重与可执行节奏，建议先试行一个低压力的折中安排，再按实际体验微调。",
                "reason": "将一次性决定拆成可回退的短期试行，可以同时兼顾效率与安全感。",
                "steps": [
                    "约定本周内留出 30 分钟同步各自最在意的 2 个边界",
                    "按折中节奏试行一次，两周后复盘决定是否延续",
                ],
            }

        def _blob(p: dict[str, Any]) -> str:
            return "\n".join([p["title"], p["summary"], p["reason"], *p["steps"]])

        audit = audit_mediation_output(_blob(proposal), raw_private)
        rewrote = False
        if not audit.passed:
            rewrote = True
            try:
                proposal = await self._call(
                    prompt_json,
                    extra_instruction=(
                        f"上一次草稿触发了隐私检查（{', '.join(audit.violations)}）。"
                        "请彻底改写，用 100% 抽象的共同视角重写，绝不复述原句、绝不归因到某一方。"
                    ),
                )
                audit = audit_mediation_output(_blob(proposal), raw_private)
            except Exception:
                pass

        return {
            "proposal": proposal,
            "privacy_passed": audit.passed,
            "privacy_violations": audit.violations,
            "privacy_rewrote": rewrote,
        }


class NeutralPrivacyMediatorExpert:
    """Reusable standalone openJiuwen Expert wrapping the 4-stage mediation Workflow."""

    def __init__(
        self,
        *,
        model: Any | None = None,
        api_key: str = "",
        api_base: str = "https://api.deepseek.com/v1",
        model_name: str = "deepseek-chat",
    ) -> None:
        if model is not None:
            self._model = model
        else:
            self._model = Model(
                model_client_config=ModelClientConfig(
                    client_provider="OpenAI",
                    api_key=api_key,
                    api_base=api_base,
                    timeout=90.0,
                ),
                model_config=ModelRequestConfig(
                    model=model_name,
                    temperature=0.35,
                    max_tokens=1500,
                ),
            )

    def build_workflow(self) -> Workflow:
        flow = Workflow(
            card=WorkflowCard(
                id="neutral_privacy_mediator_v1",
                name="neutral-privacy-mediator",
                version="1.1.0",
                description="客观第三方隐私守护型中立调解工作流（支持公开确认稿/授权原稿与未共享私密原稿分层审计）",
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
            NeutralMediateComponent(self._model),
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

    async def mediate(
        self,
        *,
        briefs: list[dict[str, Any] | str],
        shared_facts: list[dict[str, Any] | str] | None = None,
        revision_feedback: str = "",
    ) -> MediationResult:
        flow = self.build_workflow()
        wf_session = create_workflow_session(session_id=f"med_{uuid.uuid4().hex[:10]}")
        res = await flow.invoke(
            inputs={
                "briefs": briefs,
                "shared_facts": shared_facts or [],
                "revision_feedback": revision_feedback,
            },
            session=wf_session,
        )
        payload = res.result.get("output") if isinstance(res.result, dict) else {}
        if not isinstance(payload, dict) or "proposal" not in payload:
            payload = res.result if isinstance(res.result, dict) else {}
        return MediationResult(
            proposal=payload.get("proposal") or {},
            privacy_audit={
                "passed": bool(payload.get("privacy_passed", False)),
                "violations": list(payload.get("privacy_violations") or []),
                "rewrote_for_privacy": bool(payload.get("privacy_rewrote", False)),
            },
            workflow_meta={
                "engine": "openjiuwen.Workflow",
                "workflow_id": "neutral_privacy_mediator_v1",
                "state": str(getattr(res, "state", WorkflowExecutionState.COMPLETED)),
            },
        )
