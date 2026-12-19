"""Extract authorized candidates and resolve semantic conflicts with MemUpdateChecker.

The worker submits candidates to the ledger with their source revisions.
Only the confirmed ledger feeds the semantic vector store.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage
from openjiuwen.core.memory.manage.update.mem_update_checker import CheckResult, MemCheckItem, MemUpdateChecker

from app.config import Settings
from app.llm import build_llm

_EXTRACTOR_SYSTEM_PROMPT = """你是「知间（between us）」的个人长期记忆提炼器。
请综合阅读用户本周期**新增**的「备忘/待办」「情绪记录」「私人助手对话」三类来源，提炼出最多 3 条值得长期记住的、稳定且具体的个人画像/习惯/偏好/重要经历。

【提炼原则】
1. 只提炼用户真实表达或跨记录反复出现的稳定模式，不臆测、不下心理诊断标签。
2. 允许跨来源综合（例如备忘里的连续加班 + 聊天里表达的疲惫 → 提炼一条关于精力节律的记忆）。
3. **严格去重**：输入中已提供 `existing_memories`（已有确认记忆与待确认候选）。凡是语义已被已有记忆覆盖的内容，**严禁换个说法重复提炼**！如果没有真正有价值的新信息，请直接返回 `{"candidates": []}`。
4. 每条记忆必须标注来自哪类来源（memo / emotion / chat / cross_source）以及简短依据摘录。
5. 严禁输出 UUID 或系统内部字段名。

【严格输出 JSON 格式】
{
  "candidates": [
    {
      "memory_type": "habit_pattern | preference | emotional_trigger | life_goal | relationship_style",
      "content": "12~90 字的清晰记忆陈述（第二人称「你」或客观中性表述）",
      "source_kind": "memo | emotion | chat | cross_source",
      "evidence_quote": "来自原文的简短依据（<= 50 字）"
    }
  ]
}
如果没有值得沉淀的新记忆，返回 {"candidates": []}。只返回合法 JSON。
"""


def _char_bigrams(text: str) -> set[str]:
    cleaned = "".join(ch for ch in text.lower().strip() if ch.isalnum())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _is_near_duplicate(candidate_text: str, existing_texts: list[str], threshold: float = 0.60) -> bool:
    cand_bi = _char_bigrams(candidate_text)
    if not cand_bi:
        return True
    for ref in existing_texts:
        ref_bi = _char_bigrams(ref)
        if not ref_bi:
            continue
        union = len(cand_bi | ref_bi)
        if union > 0 and (len(cand_bi & ref_bi) / union) >= threshold:
            return True
    return False


class ExtractedCandidate(BaseModel):
    memory_type: Literal[
        "habit_pattern",
        "preference",
        "emotional_trigger",
        "life_goal",
        "relationship_style",
    ]
    content: str = Field(..., min_length=8, max_length=120)
    source_kind: Literal["memo", "emotion", "chat", "cross_source"]
    evidence_quote: str = Field(default="", max_length=80)


@dataclass
class ConsolidationResult:
    candidates: list[dict[str, Any]] = field(default_factory=list)
    accepted_candidates: list[dict[str, Any]] = field(default_factory=list)
    conflict_actions: list[dict[str, Any]] = field(default_factory=list)
    checker_ran: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


class _CheckedComparisonModel:
    """Reject incomplete verdicts before the SDK reduces them to a lossy ADD list.

    openJiuwen 0.1.22 can return all ADD on parse failure, or no actions on
    malformed output. Both are otherwise valid outcomes. A RuntimeError leaves
    the source tickets with the worker for its normal deferred retry.
    """

    def __init__(self, model: Any, new: dict[str, str], old: dict[str, str]):
        self.model, self.new, self.old = model, new, old

    async def invoke(self, messages: list[dict[str, str]]) -> SimpleNamespace:
        instruction = (
            "请为每个新信息 ID 都返回一项判定，不得省略、重复或改写 ID。"
            "需要关联旧信息时只使用提供的旧信息 ID。返回完整的 JSON 数组。"
        )
        try:
            response = await self.model.invoke(messages=[{"role": "system", "content": instruction}, *messages])
            raw = response.content.strip()
            if raw.startswith("```") and raw.endswith("```"):
                raw = raw[3:-3].removeprefix("json").strip()
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list) or len(data) != len(self.new):
                raise ValueError
            items = [MemCheckItem.model_validate(row) for row in data]
            if {item.info_id for item in items} != self.new.keys():
                raise ValueError
            for item in items:
                if item.info_text.strip() != self.new[item.info_id].strip():
                    raise ValueError
                if bool(item.related_infos) != (item.result != CheckResult.NONE):
                    raise ValueError
                if not item.related_infos.keys() <= self.old.keys():
                    raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            # Do not include the model response or validation input in logs.
            raise RuntimeError("INVALID_MEMORY_COMPARISON") from None
        return SimpleNamespace(content=json.dumps(data, ensure_ascii=False))


class MemoryConsolidationService:
    """Cross-source memory extractor + openJiuwen MemUpdateChecker conflict resolver."""

    def __init__(
        self,
        settings: Settings,
        *,
        llm_override: Any = None,
        checker_override: Any = None,
    ) -> None:
        self._settings = settings
        self._llm_override = llm_override
        self._checker = checker_override or MemUpdateChecker()

    async def consolidate(
        self,
        *,
        memos: list[dict[str, Any]] | None = None,
        emotions: list[dict[str, Any]] | None = None,
        chat_messages: list[dict[str, Any]] | None = None,
        existing_memories: list[dict[str, Any]] | None = None,
        before_comparison: Callable[[], Awaitable[bool]] | None = None,
    ) -> ConsolidationResult:
        sources = {
            "memos": (memos or [])[:20],
            "emotions": (emotions or [])[:20],
            "chat_messages": (chat_messages or [])[:20],
        }
        if not any(sources.values()):
            return ConsolidationResult(
                meta={"engine": "openjiuwen.MemUpdateChecker", "skipped": "no_sources"}
            )

        existing_map = {
            str(m.get("id") or f"old_{i}"): str(m.get("content") or "").strip()
            for i, m in enumerate(existing_memories or [])
            if str(m.get("content") or "").strip()
        }
        prompt_payload = {
            **sources,
            "existing_memories": list(existing_map.values())[:25],
        }

        llm = self._llm_override or build_llm(self._settings, temperature=0.2, max_tokens=1400)
        resp = await llm.invoke(
            [
                SystemMessage(content=_EXTRACTOR_SYSTEM_PROMPT),
                UserMessage(
                    content="请从以下本周期新增记录中提炼长期记忆候选（已有记忆见 existing_memories，切勿换词重复）：\n"
                    + json.dumps(prompt_payload, ensure_ascii=False, indent=2)
                ),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            parsed = json.loads(getattr(resp, "content", "") or "{}")

        # Validate each candidate individually so one malformed entry never drops the whole batch
        valid_candidates: list[dict[str, Any]] = []
        seen_texts: list[str] = list(existing_map.values())
        raw_candidates = parsed.get("candidates") if isinstance(parsed, dict) else None
        if not isinstance(raw_candidates, list):
            raise ValueError("Malformed memory extraction result")
        parsed_count = 0
        for idx, raw in enumerate(raw_candidates):
            try:
                item = ExtractedCandidate.model_validate(raw).model_dump()
            except Exception:
                continue
            parsed_count += 1
            if _is_near_duplicate(item["content"], seen_texts):
                continue
            item["temp_id"] = f"new_{idx + 1}"
            valid_candidates.append(item)
            seen_texts.append(item["content"])
        if raw_candidates and not parsed_count:
            raise ValueError("No valid memory candidates in nonempty response")

        # Run openJiuwen MemUpdateChecker against BOTH confirmed & pending existing memories.
        # IMPORTANT: MemUpdateChecker.check() returns a WHITELIST of actions:
        #   - New non-redundant/conflicting memories appear with status=ADD (id=new_id)
        #   - Redundant new memories are OMITTED from the returned list!
        #   - Superseded old memories appear with status=DELETE (id=old_id)
        conflict_actions: list[dict[str, Any]] = []
        new_map = {c["temp_id"]: c["content"] for c in valid_candidates}
        checker_ran = False

        if new_map and existing_map:
            # Comparison is another model dispatch after a potentially long
            # extraction. The original grants may have been revoked meanwhile.
            if before_comparison is not None and await before_comparison() is not True:
                raise PermissionError("STALE_CONTEXT")
            checker_ran = True
            raw_actions = await self._checker.check(
                new_memories=new_map,
                old_memories=existing_map,
                base_chat_model=_CheckedComparisonModel(llm, new_map, existing_map),
                retries=1,
            )
            for act in raw_actions or []:
                status_obj = getattr(act, "status", None)
                action_str = (
                    getattr(status_obj, "value", str(status_obj))
                    if status_obj is not None
                    else str(getattr(act, "action", act))
                )
                conflict_actions.append(
                    {
                        "action": action_str,
                        "memory_id": getattr(act, "id", None),
                        "content": getattr(act, "memory", None) or getattr(act, "content", None),
                    }
                )

        if checker_ran:
            # Whitelist semantics: keep ONLY temp_ids explicitly approved with ADD
            add_new_ids = {
                str(act.get("memory_id") or "")
                for act in conflict_actions
                if str(act.get("action") or "").upper() == "ADD"
                and str(act.get("memory_id") or "") in new_map
            }
            accepted_candidates = [c for c in valid_candidates if c["temp_id"] in add_new_ids]
        else:
            accepted_candidates = list(valid_candidates)

        return ConsolidationResult(
            candidates=valid_candidates,
            accepted_candidates=accepted_candidates,
            conflict_actions=conflict_actions,
            checker_ran=checker_ran,
            meta={
                "engine": "openjiuwen.Model+MemUpdateChecker",
                "source_counts": {k: len(v) for k, v in sources.items()},
                "existing_compared": len(existing_map),
                "candidate_count": len(valid_candidates),
                "accepted_count": len(accepted_candidates),
            },
        )
