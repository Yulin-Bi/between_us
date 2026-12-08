"""Standalone Cross-Domain Longitudinal Recap & Self-Evolving Feedback Skill on openJiuwen."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from openjiuwen.core.context_engine import ModelContext, TiktokenCounter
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

_RECAP_SYSTEM_PROMPT = """你是一位温和、克制的个人成长与情绪复盘写信助手。
请阅读用户授权的「生活备忘/待办」「情绪记录」「过往多期复盘」与「个人长期记忆」，写一封有跨维度洞察和纵向连续性的复盘来信。

【原则】
1. 跨维度关联：当生活负荷与情绪变化存在真实关联时温和指出，无关联不硬凑。
2. 纵向连续性：对照过往多期复盘看到微小变化或重复节律，不只复述流水账。
3. 低压力陪伴语气：像朋友写的明信片，不说教、不下病理诊断标签。
4. 遵守「策略偏好规则（strategy_rules）」中已演化出的语气与时机偏好。

【严格输出 JSON】
{
  "title": "不超过 24 字的温暖标题",
  "summary": "100~260 字的复盘正文",
  "advice": "40~120 字的一条低压力下周期小建议",
  "cross_domain_connections": ["不超过 60 字的跨维度观察"],
  "longitudinal_trend": "不超过 80 字的跨周期趋势判断"
}
只返回合法 JSON。
"""


class RecapLetterModel(BaseModel):
    title: str = Field(..., min_length=2, max_length=48)
    summary: str = Field(..., min_length=20, max_length=600)
    advice: str = Field(..., min_length=8, max_length=240)
    cross_domain_connections: list[str] = Field(default_factory=list, max_length=4)
    longitudinal_trend: str = Field(default="", max_length=160)


@dataclass
class LongitudinalRecapResult:
    letter: dict[str, Any]
    token_budget: dict[str, Any] = field(default_factory=dict)
    workflow_meta: dict[str, Any] = field(default_factory=dict)


def trim_records_to_budget(
    records: list[Any],
    *,
    counter: TiktokenCounter,
    max_tokens: int,
) -> tuple[list[Any], int]:
    kept: list[Any] = []
    used = 0
    for rec in records:
        cost = counter.count(json.dumps(rec, ensure_ascii=False))
        if used + cost > max_tokens and kept:
            break
        kept.append(rec)
        used += cost
    return kept, used


class AssembleBudgetedContextComponent(WorkflowComponent):
    """Stage 1: Token-budgeted assembly across memos, emotions, multi-period history & rules."""

    def __init__(self, max_input_tokens: int = 3600) -> None:
        super().__init__()
        self._max_tokens = max_input_tokens
        self._counter = TiktokenCounter("gpt-4")

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        memos = list(inputs.get("memos") or [])
        emotions = list(inputs.get("emotions") or [])
        prev = list(inputs.get("previous_reviews") or [])[:4]
        memories = list(inputs.get("confirmed_memories") or [])[:8]
        rules = list(inputs.get("strategy_rules") or [])[:6]

        kept_m, tok_m = trim_records_to_budget(memos, counter=self._counter, max_tokens=int(self._max_tokens * 0.40))
        kept_e, tok_e = trim_records_to_budget(emotions, counter=self._counter, max_tokens=int(self._max_tokens * 0.35))
        kept_p, tok_p = trim_records_to_budget(prev, counter=self._counter, max_tokens=int(self._max_tokens * 0.15))
        kept_mem, tok_mem = trim_records_to_budget(memories, counter=self._counter, max_tokens=int(self._max_tokens * 0.10))

        payload = {
            "period_label": str(inputs.get("period_label") or "最近周期"),
            "memos": kept_m,
            "emotions": kept_e,
            "previous_reviews": kept_p,
            "confirmed_memories": kept_mem,
            "strategy_rules": rules,
        }
        return {
            "prompt_json": json.dumps(payload, ensure_ascii=False, indent=2),
            "token_budget": {
                "max_tokens": self._max_tokens,
                "used_tokens": tok_m + tok_e + tok_p + tok_mem,
                "memo_count": len(kept_m),
                "emotion_count": len(kept_e),
                "previous_review_count": len(kept_p),
            },
        }


class GenerateRecapComponent(WorkflowComponent):
    """Stage 2: Generate structured longitudinal recap via openJiuwen Model + JsonOutputParser."""

    def __init__(self, model: Any) -> None:
        super().__init__()
        self._model = model

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        prompt_json = str(inputs.get("prompt_json") or "{}")
        resp = await self._model.invoke(
            [
                SystemMessage(content=_RECAP_SYSTEM_PROMPT),
                UserMessage(content=f"请基于以下跨维度与多周期记录生成复盘来信：\n{prompt_json}"),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            parsed = json.loads(getattr(resp, "content", "") or "{}")
        letter = RecapLetterModel.model_validate(parsed).model_dump()
        return {"letter": letter}


class LongitudinalRecapSkill:
    """Reusable openJiuwen Skill runner for cross-domain longitudinal recaps."""

    def __init__(
        self,
        *,
        model: Any | None = None,
        api_key: str = "",
        api_base: str = "https://api.deepseek.com/v1",
        model_name: str = "deepseek-chat",
        max_input_tokens: int = 3600,
    ) -> None:
        self._max_input_tokens = max_input_tokens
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
                    temperature=0.45,
                    max_tokens=1600,
                ),
            )

    def build_workflow(self) -> Workflow:
        flow = Workflow(
            card=WorkflowCard(
                id="longitudinal_life_recap_skill_v1",
                name="longitudinal-life-recap",
                version="1.0.0",
                description="跨维度多周期纵向复盘与低压力建议工作流",
            )
        )
        flow.set_start_comp(
            "start",
            Start(),
            inputs_schema={
                "period_label": "${period_label}",
                "memos": "${memos}",
                "emotions": "${emotions}",
                "previous_reviews": "${previous_reviews}",
                "confirmed_memories": "${confirmed_memories}",
                "strategy_rules": "${strategy_rules}",
            },
        )
        flow.add_workflow_comp(
            "assemble",
            AssembleBudgetedContextComponent(max_input_tokens=self._max_input_tokens),
            inputs_schema={
                "period_label": "${start.period_label}",
                "memos": "${start.memos}",
                "emotions": "${start.emotions}",
                "previous_reviews": "${start.previous_reviews}",
                "confirmed_memories": "${start.confirmed_memories}",
                "strategy_rules": "${start.strategy_rules}",
            },
        )
        flow.add_workflow_comp(
            "generate",
            GenerateRecapComponent(self._model),
            inputs_schema={"prompt_json": "${assemble.prompt_json}"},
        )
        flow.set_end_comp(
            "end",
            End(),
            inputs_schema={
                "letter": "${generate.letter}",
                "token_budget": "${assemble.token_budget}",
            },
        )
        flow.add_connection("start", "assemble")
        flow.add_connection("assemble", "generate")
        flow.add_connection("generate", "end")
        return flow

    async def generate_recap(
        self,
        *,
        period_label: str = "最近周期",
        memos: list[dict[str, Any]] | None = None,
        emotions: list[dict[str, Any]] | None = None,
        previous_reviews: list[dict[str, Any]] | None = None,
        confirmed_memories: list[str] | None = None,
        strategy_rules: list[str] | None = None,
    ) -> LongitudinalRecapResult:
        flow = self.build_workflow()
        wf_session = create_workflow_session(session_id=f"recap_{uuid.uuid4().hex[:10]}")
        res = await flow.invoke(
            inputs={
                "period_label": period_label,
                "memos": memos or [],
                "emotions": emotions or [],
                "previous_reviews": previous_reviews or [],
                "confirmed_memories": confirmed_memories or [],
                "strategy_rules": strategy_rules or [],
            },
            session=wf_session,
        )
        payload = res.result.get("output") if isinstance(res.result, dict) else {}
        if not isinstance(payload, dict) or "letter" not in payload:
            payload = res.result if isinstance(res.result, dict) else {}
        return LongitudinalRecapResult(
            letter=payload.get("letter") or {},
            token_budget=payload.get("token_budget") or {},
            workflow_meta={
                "engine": "openjiuwen.Workflow",
                "workflow_id": "longitudinal_life_recap_skill_v1",
                "state": str(getattr(res, "state", WorkflowExecutionState.COMPLETED)),
            },
        )
