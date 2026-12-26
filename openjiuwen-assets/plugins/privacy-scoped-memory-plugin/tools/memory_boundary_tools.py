"""openJiuwen LocalFunction tools exposed by `privacy-scoped-memory-plugin` (v1.2.0)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from openjiuwen.core.foundation.tool import LocalFunction, ToolCard

# Support direct import whether mounted as a Hub plugin directory or Python package
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from rails.privacy_firewall_rail import (  # noqa: E402
    IMPORTANCE_DECAY_PROFILES,
    DecayPolicy,
    ScopedMemoryRecord,
    audit_private_disclosure,
    plan_forget_batch,
)


def build_privacy_memory_tools() -> list[LocalFunction]:
    """Return ready-to-register openJiuwen LocalFunction tools for privacy governance."""

    async def tool_audit_disclosure(
        public_text: str,
        private_sources: list[str] | None = None,
        block_attribution: bool = True,
        block_credentials: bool = True,
    ) -> str:
        res = audit_private_disclosure(
            public_text,
            private_sources or [],
            block_attribution=block_attribution,
            block_credentials=block_credentials,
        )
        return json.dumps(
            {
                "passed": res.passed,
                "violations": res.violations,
                "redacted_snippets": res.redacted_snippets,
            },
            ensure_ascii=False,
        )

    async def tool_score_memory_decay(
        age_days: float,
        confirmed: bool = False,
        memory_kind: str = "pattern",
        half_life_days: float = 45.0,
        importance_category: str | None = None,
    ) -> str:
        policy = DecayPolicy(inferred_half_life_days=half_life_days)
        kind: Any = (
            memory_kind
            if memory_kind in ("preference", "pattern", "episodic", "shared_fact")
            else "pattern"
        )
        cat = (importance_category or "").strip().lower() or None
        weight = policy.compute_weight(
            age_days=age_days,
            confirmed=confirmed,
            memory_kind=kind,
            importance_category=cat,
        )
        return json.dumps(
            {
                "age_days": age_days,
                "confirmed": confirmed,
                "memory_kind": kind,
                "importance_category": cat if cat in IMPORTANCE_DECAY_PROFILES else None,
                "decay_weight": round(weight, 4),
            },
            ensure_ascii=False,
        )

    async def tool_plan_forget_batch(
        owner_id: str,
        query_terms: list[str],
        records: list[dict[str, Any]],
    ) -> str:
        parsed = [
            ScopedMemoryRecord(
                memory_id=str(row.get("memory_id") or row.get("id") or f"m{idx}"),
                content=str(row.get("content") or ""),
                scope_type="shared" if row.get("scope_type") == "shared" else "personal",
                owner_id=str(row.get("owner_id") or ""),
                space_id=str(row["space_id"]) if row.get("space_id") else None,
                memory_kind=(
                    row["memory_kind"]
                    if row.get("memory_kind") in ("preference", "pattern", "episodic", "shared_fact")
                    else "pattern"
                ),
                track=(
                    row["track"]
                    if row.get("track") in ("chat", "inferred", "shared_fact", "preference")
                    else "chat"
                ),
                revoked=bool(row.get("revoked", False)),
            )
            for idx, row in enumerate(records, 1)
            if isinstance(row, dict)
        ]
        plan = plan_forget_batch(parsed, owner_id=owner_id, query_terms=query_terms)
        return json.dumps(
            {
                "delete_ids": plan.delete_ids,
                "delete_by_track": plan.delete_by_track,
                "blocked_shared_ids": plan.blocked_shared_ids,
                "blocked_cross_user_ids": plan.blocked_cross_user_ids,
            },
            ensure_ascii=False,
        )

    return [
        LocalFunction(
            card=ToolCard(
                id="audit_privacy_disclosure",
                name="audit_privacy_disclosure",
                description="校验对外输出文本是否泄漏任何私密原文片段、归因指代、S3 强凭证、UUID 或内部字段。",
                input_params={
                    "type": "object",
                    "properties": {
                        "public_text": {"type": "string", "description": "待发布的公共输出文本"},
                        "private_sources": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "受保护的私密原文列表",
                        },
                        "block_attribution": {
                            "type": "boolean",
                            "description": "是否拦截「一方提到/对方抱怨」等归因指代",
                            "default": True,
                        },
                        "block_credentials": {
                            "type": "boolean",
                            "description": "是否拦截云密钥、JWT、银行卡号（Luhn）与 18 位身份证号等强凭证",
                            "default": True,
                        },
                    },
                    "required": ["public_text"],
                },
            ),
            func=tool_audit_disclosure,
        ),
        LocalFunction(
            card=ToolCard(
                id="score_memory_decay",
                name="score_memory_decay",
                description="按 4 档离散重要性半衰期衰减策略计算记忆有效权重（identity/rule 365天、preference/relation 120天、knowledge/default 45天、transient 14天）。",
                input_params={
                    "type": "object",
                    "properties": {
                        "age_days": {"type": "number", "description": "记忆距今天数"},
                        "confirmed": {"type": "boolean", "description": "是否已获用户确认"},
                        "memory_kind": {
                            "type": "string",
                            "enum": ["preference", "pattern", "episodic", "shared_fact"],
                        },
                        "importance_category": {
                            "type": "string",
                            "enum": ["identity", "rule", "preference", "relation", "knowledge", "default", "transient"],
                            "description": "离散重要性类别，缺省时回退到 half_life_days 参数",
                        },
                        "half_life_days": {"type": "number", "default": 45.0},
                    },
                    "required": ["age_days"],
                },
            ),
            func=tool_score_memory_decay,
        ),
        LocalFunction(
            card=ToolCard(
                id="plan_atomic_forget_batch",
                name="plan_atomic_forget_batch",
                description="规划跨轨原子遗忘批次：同时清理命中的本人聊天记忆与离线画像记忆，同时硬拦截共享事实与他人的个人记忆。",
                input_params={
                    "type": "object",
                    "properties": {
                        "owner_id": {"type": "string", "description": "发起遗忘请求的当前用户 ID"},
                        "query_terms": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "待遗忘的主题关键词列表",
                        },
                        "records": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "候选记忆记录列表",
                        },
                    },
                    "required": ["owner_id", "query_terms", "records"],
                },
            ),
            func=tool_plan_forget_batch,
        ),
    ]
