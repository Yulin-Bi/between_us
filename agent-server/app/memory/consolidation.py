"""Unified Cross-Source Memory Consolidation powered by openJiuwen Model + MemUpdateChecker.

Upgrades the legacy `supabase/functions/memory-worker/` limitations:
1. Consolidates across ALL authorized sources in one pass:
   - `personal_items` (memos/todos)
   - `private_notes` (emotions)
   - `agent_messages` (personal assistant chat turns — previously excluded!)
2. Uses `openjiuwen.core.memory.manage.update.mem_update_checker.MemUpdateChecker` to perform
   semantic REDUNDANT / CONFLICTING checks against BOTH confirmed AND candidate memories
   (fixing the legacy exact-string-equality deduplication flaw).
3. Validates each extracted candidate individually (never discards an entire batch over 1 bad item).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage
from openjiuwen.core.memory.manage.update.mem_update_checker import MemUpdateChecker

from app.config import Settings
from app.llm import build_llm
from app.memory.dual_domain import DualDomainMemoryService

_EXTRACTOR_SYSTEM_PROMPT = """你是「知间（between us）」的个人长期记忆提炼器。
请综合阅读用户近期授权的「备忘/待办」「情绪记录」「私人助手对话」三类来源，提炼出最多 5 条值得长期记住的、稳定且具体的个人画像/习惯/偏好/重要经历。

【提炼原则】
1. 只提炼用户真实表达或跨记录反复出现的稳定模式，不臆测、不下心理诊断标签。
2. 允许跨来源综合（例如备忘里的连续加班 + 聊天里表达的疲惫 → 提炼一条关于精力节律的记忆）。
3. 每条记忆必须标注来自哪类来源（memo / emotion / chat / cross_source）以及简短依据摘录。
4. 严禁输出 UUID 或系统内部字段名。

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
    conflict_actions: list[dict[str, Any]] = field(default_factory=list)
    ltm_ingested: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


class MemoryConsolidationService:
    """Cross-source memory extractor + openJiuwen MemUpdateChecker conflict resolver."""

    def __init__(
        self,
        settings: Settings,
        memory_service: DualDomainMemoryService,
        *,
        llm_override: Any = None,
        checker_override: Any = None,
    ) -> None:
        self._settings = settings
        self._memory = memory_service
        self._llm_override = llm_override
        self._checker = checker_override or MemUpdateChecker()

    async def consolidate(
        self,
        *,
        user_id: str,
        memos: list[dict[str, Any]] | None = None,
        emotions: list[dict[str, Any]] | None = None,
        chat_messages: list[dict[str, Any]] | None = None,
        existing_memories: list[dict[str, Any]] | None = None,
        ingest_to_ltm: bool = False,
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

        llm = self._llm_override or build_llm(self._settings, temperature=0.2, max_tokens=1400)
        resp = await llm.invoke(
            [
                SystemMessage(content=_EXTRACTOR_SYSTEM_PROMPT),
                UserMessage(
                    content="请从以下跨来源记录中提炼长期记忆候选：\n"
                    + json.dumps(sources, ensure_ascii=False, indent=2)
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
        for idx, raw in enumerate(parsed.get("candidates") or []):
            try:
                item = ExtractedCandidate.model_validate(raw).model_dump()
                item["temp_id"] = f"new_{idx + 1}"
                valid_candidates.append(item)
            except Exception:
                continue

        # Run openJiuwen MemUpdateChecker against BOTH confirmed & existing memories
        conflict_actions: list[dict[str, Any]] = []
        existing_map = {
            str(m.get("id") or f"old_{i}"): str(m.get("content") or "").strip()
            for i, m in enumerate(existing_memories or [])
            if str(m.get("content") or "").strip()
        }
        new_map = {c["temp_id"]: c["content"] for c in valid_candidates}

        if new_map and existing_map:
            raw_actions = await self._checker.check(
                new_memories=new_map,
                old_memories=existing_map,
                base_chat_model=llm,
                retries=2,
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

        ltm_ingested = False
        if ingest_to_ltm and valid_candidates and self._memory.ltm_ready:
            combined = "\n".join(c["content"] for c in valid_candidates)
            ingest_res = await self._memory.ingest_personal_turn(
                user_id=user_id,
                session_id=f"consolidate_{uuid.uuid4().hex[:8]}",
                text=combined,
            )
            ltm_ingested = bool(ingest_res.get("ingested"))

        return ConsolidationResult(
            candidates=valid_candidates,
            conflict_actions=conflict_actions,
            ltm_ingested=ltm_ingested,
            meta={
                "engine": "openjiuwen.Model+MemUpdateChecker",
                "source_counts": {k: len(v) for k, v in sources.items()},
                "existing_compared": len(existing_map),
                "candidate_count": len(valid_candidates),
            },
        )
