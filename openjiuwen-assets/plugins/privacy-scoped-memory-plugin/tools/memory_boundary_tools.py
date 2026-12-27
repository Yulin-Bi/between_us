"""openJiuwen LocalFunction tools exposed by `privacy-scoped-memory-plugin` (v1.3.0)."""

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
    MAX_TURN_MEMORY_OPS,
    PLUGIN_VERSION,
    DecayPolicy,
    DualDomainMemoryGuard,
    ScopedMemoryRecord,
    TurnBatchPlan,
    audit_private_disclosure,
    plan_forget_batch,
    plan_turn_batch,
)


def _parse_scoped_records(records: list[dict[str, Any]]) -> list[ScopedMemoryRecord]:
    parsed: list[ScopedMemoryRecord] = []
    for idx, row in enumerate(records, 1):
        if not isinstance(row, dict):
            continue
        raw_purposes = row.get("allowed_purposes")
        purposes = (
            tuple(str(p) for p in raw_purposes if isinstance(p, str) and p.strip())
            if isinstance(raw_purposes, (list, tuple))
            else ("personal_chat",)
        )
        parsed.append(
            ScopedMemoryRecord(
                memory_id=str(row.get("memory_id") or row.get("id") or f"m{idx}"),
                content=str(row.get("content") or ""),
                scope_type="shared" if row.get("scope_type") == "shared" else "personal",
                owner_id=str(row.get("owner_id") or ""),
                space_id=str(row["space_id"]) if row.get("space_id") else None,
                is_companion=bool(row.get("is_companion", False)),
                memory_kind=(
                    row["memory_kind"]
                    if row.get("memory_kind") in ("preference", "pattern", "episodic", "shared_fact")
                    else "pattern"
                ),
                confirmed=bool(row.get("confirmed", True)),
                revoked=bool(row.get("revoked", False)),
                superseded=bool(row.get("superseded", False)),
                importance_category=(
                    str(row["importance_category"]) if row.get("importance_category") else None
                ),
                track=(
                    row["track"]
                    if row.get("track") in ("chat", "inferred", "shared_fact", "preference")
                    else "chat"
                ),
                allowed_purposes=purposes or ("personal_chat",),
                base_score=float(row.get("base_score", 1.0)),
            )
        )
    return parsed


def build_privacy_memory_tools() -> list[LocalFunction]:
    """Return ready-to-register openJiuwen LocalFunction tools for privacy governance."""

    async def tool_audit_disclosure(
        public_text: str,
        private_sources: list[str] | None = None,
        allowed_texts: list[str] | None = None,
        block_attribution: bool = True,
        block_credentials: bool = True,
    ) -> str:
        res = audit_private_disclosure(
            public_text,
            private_sources or [],
            allowed_texts=allowed_texts or (),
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
        active_space_id: str | None = None,
    ) -> str:
        parsed = _parse_scoped_records(records)
        plan = plan_forget_batch(
            parsed,
            owner_id=owner_id,
            query_terms=query_terms,
            active_space_id=active_space_id,
        )
        return json.dumps(
            {
                "delete_ids": plan.delete_ids,
                "delete_by_track": plan.delete_by_track,
                "blocked_shared_ids": plan.blocked_shared_ids,
                "blocked_cross_user_ids": plan.blocked_cross_user_ids,
                "blocked_other_space_ids": plan.blocked_other_space_ids,
            },
            ensure_ascii=False,
        )

    async def tool_filter_scoped_memories(
        viewer_id: str,
        purpose: str,
        records: list[dict[str, Any]],
        active_space_id: str | None = None,
        allow_unconfirmed: bool = False,
        top_k: int = 8,
    ) -> str:
        guard = DualDomainMemoryGuard(DecayPolicy())
        parsed = _parse_scoped_records(records)
        result = guard.filter_for_context(
            parsed,
            viewer_id=viewer_id,
            purpose=purpose,
            active_space_id=active_space_id,
            allow_unconfirmed=allow_unconfirmed,
            top_k=top_k,
        )
        return json.dumps(
            {
                "allowed": result.allowed,
                "blocked_count": result.blocked_count,
                "blocked_reasons": result.blocked_reasons,
            },
            ensure_ascii=False,
        )

    async def tool_plan_turn_batch(
        ops: list[dict[str, Any]],
        max_ops: int = MAX_TURN_MEMORY_OPS,
        existing_records: list[dict[str, Any]] | None = None,
        owner_id: str | None = None,
        active_space_id: str | None = None,
    ) -> str:
        parsed_existing = _parse_scoped_records(existing_records) if existing_records else None
        plan = plan_turn_batch(
            ops,
            max_ops=max_ops,
            existing_records=parsed_existing,
            owner_id=owner_id,
            active_space_id=active_space_id,
        )
        return json.dumps(
            {
                "accepted": plan.accepted,
                "rejected": plan.rejected,
                "skipped_duplicates": plan.skipped_duplicates,
            },
            ensure_ascii=False,
        )

    return [
        LocalFunction(
            card=ToolCard(
                id="audit_privacy_disclosure",
                name="audit_privacy_disclosure",
                description="校验对外输出文本是否泄漏任何私密原文片段（支持 allowed_texts 白名单差集）、归因指代（放行对称条件句）、S3 强凭证、UUID 或内部字段。",
                input_params={
                    "type": "object",
                    "properties": {
                        "public_text": {"type": "string", "description": "待发布的公共输出文本"},
                        "private_sources": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "受保护的私密原文列表",
                        },
                        "allowed_texts": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "已获授权可公开的文本白名单，用于差集豁免避免公开确认稿误报",
                        },
                        "block_attribution": {
                            "type": "boolean",
                            "description": "是否拦截「一方提到/对方抱怨」等归因指代（放行「如果一方需要…可顺延」类对称条件条款）",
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
                description="规划跨轨原子遗忘批次：同时清理命中的本人聊天记忆与离线画像记忆，同时硬拦截共享事实、他人个人记忆及其他双人空间记忆。",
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
                        "active_space_id": {
                            "type": "string",
                            "description": "可选当前空间 ID，用于启用 2A 空间边界校验",
                        },
                    },
                    "required": ["owner_id", "query_terms", "records"],
                },
            ),
            func=tool_plan_forget_batch,
        ),
        LocalFunction(
            card=ToolCard(
                id="filter_scoped_memories",
                name="filter_scoped_memories",
                description="按 2A 分层隔离规则过滤可进入上下文的记忆：个人陪伴空间记忆（is_companion=true）对本人全空间可见，双人空间聊天记忆锁死本空间，严禁跨账号读取。",
                input_params={
                    "type": "object",
                    "properties": {
                        "viewer_id": {"type": "string", "description": "当前会话查看者账号 ID"},
                        "purpose": {"type": "string", "description": "当前调用用途标识"},
                        "records": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "候选记忆列表（支持 scope_type、owner_id、space_id、is_companion 等字段）",
                        },
                        "active_space_id": {"type": "string", "description": "当前所在空间 ID"},
                        "allow_unconfirmed": {"type": "boolean", "default": False},
                        "top_k": {"type": "integer", "default": 8},
                    },
                    "required": ["viewer_id", "purpose", "records"],
                },
            ),
            func=tool_filter_scoped_memories,
        ),
        LocalFunction(
            card=ToolCard(
                id="plan_turn_memory_batch",
                name="plan_turn_memory_batch",
                description="规划单轮最多 3 条原子记忆操作（remember/update/forget），自动去重同一 target_id 与重复 content，单条凭据命中独立拦截不连坐其余合法操作。",
                input_params={
                    "type": "object",
                    "properties": {
                        "ops": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "待规划的单轮记忆操作列表",
                        },
                        "max_ops": {
                            "type": "integer",
                            "default": MAX_TURN_MEMORY_OPS,
                            "description": "单轮最多允许的独立操作数（默认 3）",
                        },
                        "existing_records": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "可选已有记忆列表，用于校验跨账号、共享事实与 2A 跨空间只读约束",
                        },
                        "owner_id": {"type": "string", "description": "可选当前用户 ID"},
                        "active_space_id": {"type": "string", "description": "可选当前空间 ID"},
                    },
                    "required": ["ops"],
                },
            ),
            func=tool_plan_turn_batch,
        ),
    ]
