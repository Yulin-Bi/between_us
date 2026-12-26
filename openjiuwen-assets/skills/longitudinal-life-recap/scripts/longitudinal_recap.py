"""Standalone Cross-Domain Longitudinal Recap & Self-Evolving Feedback Skill on openJiuwen (v1.1.0).

Features:
- Zero-LLM Chinese-aware extractive L0/L1/L2 layered summarization preserving late correction clauses.
- Graceful `L2 -> L1 -> L0` token-budgeted packing (`TiktokenCounter`) lifting rigid 4-recap / 8-memory caps.
- Exact-set `{id, version}` source fingerprint cache (`ProfileSummaryCache`) for instant invalidation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any, Mapping, Sequence
import uuid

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

_SENTENCE_SEPS: tuple[str, ...] = ("。", "！", "？", ".", "!", "?", "\n")
_CLAUSE_SEPS: tuple[str, ...] = ("。", "！", "？", ".", "!", "?", "；", ";", "\n", "，", ",")
_CORRECTION_RE = re.compile(r"更正|修正|取消|作废|改为|改成|改到|不去了")
_WS_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]+")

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


@dataclass(frozen=True)
class LayeredSummary:
    """Zero-LLM extractive L0 (headline) / L1 (correction-preserving summary) / L2 (full)."""

    l0: str
    l1: str
    l2: str
    compressed: bool


def _normalize_text(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    lines = [_WS_COLLAPSE_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def first_sentence(content: str, *, fallback_chars: int = 80) -> str:
    """Scan all CJK/ASCII terminators simultaneously to extract the earliest sentence."""
    cleaned = _normalize_text(content)
    if not cleaned:
        return ""
    earliest = -1
    for sep in _SENTENCE_SEPS:
        idx = cleaned.find(sep)
        if idx >= 0 and (earliest == -1 or idx < earliest):
            earliest = idx
    if earliest >= 0:
        cand = cleaned[: earliest + 1].strip()
        if len(cand) <= fallback_chars:
            return cand
    return cleaned[: max(1, fallback_chars - 1)].rstrip() + ("…" if len(cleaned) > fallback_chars else "")


def _clip_at_boundary(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text[: max(0, max_chars)]
    window = text[: max_chars - 1]
    min_cut = max(1, (max_chars - 1) // 2)
    best_cut = -1
    for sep in _CLAUSE_SEPS:
        idx = window.rfind(sep)
        if idx >= min_cut and idx > best_cut:
            best_cut = idx
    if best_cut >= min_cut:
        cand = window[: best_cut + 1].rstrip()
        if cand and cand[-1] not in ("。", "！", "？", ".", "!", "?") and len(cand) + 1 <= max_chars:
            return cand + "…"
        return cand
    return window.rstrip() + "…"


def _extract_correction_preserving(text: str, max_chars: int) -> str:
    """Extractive summary preserving late correction clauses (更正/改为/取消) when present."""
    if len(text) <= max_chars:
        return text
    if max_chars >= 96:
        last_corr = max((m.start() for m in _CORRECTION_RE.finditer(text)), default=-1)
        half = max_chars // 2
        if half - 36 <= last_corr < len(text) - half:
            edge = (max_chars - 2) // 3
            head = text[:edge].rstrip()
            mid_start = max(edge, last_corr - 8)
            mid = text[mid_start : mid_start + edge].strip()
            tail = text[-edge:].lstrip()
            return f"{head}…{mid}…{tail}"[:max_chars]
        if last_corr >= len(text) - half:
            head = _clip_at_boundary(text, max_chars // 2)
            tail_budget = max(24, max_chars - len(head) - 1)
            tail = text[-tail_budget:].lstrip()
            return f"{head}…{tail}"[:max_chars]
    return _clip_at_boundary(text, max_chars)


def build_layered_summary(
    text: str,
    *,
    min_compress_chars: int = 160,
    l0_chars: int = 64,
    l1_chars: int = 180,
) -> LayeredSummary:
    """Build deterministic L0/L1/L2 views with zero extra LLM calls."""
    cleaned = _normalize_text(text)
    if len(cleaned) < min_compress_chars:
        return LayeredSummary(l0=cleaned, l1=cleaned, l2=cleaned, compressed=False)
    l1 = _extract_correction_preserving(cleaned, min(l1_chars, len(cleaned) - 1))
    l0_raw = first_sentence(cleaned, fallback_chars=min(l0_chars, max(16, len(l1) - 1)))
    if len(l0_raw) >= len(l1):
        l0_raw = _clip_at_boundary(l1, max(16, len(l1) // 2))
    return LayeredSummary(l0=l0_raw, l1=l1, l2=cleaned, compressed=True)


def _render_record_at_layer(rec: Any, layer: str) -> Any:
    if layer == "L2":
        return rec
    if isinstance(rec, str):
        s = build_layered_summary(rec)
        return s.l1 if layer == "L1" else s.l0
    if isinstance(rec, Mapping):
        out = dict(rec)
        for key in ("summary", "content", "text"):
            val = out.get(key)
            if isinstance(val, str) and val.strip():
                s = build_layered_summary(val)
                out[key] = s.l1 if layer == "L1" else s.l0
        out["_layer"] = layer
        return out
    return rec


def pack_layered_records(
    records: Sequence[Any],
    *,
    counter: TiktokenCounter,
    max_tokens: int,
) -> tuple[list[Any], int, dict[str, int]]:
    """Gracefully pack records via L2 -> L1 -> L0 before dropping items."""
    if not records or max_tokens <= 0:
        return [], 0, {"L2": 0, "L1": 0, "L0": 0}

    # Try fitting all records at L2, then downgrade older tail items to L1, then L0, finally trim
    layers: list[str] = ["L2"] * len(records)
    rendered = [_render_record_at_layer(r, "L2") for r in records]
    costs = [counter.count(json.dumps(item, ensure_ascii=False)) for item in rendered]
    total = sum(costs)

    if total > max_tokens:
        for target_layer in ("L1", "L0"):
            for idx in range(len(records) - 1, -1, -1):
                if total <= max_tokens:
                    break
                if layers[idx] == target_layer:
                    continue
                cand = _render_record_at_layer(records[idx], target_layer)
                cand_cost = counter.count(json.dumps(cand, ensure_ascii=False))
                if cand_cost < costs[idx]:
                    total -= costs[idx] - cand_cost
                    rendered[idx] = cand
                    costs[idx] = cand_cost
                    layers[idx] = target_layer

    kept: list[Any] = []
    used = 0
    counts = {"L2": 0, "L1": 0, "L0": 0}
    for item, cost, layer in zip(rendered, costs, layers):
        if used + cost > max_tokens and kept:
            break
        kept.append(item)
        used += cost
        counts[layer] += 1
    return kept, used, counts


def trim_records_to_budget(
    records: list[Any],
    *,
    counter: TiktokenCounter,
    max_tokens: int,
) -> tuple[list[Any], int]:
    """Backward-compatible wrapper performing L2 -> L1 -> L0 budgeted packing."""
    kept, used, _ = pack_layered_records(records, counter=counter, max_tokens=max_tokens)
    return kept, used


def compute_source_fingerprint(sources: Sequence[Mapping[str, Any]]) -> str:
    """Compute exact-set `{id, version}` SHA-256 fingerprint for cache invalidation."""
    pairs = sorted(
        (str(row.get("id") or row.get("memory_id") or ""), str(row.get("version", 1)))
        for row in sources
        if isinstance(row, Mapping)
    )
    raw = json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class ProfileSummaryCache:
    """Source-version-bound summary cache that invalidates immediately on any edit or revoke."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, str]] = {}

    def get(self, owner_id: str, sources: Sequence[Mapping[str, Any]]) -> str | None:
        entry = self._store.get(owner_id)
        if entry is None:
            return None
        fp, summary = entry
        if fp != compute_source_fingerprint(sources):
            self._store.pop(owner_id, None)
            return None
        return summary

    def put(self, owner_id: str, sources: Sequence[Mapping[str, Any]], summary: str) -> str:
        fp = compute_source_fingerprint(sources)
        self._store[owner_id] = (fp, summary)
        return fp


class AssembleBudgetedContextComponent(WorkflowComponent):
    """Stage 1: Layered L2->L1->L0 token-budgeted assembly across memos, emotions, history & rules."""

    def __init__(self, max_input_tokens: int = 3600) -> None:
        super().__init__()
        self._max_tokens = max_input_tokens
        self._counter = TiktokenCounter("gpt-4")

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        memos = list(inputs.get("memos") or [])
        emotions = list(inputs.get("emotions") or [])
        prev = list(inputs.get("previous_reviews") or [])
        memories = list(inputs.get("confirmed_memories") or [])
        rules = list(inputs.get("strategy_rules") or [])[:8]

        kept_m, tok_m, lay_m = pack_layered_records(memos, counter=self._counter, max_tokens=int(self._max_tokens * 0.35))
        kept_e, tok_e, lay_e = pack_layered_records(emotions, counter=self._counter, max_tokens=int(self._max_tokens * 0.30))
        kept_p, tok_p, lay_p = pack_layered_records(prev, counter=self._counter, max_tokens=int(self._max_tokens * 0.20))
        kept_mem, tok_mem, lay_mem = pack_layered_records(memories, counter=self._counter, max_tokens=int(self._max_tokens * 0.15))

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
                "confirmed_memory_count": len(kept_mem),
                "layer_breakdown": {
                    "memos": lay_m,
                    "emotions": lay_e,
                    "previous_reviews": lay_p,
                    "confirmed_memories": lay_mem,
                },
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
    """Reusable openJiuwen Skill runner for layered cross-domain longitudinal recaps."""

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
                id="longitudinal_life_recap_skill_v1_1",
                name="longitudinal-life-recap",
                version="1.1.0",
                description="跨维度多周期 L0/L1/L2 分层纵向复盘与低压力建议工作流",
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
                "workflow_id": "longitudinal_life_recap_skill_v1_1",
                "state": str(getattr(res, "state", WorkflowExecutionState.COMPLETED)),
            },
        )
