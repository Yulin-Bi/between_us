"""Hybrid lexical+semantic+alias recall ranker and verbatim-evidence memory verifier."""

from __future__ import annotations

import re
from typing import Any, AsyncIterator
import unicodedata

from openjiuwen.core.foundation.tool import Tool, ToolCard

_QUERY_PUNCTUATION = " \t\r\n，,。！？!?；;"
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_VALID_MEMORY_TYPES = frozenset(
    {"habit_pattern", "preference", "emotional_trigger", "life_goal", "relationship_style"}
)
_VALID_DECISIONS = frozenset({"new", "redundant", "conflicting"})


def recall_topic(query: str) -> str:
    """Trim surrounding punctuation without stripping meaningful words."""
    return (query or "").strip(_QUERY_PUNCTUATION)


def recall_aliases(
    query: str,
    explicit_aliases: tuple[str, ...] = (),
) -> tuple[str, tuple[str, ...]]:
    """Split primary query and up to 4 clean synonym aliases (supports array or `|` syntax)."""
    raw = (query or "").strip()
    extra: list[str] = []
    if "|" in raw:
        primary, _, rest = raw.partition("|")
        primary = primary.strip()
        extra.extend(part.strip() for part in rest.split("|", 4))
    else:
        primary = raw
    extra.extend(part.strip() for part in explicit_aliases if isinstance(part, str))

    def usable(phrase: str) -> bool:
        return (
            2 <= len(phrase) <= 32
            and phrase.isprintable()
            and sum(ch.isalnum() for ch in phrase) >= 2
        )

    primary_clean = primary.casefold()
    seen: list[str] = []
    for phrase in extra:
        lowered = phrase.casefold()
        if lowered and lowered != primary_clean and usable(lowered) and lowered not in seen:
            seen.append(lowered)
        if len(seen) >= 4:
            break
    return primary, tuple(seen)


def should_use_semantic(topic: str) -> bool:
    """Return True when a query is substantive enough to justify embedding."""
    compact = "".join(topic.split())
    return (
        (len(compact) >= 4 and sum(ch.isalnum() for ch in compact) >= 2)
        or bool(re.fullmatch(r"[\u3400-\u9fff]{2,3}", compact))
    )


def semantic_threshold(embedding_model: str = "") -> float:
    """Return conservative cosine threshold tuned for common embedding models."""
    return 0.65 if embedding_model.strip().lower() == "text-embedding-v3" else 0.48


def _char_bigrams(text: str) -> set[str]:
    compact = re.sub(r"[\s，,。！？!?；;：:、\"'`（）()【】\[\]]+", "", text.casefold())
    if len(compact) <= 1:
        return {compact} if compact else set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def lexical_overlap(query: str, content: str) -> float:
    """Compute lightweight character-bigram recall ratio for Chinese and Latin queries."""
    q_grams = _char_bigrams(query)
    if not q_grams:
        return 0.0
    c_grams = _char_bigrams(content)
    if not c_grams:
        return 0.0
    return len(q_grams & c_grams) / len(q_grams)


def lexical_relevance(query: str, content: str, overlap: float, *, has_vector: bool) -> float:
    """Score lexical match with graceful fallback when semantic vectors are unavailable."""
    if not 0.0 <= overlap <= 1.0:
        return 0.0
    score = 0.15 + 0.65 * overlap
    parts = query.split()
    terms = (
        {w for w in parts if re.fullmatch(r"[\u3400-\u9fff]{2,}", w)}
        if 2 <= len(parts) <= 5
        else set()
    )
    if terms:
        matched = sum(term in content for term in terms)
        if matched and len(terms) > 1:
            return max(0.30, 0.15 + 0.65 * (overlap + matched / len(terms)) / 2)
        if matched:
            return max(0.30, score)
    if overlap >= (0.55 if has_vector else 0.28):
        return score
    phrase = query.strip().casefold()
    if len(phrase) >= 2 and phrase in content.casefold() and sum(ch.isalnum() for ch in phrase) >= 2:
        return max(0.30, score)
    return 0.0


def agreement_bonus(lexical: dict[str, float], semantic: dict[str, float]) -> dict[str, float]:
    """Bounded reciprocal-rank tie breaker for records matched by both channels."""
    both = lexical.keys() & semantic.keys()
    if not both:
        return {}

    def ranks(scores: dict[str, float]) -> dict[float, int]:
        return {
            val: idx for idx, val in enumerate(sorted(set(scores.values()), reverse=True), 1)
        }

    lex_ranks = ranks(lexical)
    sem_ranks = ranks(semantic)
    return {
        key: 0.04 * (1 / (1 + lex_ranks[lexical[key]]) + 1 / (1 + sem_ranks[semantic[key]]))
        for key in both
    }


def rank_hybrid_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    aliases: tuple[str, ...] = (),
    embedding_model: str = "",
    top_k: int = 8,
) -> list[dict[str, Any]]:
    """Rank candidate records using lexical + alias + optional semantic score with RRF bonus."""
    primary, expanded_aliases = recall_aliases(recall_topic(query), aliases)
    search_terms = [primary, *expanded_aliases] if primary else list(expanded_aliases)
    if not search_terms:
        return []

    threshold = semantic_threshold(embedding_model)
    has_any_vector = any(
        isinstance(row.get("semantic_score"), (int, float)) for row in candidates if isinstance(row, dict)
    )
    lexical_scores: dict[str, float] = {}
    semantic_scores: dict[str, float] = {}
    row_by_key: dict[str, dict[str, Any]] = {}

    for idx, row in enumerate(candidates):
        if not isinstance(row, dict):
            continue
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        key = str(row.get("id") or f"item-{idx + 1}")
        row_by_key[key] = row

        best_lex = 0.0
        for term in search_terms:
            ov = lexical_overlap(term, content)
            sc = lexical_relevance(term, content, ov, has_vector=has_any_vector)
            if sc > best_lex:
                best_lex = sc
        if best_lex > 0.0:
            lexical_scores[key] = best_lex

        sem_val = row.get("semantic_score")
        if isinstance(sem_val, (int, float)) and float(sem_val) >= threshold:
            semantic_scores[key] = float(sem_val)

    bonus = agreement_bonus(lexical_scores, semantic_scores)
    admitted = lexical_scores.keys() | semantic_scores.keys()
    ranked: list[dict[str, Any]] = []
    for key in admitted:
        lex = lexical_scores.get(key, 0.0)
        sem = semantic_scores.get(key, 0.0)
        b = bonus.get(key, 0.0)
        total = max(lex, sem) + b
        row = row_by_key[key]
        ranked.append(
            {
                "id": key,
                "content": row.get("content"),
                "score": round(total, 4),
                "lexical_score": round(lex, 4),
                "semantic_score": round(sem, 4),
                "matched_by": (
                    "both"
                    if key in lexical_scores and key in semantic_scores
                    else ("lexical" if key in lexical_scores else "semantic")
                ),
            }
        )
    ranked.sort(key=lambda item: (-item["score"], item["id"]))
    return ranked[: max(1, min(50, top_k))]


def normalize_dedup_key(text: str) -> str:
    """Normalize surrounding whitespace and trailing Chinese period while preserving numbers/negation."""
    return unicodedata.normalize("NFC", text or "").strip().removesuffix("。").strip().lower()


def verify_memory_candidates(
    candidates: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    existing_memories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify extracted memory candidates against verbatim source quotes and existing versions."""
    source_map: dict[str, dict[str, Any]] = {}
    for idx, row in enumerate(sources, 1):
        if isinstance(row, dict) and isinstance(row.get("content"), str):
            sid = str(row.get("id") or f"s{idx}")
            source_map[sid] = row

    old_map: dict[str, dict[str, Any]] = {}
    seen_keys: set[str] = set()
    for idx, row in enumerate(existing_memories or [], 1):
        if isinstance(row, dict) and isinstance(row.get("content"), str):
            mid = str(row.get("id") or f"m{idx}")
            old_map[mid] = row
            seen_keys.add(normalize_dedup_key(row["content"]))

    accepted: list[dict[str, Any]] = []
    skipped_redundant: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for idx, item in enumerate(candidates):
        if not isinstance(item, dict):
            rejected.append({"index": idx, "reason": "候选记忆不是合法对象。"})
            continue
        mtype = str(item.get("memory_type") or "")
        content = str(item.get("content") or "").strip()
        decision = str(item.get("decision") or "")
        related = item.get("related")
        evidence_list = item.get("evidence")

        if mtype not in _VALID_MEMORY_TYPES:
            rejected.append({"index": idx, "content": content, "reason": f"不支持的记忆类型: {mtype}"})
            continue
        if not 8 <= len(content) <= 120:
            rejected.append({"index": idx, "content": content, "reason": "记忆正文长度须在 8 到 120 字之间。"})
            continue
        if _UUID_RE.search(content):
            rejected.append({"index": idx, "content": content, "reason": "记忆正文不得包含内部 UUID。"})
            continue
        if decision not in _VALID_DECISIONS:
            rejected.append({"index": idx, "content": content, "reason": f"非法判定类型: {decision}"})
            continue
        if decision == "new" and related is not None:
            rejected.append({"index": idx, "content": content, "reason": "new 类型的 related 必须为 null。"})
            continue
        if decision in ("redundant", "conflicting") and (
            not isinstance(related, str) or related not in old_map
        ):
            rejected.append({"index": idx, "content": content, "reason": "redundant/conflicting 必须指向已存在的旧记忆编号。"})
            continue
        if not isinstance(evidence_list, list) or not 1 <= len(evidence_list) <= 3:
            rejected.append({"index": idx, "content": content, "reason": "每条候选必须附带 1 到 3 条原文证据。"})
            continue

        verified_evidence: list[dict[str, str]] = []
        seen_sources: set[str] = set()
        evidence_error = ""
        for ev in evidence_list:
            if not isinstance(ev, dict):
                evidence_error = "证据条目格式无效。"
                break
            src_id = str(ev.get("source") or "")
            quote = str(ev.get("quote") or "").strip()
            if src_id not in source_map or src_id in seen_sources:
                evidence_error = f"证据来源无效或重复: {src_id}"
                break
            if not 2 <= len(quote) <= 80:
                evidence_error = "原文摘录长度须在 2 到 80 字之间。"
                break
            if quote not in source_map[src_id]["content"]:
                evidence_error = f"原文摘录「{quote}」在来源 {src_id} 中找不到逐字匹配。"
                break
            seen_sources.add(src_id)
            verified_evidence.append({"source": src_id, "quote": quote})

        if evidence_error:
            rejected.append({"index": idx, "content": content, "reason": evidence_error})
            continue

        if decision == "redundant":
            skipped_redundant.append({"content": content, "related": related})
            continue

        dedup_key = normalize_dedup_key(content)
        if dedup_key in seen_keys:
            skipped_redundant.append({"content": content, "reason": "与已有或同批记忆正文重复"})
            continue
        seen_keys.add(dedup_key)

        record: dict[str, Any] = {
            "memory_type": mtype,
            "content": content,
            "decision": decision,
            "requires_user_confirmation": True,
            "evidence": verified_evidence,
        }
        if decision == "conflicting" and isinstance(related, str):
            prev = old_map[related]
            record["related_memory"] = related
            record["related_memory_version"] = prev.get("version", 1)
            record["previous_content"] = prev.get("content")
        accepted.append(record)

    return {
        "accepted": accepted,
        "skipped_redundant": skipped_redundant,
        "rejected": rejected,
    }


def format_public_sources(records: list[dict[str, Any]], max_preview_chars: int = 36) -> list[dict[str, str]]:
    """Convert matched records into user-facing source citations without leaking raw UUIDs."""
    citations: list[dict[str, str]] = []
    for idx, row in enumerate(records, 1):
        if not isinstance(row, dict):
            continue
        raw = str(row.get("content") or "").strip()
        if not raw:
            continue
        clean = _UUID_RE.sub("[已脱敏]", raw)
        preview = clean if len(clean) <= max_preview_chars else clean[:max_preview_chars] + "…"
        citations.append(
            {
                "label": f"参考记录 #{idx}",
                "kind": str(row.get("kind") or "memory"),
                "preview": preview,
            }
        )
    return citations


class HybridRecallMemoryTool(Tool):
    """openJiuwen Tool for hybrid recall ranking, alias expansion, and verbatim memory verification."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="hybrid_recall_memory",
                name="hybrid_recall_memory",
                description=(
                    "按关键词、同义词和语义对记忆候选做混合排序（无向量时自动降级词法），"
                    "核验提炼出的长期记忆是否每条都附带逐字原文证据并正确标注新旧冲突，"
                    "以及生成不含内部 ID 的脱敏来源摘要。"
                ),
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "expand_aliases",
                                "rank_candidates",
                                "verify_memory_candidates",
                                "format_public_sources",
                            ],
                            "description": (
                                "要执行的动作：expand_aliases(拆解同义词与语义开关判断)、"
                                "rank_candidates(混合打分排序)、"
                                "verify_memory_candidates(逐字证据与冲突核验)、"
                                "format_public_sources(生成脱敏参考来源)。"
                            ),
                        },
                        "query": {
                            "type": "string",
                            "description": "查询词，支持用 | 附带同义词，如“咖啡|美式|拿铁”。",
                        },
                        "aliases": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "可选的额外同义词列表。",
                        },
                        "candidates": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "rank_candidates 时为待排序记录，verify_memory_candidates 时为模型提炼的候选记忆。",
                        },
                        "sources": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "verify_memory_candidates 时传入原始资料列表（含 id 和 content）。",
                        },
                        "existing_memories": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "verify_memory_candidates 时传入已有长期记忆，用于判断重复与冲突。",
                        },
                        "embedding_model": {
                            "type": "string",
                            "description": "可选向量模型名，用于匹配余弦阈值。",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "返回前多少条匹配结果，默认 8。",
                        },
                    },
                    "required": ["action"],
                },
            )
        )

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        if not isinstance(inputs, dict):
            return {"success": False, "error": "输入参数必须是 JSON 对象。"}
        action = inputs.get("action")
        if not isinstance(action, str) or not action.strip():
            return {
                "success": False,
                "error": "请指定 action（expand_aliases / rank_candidates / verify_memory_candidates / format_public_sources）。",
            }
        try:
            if action == "expand_aliases":
                query = str(inputs.get("query") or "")
                raw_aliases = inputs.get("aliases")
                alias_tuple = tuple(raw_aliases) if isinstance(raw_aliases, list) else ()
                topic = recall_topic(query)
                primary, expanded = recall_aliases(topic, alias_tuple)
                return {
                    "success": True,
                    "primary": primary,
                    "aliases": list(expanded),
                    "use_semantic": should_use_semantic(primary),
                }

            if action == "rank_candidates":
                query = str(inputs.get("query") or "")
                rows = inputs.get("candidates")
                if not isinstance(rows, list):
                    return {"success": False, "error": "candidates 必须是记录数组。"}
                raw_aliases = inputs.get("aliases")
                alias_tuple = tuple(raw_aliases) if isinstance(raw_aliases, list) else ()
                ranked = rank_hybrid_candidates(
                    query,
                    rows,
                    aliases=alias_tuple,
                    embedding_model=str(inputs.get("embedding_model") or ""),
                    top_k=int(inputs.get("top_k", 8)),
                )
                return {"success": True, "ranked": ranked, "count": len(ranked)}

            if action == "verify_memory_candidates":
                cands = inputs.get("candidates")
                srcs = inputs.get("sources")
                if not isinstance(cands, list) or not isinstance(srcs, list):
                    return {"success": False, "error": "candidates 和 sources 都必须是数组。"}
                existing = inputs.get("existing_memories")
                result = verify_memory_candidates(
                    cands,
                    srcs,
                    existing_memories=existing if isinstance(existing, list) else [],
                )
                return {"success": True, **result}

            if action == "format_public_sources":
                rows = inputs.get("candidates") or inputs.get("sources") or []
                if not isinstance(rows, list):
                    return {"success": False, "error": "请传入记录数组。"}
                return {"success": True, "sources": format_public_sources(rows)}

            return {"success": False, "error": f"不支持的 action: {action}"}
        except Exception as exc:
            return {"success": False, "error": f"执行失败: {exc}"}

    async def stream(self, inputs: dict[str, Any], **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield await self.invoke(inputs, **kwargs)
