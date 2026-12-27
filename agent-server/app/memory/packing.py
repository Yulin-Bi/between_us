"""Same-domain near-duplicate deduplication, Chinese Mixed-Score packing, and multi-keyword snippeting.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/retrieval/content_packer_impl/adaptive_content_packer.py
- jiuwen_memory/retrieval/discloser_impl/structured_discloser.py:_best_snippet

知间 Chinese adaptation & privacy invariants:
- Near-duplicate clustering is strictly partitioned by `domain` (NEVER collapses
  `personal_*` with `shared_fact` provenance).
- Uses Chinese + English content terms (`tokenize_zh_search`), NEVER upstream's English-only
  `_WORD` regex (eliminates the false-collapse bug when two unrelated Chinese notes share one
  English word like `"Notion"`), and protects factual number / negation / identifier contrasts.
- Budget packing uses pre-cached `tiktoken cl100k_base` + Mixed-Score value-density greedy fit
  and restores relevance order — strictly NO English telegraphic word deletion.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, TypeVar

from app.memory.ranking import tokenize_zh_search

T = TypeVar("T")

_SECONDS_PER_DAY = 86400.0
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_ASCII_IDENT_RE = re.compile(r"[a-z][a-z0-9_-]*")
_NEGATION_RE = re.compile(r"[不没别无非未莫勿]|(?:^|\b)(?:no|not|never|don't|without)(?:\b|$)", re.IGNORECASE)


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = math.sqrt(sum(float(x) * float(x) for x in a))
    nb = math.sqrt(sum(float(y) * float(y) for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    sim = dot / (na * nb)
    return sim if math.isfinite(sim) else 0.0


def _has_factual_contrast(text_a: str, text_b: str) -> bool:
    """Guard against collapsing distinct factual updates (numbers, polarity, distinct ASCII tags)."""
    nums_a = set(_NUMBER_RE.findall(text_a))
    nums_b = set(_NUMBER_RE.findall(text_b))
    if (nums_a or nums_b) and nums_a != nums_b:
        return True
    if bool(_NEGATION_RE.search(text_a)) != bool(_NEGATION_RE.search(text_b)):
        return True
    ascii_a = set(_ASCII_IDENT_RE.findall(text_a.lower()))
    ascii_b = set(_ASCII_IDENT_RE.findall(text_b.lower()))
    if ascii_a and ascii_b and ascii_a != ascii_b:
        return True
    return False


def _content_coverage(terms_a: set[str], terms_b: set[str]) -> float:
    """Symmetric high-coverage overlap over Chinese + English content terms."""
    if not terms_a or not terms_b:
        return 0.0
    inter = len(terms_a & terms_b)
    if inter == 0:
        return 0.0
    return inter / min(len(terms_a), len(terms_b))


def _is_editable_representative(item: Any) -> bool:
    return bool(
        getattr(item, "can_draft", False)
        or getattr(item, "domain", "") == "personal_chat"
        or getattr(item, "source", "") == "personal_chat"
    )


def _is_forgettable_personal(item: Any) -> bool:
    """True for personal chat/inferred memories that carry an operable forget ref."""
    domain = str(getattr(item, "domain", "") or "")
    if domain in ("shared_fact", "shared_ltm", "personal_preference"):
        return False
    return bool(
        getattr(item, "can_draft", False)
        or domain == "personal_chat"
        or getattr(item, "source", "") == "personal_chat"
        or str(getattr(item, "field_name", "") or "") in ("chat", "inferred")
        or str(getattr(item, "memory_type", "") or "") == "chat"
    )


def _representative_priority(item: Any) -> tuple[int, float, int]:
    return (
        1 if _is_editable_representative(item) else 0,
        float(getattr(item, "score", 0.0)),
        len(str(getattr(item, "content", "") or "")),
    )


def deduplicate_near_duplicates(
    items: Sequence[T],
    *,
    vectors: Mapping[str, Sequence[float]] | None = None,
    overlap_threshold: float = 0.85,
    cosine_threshold: float = 0.92,
    preserve_chat_refs: bool = False,
) -> tuple[list[T], int]:
    """Cluster and deduplicate near-duplicate memories strictly within each `domain` bucket.

    Within the same `domain`, two items are merged when:
    - Normalized text is identical, OR
    - No factual contrast (number / negation / ASCII identifier mismatch) AND either
      (a) vector cosine >= `cosine_threshold` (when `vectors` contains both IDs), OR
      (b) Chinese/English content-term coverage >= `overlap_threshold`.

    When `preserve_chat_refs=True` (forget/cleanup turns), never collapse two distinct
    forgettable personal memories (`mem_id` differs) into one so the user receives every
    matching operable `ref`.

    Returns `(kept_items_in_original_relative_order, dropped_count)`.
    """
    if len(items) <= 1:
        return list(items), 0

    # Each cluster stores: (representative_slot_index, item, content_norm, term_set, mem_id)
    # Partition by `(domain, is_editable_chat)` so a chat memory and an offline inferred
    # portrait expressing the same topic are NEVER collapsed into one (preserves both refs
    # for atomic multi-target `forget_batch` without leaving ghost portraits behind).
    clusters_by_bucket: dict[tuple[str, bool], list[list[Any]]] = {}
    slots: list[T | None] = [None] * len(items)
    dropped = 0

    for idx, item in enumerate(items):
        domain = str(getattr(item, "domain", "") or "")
        is_chat_bucket = (
            str(getattr(item, "field_name", "") or "") == "chat"
            or str(getattr(item, "memory_type", "") or "") == "chat"
        )
        bucket_key = (domain, is_chat_bucket)
        content = str(getattr(item, "content", "") or "")
        norm = content.strip().casefold()
        terms = set(tokenize_zh_search(content))
        mem_id = str(getattr(item, "mem_id", "") or getattr(item, "id", "") or "")
        vec = vectors.get(mem_id) if (vectors and mem_id) else None

        domain_clusters = clusters_by_bucket.setdefault(bucket_key, [])
        matched_cluster: list[Any] | None = None
        for cluster in domain_clusters:
            rep_item = cluster[1]
            rep_content = str(getattr(rep_item, "content", "") or "")
            rep_norm = cluster[2]
            rep_terms = cluster[3]
            rep_id = cluster[4]

            if (
                preserve_chat_refs
                and _is_forgettable_personal(item)
                and _is_forgettable_personal(rep_item)
                and (not mem_id or not rep_id or mem_id != rep_id)
            ):
                continue

            is_dup = False
            if norm and norm == rep_norm:
                is_dup = True
            elif not _has_factual_contrast(content, rep_content):
                if vec is not None and vectors and rep_id in vectors:
                    if _cosine_similarity(vec, vectors[rep_id]) >= cosine_threshold:
                        is_dup = True
                if not is_dup and _content_coverage(terms, rep_terms) >= overlap_threshold:
                    is_dup = True

            if is_dup:
                matched_cluster = cluster
                break

        if matched_cluster is None:
            slots[idx] = item
            domain_clusters.append([idx, item, norm, terms, mem_id])
        else:
            dropped += 1
            rep_slot, rep_item = matched_cluster[0], matched_cluster[1]
            if _representative_priority(item) > _representative_priority(rep_item):
                slots[rep_slot] = item
                matched_cluster[1] = item
                matched_cluster[2] = norm
                matched_cluster[3] = terms
                matched_cluster[4] = mem_id

    kept = [item for item in slots if item is not None]
    return kept, dropped


def _default_token_count(text: str) -> int:
    # Lazy import avoids circular import with chat_context._snippet.
    from app.agents.chat_context import estimate

    return max(1, estimate(text)) if text else 0


def _recency_value(updated_at: datetime | None, now: datetime, tau_days: float = 30.0) -> float:
    if updated_at is None:
        return 0.5
    dt = updated_at.replace(tzinfo=timezone.utc) if updated_at.tzinfo is None else updated_at.astimezone(timezone.utc)
    now_utc = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    age_days = max(0.0, (now_utc - dt).total_seconds() / _SECONDS_PER_DAY)
    return 1.0 / (1.0 + age_days / tau_days)


def pack_recalled_memories(
    query_tokens: Sequence[str],
    items: Sequence[T],
    *,
    max_tokens: int = 1800,
    top_k: int = 6,
    now: datetime | None = None,
    count_tokens: Callable[[str], int] | None = None,
) -> tuple[list[T], dict[str, Any]]:
    """Select memories by Chinese Mixed-Score value density within `max_tokens` and `top_k`.

    - Never performs English telegraphic word deletion; keeps original Chinese phrasing intact.
    - When `items[:top_k]` already fit inside `max_tokens`, preserves top-k relevance winners directly.
    - When budget is tight, ranks by Mixed-Score (`0.55*rel + 0.30*q_overlap + 0.10*recency - 0.05*cost_ratio`),
      greedily selects highest value-density entries within budget (at least 1 item), and restores
      their original relevance order.
    """
    item_list = list(items)
    safe_k = max(0, int(top_k))
    budget = max(0, int(max_tokens))
    if not item_list or safe_k == 0 or budget == 0:
        return [], {"budget_tokens": budget, "packed_tokens": 0}

    counter = count_tokens or _default_token_count
    costs = [max(1, counter(str(getattr(item, "content", "") or ""))) for item in item_list]

    # Fast path: top_k relevance winners already fit comfortably within token budget.
    head_count = min(len(item_list), safe_k)
    head_tokens = sum(costs[:head_count])
    if head_tokens <= budget:
        return item_list[:head_count], {
            "budget_tokens": budget,
            "packed_tokens": head_tokens,
        }

    # Tight budget: Chinese Mixed-Score value-density ordering + greedy fit + restore relevance order.
    n = len(item_list)
    scores = [float(getattr(item, "score", 0.0)) for item in item_list]
    if any(s != 0.0 for s in scores):
        lo, hi = min(scores), max(scores)
        rel = [0.0] * n if hi - lo < 1e-9 else [(s - lo) / (hi - lo) for s in scores]
    else:
        rel = [1.0 - i / max(n - 1, 1) for i in range(n)]

    q_set = set(query_tokens)
    ref_now = now or datetime.now(timezone.utc)
    total_cost = float(max(sum(costs), 1))

    mixed: list[float] = []
    for idx, item in enumerate(item_list):
        content = str(getattr(item, "content", "") or "")
        q_overlap = 0.0
        if q_set:
            doc_terms = set(tokenize_zh_search(content))
            q_overlap = len(q_set & doc_terms) / len(q_set)
        rec = _recency_value(getattr(item, "updated_at", None), ref_now)
        cost_ratio = costs[idx] / total_cost
        mixed.append(0.55 * rel[idx] + 0.30 * q_overlap + 0.10 * rec - 0.05 * cost_ratio)

    value_order = sorted(range(n), key=lambda i: (-mixed[i], i))
    picked_indices: set[int] = set()
    used_tokens = 0
    for idx in value_order:
        if len(picked_indices) >= safe_k:
            break
        cost = costs[idx]
        if used_tokens + cost <= budget:
            picked_indices.add(idx)
            used_tokens += cost

    if not picked_indices:
        best_idx = value_order[0]
        picked_indices.add(best_idx)
        used_tokens = costs[best_idx]

    # Restore original relevance order of the selected entries.
    packed = [item_list[i] for i in range(n) if i in picked_indices]
    return packed, {
        "budget_tokens": budget,
        "packed_tokens": used_tokens,
    }


def _normalize_snippet_terms(terms: str | Sequence[str]) -> list[str]:
    raw_list: list[str] = []
    if isinstance(terms, str):
        cleaned = terms.strip()
        if cleaned:
            raw_list.append(cleaned)
            parts = cleaned.split()
            if len(parts) > 1:
                raw_list.extend(parts)
    else:
        for t in terms:
            if isinstance(t, str):
                cleaned = t.strip()
                if cleaned:
                    raw_list.append(cleaned)
                    parts = cleaned.split()
                    if len(parts) > 1:
                        raw_list.extend(parts)
    seen: set[str] = set()
    unique: list[str] = []
    for term in raw_list:
        low = term.lower()
        if low not in seen:
            seen.add(low)
            unique.append(term)
    return unique


def best_multi_keyword_window(
    text: str,
    terms: str | Sequence[str],
    max_chars: int,
) -> tuple[int, int, int]:
    """Find `(start, end, anchor_pos)` maximizing distinct keyword coverage within `max_chars`."""
    if not text:
        return 0, 0, 0
    width = max(1, int(max_chars))
    if len(text) <= width:
        return 0, len(text), 0

    clean_terms = _normalize_snippet_terms(terms)
    if not clean_terms:
        return 0, width, 0

    lowered = text.lower()
    lower_terms = [t.lower() for t in clean_terms]

    # Collect bounded hit positions per term so even huge documents run in sub-millisecond time.
    candidates: list[tuple[int, int]] = []
    for lt in lower_terms:
        pos = 0
        hits = 0
        while hits < 12:
            idx = lowered.find(lt, pos)
            if idx < 0:
                break
            candidates.append((idx, len(lt)))
            pos = idx + max(1, len(lt))
            hits += 1

    if not candidates:
        return 0, width, 0

    max_start = len(text) - width
    best_rank: tuple[int, int, int] = (-1, -1, -(len(text) + 1))
    best_start = 0
    best_anchor = candidates[0][0]

    evaluated_starts: set[int] = set()
    for hit_pos, hit_len in candidates:
        # Evaluate both left-context-biased and centered windows around each hit.
        center_start = min(max_start, max(0, hit_pos - max(0, width - hit_len) // 2))
        quarter_start = min(max_start, max(0, hit_pos - width // 4))
        for start in (quarter_start, center_start):
            if start in evaluated_starts:
                continue
            evaluated_starts.add(start)
            win = lowered[start:start + width]
            matched_count = 0
            matched_chars = 0
            for lt in lower_terms:
                if lt in win:
                    matched_count += 1
                    matched_chars += len(lt)
            rank = (matched_count, matched_chars, -start)
            if rank > best_rank:
                best_rank = rank
                best_start = start
                best_anchor = hit_pos

    return best_start, min(len(text), best_start + width), best_anchor


def best_multi_keyword_snippet(
    text: str,
    terms: str | Sequence[str],
    max_chars: int,
) -> str:
    """Extract a `max_chars` snippet maximizing multi-keyword coverage with `…` boundary markers."""
    if not text:
        return ""
    width = max(1, int(max_chars))
    if len(text) <= width:
        return text
    start, end, _ = best_multi_keyword_window(text, terms, width)
    return ("…" if start > 0 else "") + text[start:end] + ("…" if end < len(text) else "")
