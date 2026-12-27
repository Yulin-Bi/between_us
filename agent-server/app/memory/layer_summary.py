"""L0/L1 extractive layered summarization, source-version-bound profile fingerprints,
and read-only memory hygiene clustering for user confirmation.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/construction/layer_annotator_impl/keyword_layer_annotator.py
- jiuwen_memory/construction/evolver_impl/user_profile_summary.py
- jiuwen_memory/construction/evolver_impl/long_term_memory_summary.py
- jiuwen_memory/construction/evolver_impl/memory_consolidation.py

知间 adaptation & redlines:
- Zero extra LLM calls: deterministic Chinese-aware extractive L0/L1 annotation that
  skips short memories (< 240 chars) and guarantees strict `0 < len(l0) < len(l1) < len(text)`
  for long notes, memos, and longitudinal recap letters while preserving mid-text corrections.
- Graceful `L2 -> L1 -> L0` token-budgeted packing using cached `tiktoken` counting instead of
  hard item-count/char caps.
- Source-version fingerprint binding (`{id, version}` exact-set equality) so stale narrative
  summaries invalidate immediately on any edit, archive, forget, expiry, or consent revocation.
- Offline confirmed-memory hygiene clustering is strictly READ-ONLY: emits `HygieneProposal`
  cards (`requires_user_confirmation=True`) and NEVER silently modifies, archives, or overwrites
  any memory (especially `user_authored` or `shared_fact` items).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from app.memory.packing import _content_coverage, _cosine_similarity, _has_factual_contrast
from app.memory.ranking import tokenize_zh_search

_SENTENCE_SEPS: tuple[str, ...] = ("。", "！", "？", ".", "!", "?", "\n")
_CLAUSE_SEPS: tuple[str, ...] = ("。", "！", "？", ".", "!", "?", "；", ";", "\n", "，", ",")
_CORRECTION_RE = re.compile(r"更正|修正|取消|作废|改为|改成|改到|不去了")
_WS_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]+")
_EXEMPT_DOMAINS = frozenset({"shared_fact", "shared_ltm", "shared", "personal_preference"})
_DURABLE_IMPORTANCE = frozenset({"identity", "rule"})
_DURABLE_TIERS = frozenset({"core"})


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _default_token_count(text: str) -> int:
    if not text:
        return 0
    try:
        from app.agents.chat_context import estimate

        return max(1, estimate(text))
    except Exception:
        return max(1, len(text))


def _normalize_text(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    lines = [_WS_COLLAPSE_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def first_sentence(content: str, *, fallback_chars: int = 80) -> str:
    """Return the earliest sentence by scanning all CJK/ASCII terminators simultaneously.

    Aligned with `KeywordLayerAnnotator.first_sentence` so mixed Chinese/English text
    never skips an earlier `.` in favor of a later `。`.
    """
    cleaned = _normalize_text(content)
    if not cleaned:
        return ""
    earliest = -1
    for sep in _SENTENCE_SEPS:
        idx = cleaned.find(sep)
        if idx >= 0 and (earliest == -1 or idx < earliest):
            earliest = idx
    if earliest >= 0:
        return cleaned[: earliest + 1].strip()
    return cleaned[: max(1, fallback_chars)].strip()


def _clip_at_boundary(text: str, max_chars: int) -> str:
    """Clip `text` to at most `max_chars`, preferring a clean sentence/clause boundary."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars == 1:
        return text[:1]
    window = text[: max_chars - 1]
    # Prefer cutting right after a sentence/clause terminator in the latter half.
    min_cut = max(1, (max_chars - 1) // 2)
    best_cut = -1
    for sep in _CLAUSE_SEPS:
        idx = window.rfind(sep)
        if idx >= min_cut and idx > best_cut:
            best_cut = idx
    if best_cut >= min_cut:
        candidate = window[: best_cut + 1].rstrip()
        if candidate and len(candidate) <= max_chars:
            if len(candidate) < len(text) and candidate[-1] not in ("。", "！", "？", ".", "!", "?"):
                if len(candidate) + 1 <= max_chars:
                    return candidate + "…"
            return candidate
    return window.rstrip() + "…"


def _extract_correction_preserving(text: str, max_chars: int) -> str:
    """Extractive summary up to `max_chars` that preserves late correction clauses."""
    if len(text) <= max_chars:
        return text
    if max_chars >= 96:
        last_corr = max((m.start() for m in _CORRECTION_RE.finditer(text)), default=-1)
        half = max_chars // 2
        if half - 36 <= last_corr < len(text) - half:
            edge = (max_chars - 2) // 3
            width = max_chars - 2 - 2 * edge
            start = max(edge, min(last_corr - 12, len(text) - edge - width))
            middle = text[start : start + width]
            out = f"{text[:edge]}…{middle}…{text[-edge:]}"
            return out[:max_chars]
    return _clip_at_boundary(text, max_chars)


@dataclass(frozen=True, slots=True)
class LayeredSummary:
    """Three-tier summary view (`L0` headline, `L1` compact summary, `L2` full source)."""

    l0: str | None
    l1: str | None
    l2: str
    annotated: bool


def annotate_l0_l1(
    text: str,
    *,
    l0_max: int = 80,
    l1_max: int = 280,
    min_source_chars: int = 240,
) -> LayeredSummary:
    """Zero-LLM extractive Chinese/English L0/L1 annotator.

    - Skips short texts (`len(text) < min_source_chars`, default 240 chars) without overhead.
    - For texts `>= min_source_chars`, guarantees strict monotonic compression:
      `0 < len(l0) < len(l1) < len(cleaned_text)`.
    """
    cleaned = _normalize_text(text)
    if not cleaned or len(cleaned) < max(4, int(min_source_chars)):
        return LayeredSummary(l0=None, l1=None, l2=cleaned, annotated=False)

    # Guarantee room for strict `0 < len(l0) < len(l1) < len(cleaned)`.
    eff_l1_max = min(max(3, int(l1_max)), len(cleaned) - 1)
    l1 = _extract_correction_preserving(cleaned, eff_l1_max)
    if len(l1) >= len(cleaned):
        l1 = cleaned[: len(cleaned) - 1].rstrip() or cleaned[: max(2, len(cleaned) - 1)]
    if len(l1) < 2:
        l1 = cleaned[:2]

    eff_l0_max = min(max(1, int(l0_max)), len(l1) - 1)
    first = first_sentence(cleaned, fallback_chars=eff_l0_max)
    if not first:
        first = cleaned[:eff_l0_max]
    if len(first) > eff_l0_max:
        l0 = _clip_at_boundary(first, eff_l0_max)
    else:
        l0 = first
    if len(l0) >= len(l1):
        l0 = _clip_at_boundary(cleaned, max(1, len(l1) - 1))
    if not l0:
        l0 = cleaned[:1]

    return LayeredSummary(l0=l0, l1=l1, l2=cleaned, annotated=True)


def _degrade_text_layers(
    text: str,
    *,
    explicit_l1: str | None = None,
    explicit_l0: str | None = None,
    l0_max: int = 80,
    l1_max: int = 280,
    min_source_chars: int = 240,
) -> tuple[str, str, str]:
    """Return `(l2_text, l1_text, l0_text)` for budget packing."""
    l2 = _normalize_text(text)
    if not l2:
        return "", "", ""

    annotated = annotate_l0_l1(
        l2, l0_max=l0_max, l1_max=l1_max, min_source_chars=min_source_chars
    )

    clean_exp_l1 = _normalize_text(explicit_l1) if explicit_l1 else ""
    if clean_exp_l1 and len(clean_exp_l1) < len(l2):
        l1 = clean_exp_l1
    elif annotated.l1 is not None:
        l1 = annotated.l1
    elif len(l2) > 24:
        target_l1 = min(l1_max, max(16, int(len(l2) * 0.65)))
        l1 = _extract_correction_preserving(l2, min(target_l1, len(l2) - 1))
    else:
        l1 = l2

    clean_exp_l0 = _normalize_text(explicit_l0) if explicit_l0 else ""
    if clean_exp_l0 and len(clean_exp_l0) < len(l1):
        l0 = clean_exp_l0
    elif annotated.l0 is not None and len(annotated.l0) < len(l1):
        l0 = annotated.l0
    elif len(l1) > 12:
        target_l0 = min(l0_max, max(8, int(len(l1) * 0.55)), len(l1) - 1)
        first = first_sentence(l2, fallback_chars=target_l0)
        l0 = first if (0 < len(first) <= target_l0) else _clip_at_boundary(l1, target_l0)
    else:
        l0 = l1

    return l2, l1, l0


@dataclass
class PackedLayerResult:
    """Result of token-budgeted `L2 -> L1 -> L0` layered item packing."""

    items: list[dict[str, Any]] = field(default_factory=list)
    layers_used: list[Literal["L2", "L1", "L0"]] = field(default_factory=list)
    used_tokens: int = 0
    budget_tokens: int = 0
    dropped_count: int = 0
    layer_counts: dict[str, int] = field(default_factory=lambda: {"L2": 0, "L1": 0, "L0": 0})


def pack_layered_items(
    items: Sequence[Mapping[str, Any] | str],
    *,
    max_tokens: int,
    count_tokens: Callable[[str], int] | None = None,
    text_key: str = "content",
    l0_max: int = 80,
    l1_max: int = 280,
    min_source_chars: int = 240,
    preserve_newest_last: bool = True,
) -> PackedLayerResult:
    """Pack items into `max_tokens` with graceful `L2 -> L1 -> L0` degradation.

    - When budget is sufficient, all items stay at full `L2`.
    - When budget tightens, items degrade smoothly `L2 -> L1 -> L0` before any item is dropped.
    - When `preserve_newest_last=True` (chronological order, newest at tail — e.g. recap engine),
      older entries degrade first so the latest state retains higher fidelity longest.
      When `preserve_newest_last=False` (priority order, highest at index 0), tail entries
      degrade first.
    - Never exposes internal helper keys `summary_l0` / `summary_l1` in the emitted dicts.
    """
    budget = max(0, int(max_tokens))
    counter = count_tokens or _default_token_count
    if not items or budget <= 0:
        return PackedLayerResult(
            items=[],
            layers_used=[],
            used_tokens=0,
            budget_tokens=budget,
            dropped_count=len(items),
        )

    # Build L2 / L1 / L0 variants and pre-measure token cost per item.
    variants: list[dict[Literal["L2", "L1", "L0"], tuple[dict[str, Any], int]]] = []
    for raw in items:
        if isinstance(raw, str):
            base: dict[str, Any] = {text_key: raw}
            exp_l1 = None
            exp_l0 = None
        else:
            exp_l1 = raw.get("summary_l1") if isinstance(raw.get("summary_l1"), str) else None
            exp_l0 = raw.get("summary_l0") if isinstance(raw.get("summary_l0"), str) else None
            base = {k: v for k, v in raw.items() if k not in ("summary_l0", "summary_l1")}

        raw_text = base.get(text_key)
        if not isinstance(raw_text, str) or not raw_text.strip():
            # Keep structural item as-is across all 3 layers.
            cost = counter(_compact_json(base)) + 1
            variants.append({"L2": (base, cost), "L1": (base, cost), "L0": (base, cost)})
            continue

        l2_txt, l1_txt, l0_txt = _degrade_text_layers(
            raw_text,
            explicit_l1=exp_l1,
            explicit_l0=exp_l0,
            l0_max=l0_max,
            l1_max=l1_max,
            min_source_chars=min_source_chars,
        )
        d2 = {**base, text_key: l2_txt}
        d1 = {**base, text_key: l1_txt}
        d0 = {**base, text_key: l0_txt}
        variants.append(
            {
                "L2": (d2, counter(_compact_json(d2)) + 1),
                "L1": (d1, counter(_compact_json(d1)) + 1),
                "L0": (d0, counter(_compact_json(d0)) + 1),
            }
        )

    n = len(variants)
    active_layers: list[Literal["L2", "L1", "L0"]] = ["L2"] * n
    total = sum(variants[i]["L2"][1] for i in range(n))

    degrade_order = list(range(n)) if preserve_newest_last else list(range(n - 1, -1, -1))

    # Stage 1: L2 -> L1
    if total > budget:
        for idx in degrade_order:
            if total <= budget:
                break
            old_cost = variants[idx]["L2"][1]
            new_cost = variants[idx]["L1"][1]
            if new_cost < old_cost:
                active_layers[idx] = "L1"
                total -= old_cost - new_cost

    # Stage 2: L1 -> L0
    if total > budget:
        for idx in degrade_order:
            if total <= budget:
                break
            cur_layer = active_layers[idx]
            old_cost = variants[idx][cur_layer][1]
            new_cost = variants[idx]["L0"][1]
            if new_cost < old_cost:
                active_layers[idx] = "L0"
                total -= old_cost - new_cost

    # Stage 3: Only drop items when even full L0 exceeds the token budget.
    kept_mask = [True] * n
    if total > budget:
        for idx in degrade_order:
            if total <= budget:
                break
            kept_mask[idx] = False
            total -= variants[idx][active_layers[idx]][1]

    # Single-item rescue: if every item individually exceeded budget, clip the highest-priority item.
    if not any(kept_mask) and budget > 0:
        hero_idx = n - 1 if preserve_newest_last else 0
        hero = dict(variants[hero_idx]["L0"][0])
        if isinstance(hero.get(text_key), str):
            while len(hero[text_key]) > 8 and counter(_compact_json(hero)) + 1 > budget:
                hero[text_key] = _clip_at_boundary(hero[text_key], max(8, len(hero[text_key]) // 2))
            hero_cost = counter(_compact_json(hero)) + 1
            if hero_cost <= budget:
                return PackedLayerResult(
                    items=[hero],
                    layers_used=["L0"],
                    used_tokens=hero_cost,
                    budget_tokens=budget,
                    dropped_count=n - 1,
                    layer_counts={"L2": 0, "L1": 0, "L0": 1},
                )

    out_items: list[dict[str, Any]] = []
    out_layers: list[Literal["L2", "L1", "L0"]] = []
    counts: dict[str, int] = {"L2": 0, "L1": 0, "L0": 0}
    used = 0
    for idx in range(n):
        if not kept_mask[idx]:
            continue
        layer = active_layers[idx]
        obj, cost = variants[idx][layer]
        out_items.append(obj)
        out_layers.append(layer)
        counts[layer] += 1
        used += cost

    return PackedLayerResult(
        items=out_items,
        layers_used=out_layers,
        used_tokens=used,
        budget_tokens=budget,
        dropped_count=n - len(out_items),
        layer_counts=counts,
    )


# ============================================================================
# Source-version fingerprint binding (0ms invalidation contract)
# ============================================================================


def build_source_fingerprints(
    memories: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Build deterministic sorted `[{id, version}, ...]` fingerprints from confirmed active memories."""
    by_id: dict[str, int] = {}
    for row in memories or []:
        if not isinstance(row, Mapping):
            continue
        # Only confirmed & active memories enter narrative profile fingerprints.
        conf = row.get("confirmation_state")
        if conf is not None and conf != "confirmed":
            continue
        life = row.get("lifecycle_state")
        if life is not None and life != "active":
            continue
        mid = row.get("id")
        ver = row.get("version")
        if not isinstance(mid, str) or not mid.strip():
            continue
        if type(ver) is not int or ver <= 0:
            continue
        by_id[mid.strip()] = ver
    return [{"id": mid, "version": by_id[mid]} for mid in sorted(by_id)]


def _parse_fingerprint_set(
    fingerprints: Sequence[Mapping[str, Any]] | None,
) -> set[tuple[str, int]] | None:
    if not fingerprints:
        return None
    parsed: set[tuple[str, int]] = set()
    seen_ids: set[str] = set()
    for item in fingerprints:
        if not isinstance(item, Mapping):
            return None
        mid = item.get("id")
        ver = item.get("version")
        if not isinstance(mid, str) or not mid.strip():
            return None
        if type(ver) is not int or ver <= 0:
            return None
        clean_id = mid.strip()
        if clean_id in seen_ids:
            return None
        seen_ids.add(clean_id)
        parsed.add((clean_id, ver))
    return parsed if parsed else None


def fingerprints_match(
    stored: Sequence[Mapping[str, Any]] | None,
    current: Sequence[Mapping[str, Any]] | None,
) -> bool:
    """Return True iff `stored` and `current` represent the exact same non-empty `(id, version)` set."""
    stored_set = _parse_fingerprint_set(stored)
    current_set = _parse_fingerprint_set(current)
    if stored_set is None or current_set is None:
        return False
    return stored_set == current_set


# ============================================================================
# Read-only confirmed-memory hygiene clustering (NEVER mutates/overwrites!)
# ============================================================================


@dataclass(frozen=True, slots=True)
class HygieneProposal:
    """Read-only suggestion card presented to the user for explicit confirmation."""

    proposal_kind: Literal["merge_duplicates", "archive_stale"]
    domain: str
    member_ids: tuple[str, ...]
    member_versions: tuple[int, ...]
    suggested_keep_id: str | None
    reason: str
    similarity: float | None = None
    requires_user_confirmation: bool = True


def _parse_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return None


def _keep_priority(row: Mapping[str, Any]) -> tuple[int, float, int]:
    user_authored = 1 if row.get("user_authored") is True else 0
    dt = _parse_utc(row.get("updated_at") or row.get("created_at"))
    ts = dt.timestamp() if dt is not None else 0.0
    length = len(str(row.get("content") or ""))
    return (user_authored, ts, length)


def cluster_confirmed_memories_for_hygiene(
    memories: Sequence[Mapping[str, Any]],
    *,
    vectors: Mapping[str, Sequence[float]] | None = None,
    overlap_threshold: float = 0.78,
    cosine_threshold: float = 0.84,
    stale_days: int = 180,
    transient_stale_days: int = 30,
    now: datetime | None = None,
) -> list[HygieneProposal]:
    """Identify duplicate or long-stale confirmed personal memories and emit READ-ONLY proposals.

    Safety invariants:
    - Pure function: NEVER mutates input dicts/lists or persists any write.
    - Strictly partitions by `(owner_id, domain, relationship_id)` so cross-user, cross-space,
      and personal-vs-shared records are NEVER clustered together.
    - Never touches `shared_fact`/`shared_ltm` or questionnaire `personal_preference` records.
    - Never proposes retiring a `user_authored` item in favor of an auto-inferred duplicate,
      and exempts `user_authored`, `core`, `identity`, and `rule` items from stale-archive prompts.
    - Every emitted `HygieneProposal` carries `requires_user_confirmation=True`.
    """
    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    proposals: list[HygieneProposal] = []

    # Partition eligible confirmed active personal memories strictly by scope boundary.
    partitions: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for row in memories or []:
        if not isinstance(row, Mapping):
            continue
        mid = row.get("id")
        ver = row.get("version")
        content = _normalize_text(row.get("content"))
        if not isinstance(mid, str) or not mid.strip() or not content:
            continue
        if type(ver) is not int or ver <= 0:
            continue
        if row.get("confirmation_state", "confirmed") != "confirmed":
            continue
        if row.get("lifecycle_state", "active") != "active":
            continue
        scope_type = str(row.get("scope_type") or "personal")
        if scope_type != "personal":
            continue
        domain = str(row.get("domain") or row.get("context_tag") or row.get("memory_type") or "personal")
        if domain in _EXEMPT_DOMAINS:
            continue
        owner_id = str(row.get("owner_id") or "")
        rel_id = str(row.get("relationship_id") or "")
        partitions.setdefault((owner_id, domain, rel_id), []).append(row)

    clustered_ids: set[str] = set()

    # 1) Same-domain duplicate-merge clusters
    for (_owner, domain, _rel), bucket in partitions.items():
        if len(bucket) < 2:
            continue
        n = len(bucket)
        norms = [_normalize_text(r.get("content")).casefold() for r in bucket]
        term_sets = [set(tokenize_zh_search(str(r.get("content") or ""))) for r in bucket]
        ids = [str(r["id"]).strip() for r in bucket]

        parent = list(range(n))
        pair_best_sim: dict[int, float] = {}

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(i: int, j: int, sim: float) -> None:
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[rj] = ri
                pair_best_sim[ri] = max(pair_best_sim.get(ri, 0.0), pair_best_sim.get(rj, 0.0), sim)
            else:
                pair_best_sim[ri] = max(pair_best_sim.get(ri, 0.0), sim)

        for i in range(n):
            text_i = str(bucket[i].get("content") or "")
            vec_i = vectors.get(ids[i]) if vectors else None
            for j in range(i + 1, n):
                text_j = str(bucket[j].get("content") or "")
                sim: float | None = None
                if norms[i] == norms[j]:
                    sim = 1.0
                elif not _has_factual_contrast(text_i, text_j):
                    vec_j = vectors.get(ids[j]) if vectors else None
                    if vec_i is not None and vec_j is not None:
                        cos = _cosine_similarity(vec_i, vec_j)
                        if cos >= cosine_threshold:
                            sim = cos
                    cov = _content_coverage(term_sets[i], term_sets[j])
                    if cov >= overlap_threshold:
                        sim = max(sim or 0.0, cov)
                if sim is not None:
                    union(i, j, sim)

        groups: dict[int, list[int]] = {}
        for idx in range(n):
            groups.setdefault(find(idx), []).append(idx)

        for root, indices in groups.items():
            if len(indices) < 2:
                continue
            members = [bucket[idx] for idx in indices]
            # Prefer user_authored first, then most recently updated, then richest content.
            best = max(members, key=_keep_priority)
            keep_id = str(best["id"]).strip()
            ordered_members = sorted(
                members,
                key=lambda r: (0 if str(r["id"]).strip() == keep_id else 1, str(r["id"]).strip()),
            )
            member_ids = tuple(str(r["id"]).strip() for r in ordered_members)
            member_versions = tuple(int(r["version"]) for r in ordered_members)
            clustered_ids.update(member_ids)
            sim_score = round(min(1.0, pair_best_sim.get(root, 1.0)), 3)
            proposals.append(
                HygieneProposal(
                    proposal_kind="merge_duplicates",
                    domain=domain,
                    member_ids=member_ids,
                    member_versions=member_versions,
                    suggested_keep_id=keep_id,
                    reason=f"发现 {len(member_ids)} 条高度相似的同类个人画像，可由你确认是否合并去重。",
                    similarity=sim_score,
                    requires_user_confirmation=True,
                )
            )

    # 2) Long-stale / expired archive proposals (exempting durable & user-authored memories)
    for (_owner, domain, _rel), bucket in partitions.items():
        stale_members: list[Mapping[str, Any]] = []
        for row in bucket:
            mid = str(row["id"]).strip()
            if mid in clustered_ids:
                continue
            if row.get("user_authored") is True:
                continue
            tier = str(row.get("memory_tier") or "").strip().lower()
            imp = str(row.get("importance_category") or "").strip().lower()
            if tier in _DURABLE_TIERS or imp in _DURABLE_IMPORTANCE:
                continue

            valid_until = _parse_utc(row.get("valid_until"))
            if valid_until is not None and valid_until <= ref_now:
                stale_members.append(row)
                continue

            stamp = _parse_utc(row.get("updated_at") or row.get("created_at"))
            if stamp is None:
                continue
            age_days = (ref_now - stamp).total_seconds() / 86400.0
            threshold = transient_stale_days if imp == "transient" else stale_days
            if math.isfinite(age_days) and age_days >= threshold:
                stale_members.append(row)

        if stale_members:
            ordered = sorted(stale_members, key=lambda r: str(r["id"]).strip())
            proposals.append(
                HygieneProposal(
                    proposal_kind="archive_stale",
                    domain=domain,
                    member_ids=tuple(str(r["id"]).strip() for r in ordered),
                    member_versions=tuple(int(r["version"]) for r in ordered),
                    suggested_keep_id=None,
                    reason=f"有 {len(ordered)} 条较早期的阶段性记录长期未更新或已到期，可由你确认是否归档整理。",
                    similarity=None,
                    requires_user_confirmation=True,
                )
            )

    return proposals
