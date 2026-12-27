"""Zero-memory Chinese BM25, multi-channel fusion, dual-path thresholding, and banded secondary ranking.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/retrieval/fuser_impl/bm25_scored_fuser.py
- jiuwen_memory/retrieval/fuser_impl/score_max_fuser.py
- jiuwen_memory/retrieval/fuser_impl/weighted_rrf_fuser.py
- jiuwen_memory/retrieval/fuser_impl/secondary_scorer/default_secondary_scorer.py
- jiuwen_memory/retrieval/retriever_impl/pipeline_retriever.py:apply_threshold

Design constraints for 知间 (2C4G lightweight + zero-noise recall):
- No `jieba` / `torch` / heavy dictionary: uses stopword-filtered CJK 2-grams with
  single-char fallback and ASCII word/number tokens for <1ms BM25 over authorized candidates.
- Uncalibrated paths (rerank disabled or degraded) strictly preserve raw signal floors so
  within-batch max normalization can NEVER promote irrelevant memories (100% MR16 safety).
- `apply_threshold` defaults to `min_results=0` (never backfills irrelevant noise).
- `secondary_rank` runs ONLY on calibrated (post-rerank) scores with band-head anchoring.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, TypeVar

from app.memory.importance import importance_score_for_category, normalize_importance_category

T = TypeVar("T")

_BAND_EPSILON = 1e-9
_SECONDS_PER_DAY = 86400.0
_DEFAULT_IMPORTANCE = 0.50

# Structural particles safe to split on without breaking ordinary compounds
# (keeps "目的" and "的确" intact). Never include negation characters (不/没/别/无/非/未).
_ZH_SPLIT_PARTICLE_RE = re.compile(r"(?:(?<!目)的(?!确)|[了吗呢吧啊呀哦哈嘛啦])")
_SEGMENT_RE = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")

# Single CJK characters that carry no standalone retrieval value when isolated.
_ZH_STOP_CHARS: frozenset[str] = frozenset(
    "的了吗呢吧啊呀哦哈嘛啦么我你他她它这那是就在有和与跟及或都也还很太真更最挺把被给对向从到为得地着过谁哪几"
)

# High-frequency Chinese filler bigrams (strictly excludes negation words like 不吃/不要/别放).
_ZH_STOP_BIGRAMS: frozenset[str] = frozenset({
    "我的", "你的", "他的", "她的", "我们", "你们", "他们", "自己",
    "这个", "那个", "这些", "那些", "这里", "那里", "这样", "那样",
    "什么", "怎么", "怎样", "哪里", "哪儿", "多少", "几个", "几时",
    "一下", "一些", "一点", "有点", "有些", "一般", "一直", "平时",
    "之前", "以前", "以后", "之后", "现在", "最近", "刚才", "刚刚",
    "可以", "能够", "应该", "需要", "觉得", "感觉", "其实", "大概",
    "因为", "所以", "如果", "但是", "不过", "然后", "还是", "或者",
    "帮我", "请问", "告诉", "知道", "记得", "时候", "事情", "东西",
    "怎么办", "是不是", "有没有", "怎么了",
})

_ZH_NEGATION_CHARS: frozenset[str] = frozenset("不没别无非未莫勿")

_EN_STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with",
    "is", "are", "was", "were", "be", "been", "being", "has", "have", "had",
    "do", "does", "did", "it", "its", "this", "that", "these", "those",
    "my", "your", "his", "her", "our", "their", "me", "you", "he", "she", "we", "they",
    "what", "when", "where", "who", "which", "how", "about", "from", "by", "as",
})

_DOMAIN_IMPORTANCE_PRIOR: dict[str, float] = {
    "personal_preference": 0.90,
    "shared_fact": 0.75,
    "shared_ltm": 0.75,
    "personal_chat": 0.65,
    "personal_inferred": 0.55,
    "personal_ltm": 0.55,
}

VALID_FUSION_MODES: frozenset[str] = frozenset({"legacy", "score_max", "weighted_rrf"})


def normalize_fusion_mode(mode: str | None) -> str:
    cleaned = (mode or "score_max").strip().lower()
    return cleaned if cleaned in VALID_FUSION_MODES else "score_max"


def tokenize_zh_search(text: str) -> list[str]:
    """Zero-memory Chinese + English search tokenizer (stopword-filtered CJK 2-grams + ASCII).

    Preserves term frequency (returns a list, not a set) for Okapi BM25.
    Never strips negation characters (`不/没/别/无/非/未`) so preference polarity is preserved.
    """
    if not text:
        return []
    normalized = unicodedata.normalize("NFKC", str(text)).lower()
    # Split CJK stretches on unambiguous particles so "我的猫砂" -> ["猫砂"], "喝的咖啡" -> ["喝", "咖啡"].
    cleaned = _ZH_SPLIT_PARTICLE_RE.sub(" ", normalized)
    tokens: list[str] = []
    for seg in _SEGMENT_RE.findall(cleaned):
        if seg[0].isascii():
            if seg in _EN_STOPWORDS:
                continue
            if len(seg) >= 2 or seg.isdigit():
                tokens.append(seg)
            continue

        # CJK segment
        seg_len = len(seg)
        if seg_len == 1:
            if seg not in _ZH_STOP_CHARS or seg in _ZH_NEGATION_CHARS:
                tokens.append(seg)
            continue

        emitted_in_seg = 0
        for i in range(seg_len - 1):
            bg = seg[i:i + 2]
            if bg in _ZH_STOP_BIGRAMS:
                continue
            c0, c1 = bg[0], bg[1]
            if (
                c0 in _ZH_STOP_CHARS
                and c1 in _ZH_STOP_CHARS
                and c0 not in _ZH_NEGATION_CHARS
                and c1 not in _ZH_NEGATION_CHARS
            ):
                continue
            tokens.append(bg)
            emitted_in_seg += 1

        # Single-char fallback if every bigram in this segment was filtered as filler
        # but the segment contains a substantive character.
        if emitted_in_seg == 0:
            for ch in seg:
                if ch not in _ZH_STOP_CHARS:
                    tokens.append(ch)
    return tokens


def bm25_scores(
    query_tokens: Sequence[str],
    doc_token_lists: Sequence[Sequence[str]],
    *,
    k1: float = 1.2,
    b: float = 0.75,
) -> list[float]:
    """Compute Lucene `BM25Similarity` scores over a bounded authorized candidate pool.

    Formula (aligned with `bm25_scored_fuser.py`):
        idf(t)   = log(1 + (N - df(t) + 0.5) / (df(t) + 0.5))
        score(d) = sum_{t in q} idf(t) * tf(t, d) * (k1 + 1) / (tf(t, d) + k1 * (1 - b + b * dl / avgdl))
    """
    n = len(doc_token_lists)
    if n == 0 or not query_tokens:
        return [0.0] * n

    freqs = [Counter(doc) for doc in doc_token_lists]
    df: Counter[str] = Counter()
    for freq in freqs:
        df.update(freq.keys())

    total_len = sum(len(doc) for doc in doc_token_lists)
    avgdl = (total_len / n) if total_len > 0 else 1.0
    idf = {
        term: math.log(1.0 + (n - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
        for term in set(query_tokens)
    }

    scores: list[float] = []
    for doc, freq in zip(doc_token_lists, freqs):
        norm = k1 * (1.0 - b + b * (len(doc) / avgdl))
        score = 0.0
        for term in query_tokens:
            tf = freq.get(term, 0)
            if tf:
                score += idf[term] * tf * (k1 + 1.0) / (tf + norm)
        scores.append(score)
    return scores


@dataclass(frozen=True, slots=True)
class CandidateSignals:
    """Raw per-channel signals for a single already-authorized candidate memory."""

    item_id: str
    legacy_lexical: float = 0.0
    bm25_raw: float = 0.0
    bm25_matched_terms: int = 0
    query_unique_terms: int = 0
    has_ascii_match: bool = False
    vector_score: float | None = None
    alias_hit: bool = False
    time_boost: float = 0.0
    time_standalone_score: float = 0.0


@dataclass(frozen=True, slots=True)
class FusedScore:
    """Dual-scale fusion output: safe uncalibrated floor + coarse ranking score."""

    item_id: str
    uncalibrated_score: float
    coarse_score: float
    lexical_signal: float
    vector_signal: float
    bm25_admitted: bool
    winning_channel: str  # "semantic" | "lexical" | "alias" | "time" | "none"


def bm25_to_floor_score(
    bm25_raw: float,
    matched_terms: int,
    query_unique_terms: int,
    *,
    has_ascii_match: bool = False,
) -> tuple[bool, float]:
    """Map raw BM25 into a conservative [0, 0.72] floor score without batch-max inflation.

    Guards against accidental single-bigram collisions on long unrelated queries:
    requires either >= 2 distinct matched query terms, a short query (<= 3 unique
    query terms), or an explicit ASCII identifier/brand match (len >= 3, e.g. `notion`).
    """
    if bm25_raw <= 0.0 or not math.isfinite(bm25_raw) or matched_terms <= 0 or query_unique_terms <= 0:
        return False, 0.0
    coverage = min(1.0, matched_terms / query_unique_terms)
    admitted = matched_terms >= 2 or query_unique_terms <= 3 or has_ascii_match
    if not admitted:
        return False, 0.0
    saturated = 1.0 - math.exp(-bm25_raw / 2.5)
    score = 0.25 + 0.45 * saturated * (0.5 + 0.5 * coverage)
    return True, min(0.72, score)


def fuse_candidates(
    signals: Sequence[CandidateSignals],
    *,
    mode: str = "score_max",
    strict_vector_threshold: float = 0.48,
    coarse_vector_threshold: float | None = None,
    lexical_weight: float = 1.0,
    vector_weight: float = 1.0,
    rrf_k: int = 60,
) -> dict[str, FusedScore]:
    """Fuse lexical (legacy + BM25), vector, alias, and soft time signals.

    Modes:
    - ``legacy``: exact Phase 0 max(legacy_lexical, strict_vector, alias) without BM25.
    - ``score_max`` (default): channel-max normalization + CombMAX for coarse ranking,
      while strictly preserving `uncalibrated_score` floor so fallback never leaks noise.
    - ``weighted_rrf``: weighted Reciprocal Rank Fusion over active channels for coarse
      ranking, while strictly preserving `uncalibrated_score` floor.
    """
    effective_mode = normalize_fusion_mode(mode)
    coarse_vec_thr = strict_vector_threshold if coarse_vector_threshold is None else coarse_vector_threshold
    rerank_coarse_active = (
        coarse_vector_threshold is not None
        and coarse_vector_threshold < strict_vector_threshold
    )

    if not signals:
        return {}

    per_item: dict[str, dict[str, Any]] = {}
    lex_channel: list[tuple[str, float]] = []
    vec_channel: list[tuple[str, float]] = []
    alias_channel: list[tuple[str, float]] = []

    for sig in signals:
        if effective_mode == "legacy":
            bm25_ok, bm25_floor = False, 0.0
            lex_floor = sig.legacy_lexical if math.isfinite(sig.legacy_lexical) and sig.legacy_lexical > 0.0 else 0.0
            lex_coarse_raw = lex_floor
        else:
            bm25_ok, bm25_floor = bm25_to_floor_score(
                sig.bm25_raw,
                sig.bm25_matched_terms,
                sig.query_unique_terms,
                has_ascii_match=sig.has_ascii_match,
            )
            legacy_clean = sig.legacy_lexical if math.isfinite(sig.legacy_lexical) and sig.legacy_lexical > 0.0 else 0.0
            lex_floor = max(legacy_clean, bm25_floor)
            if bm25_ok:
                lex_coarse_raw = sig.bm25_raw
            elif legacy_clean > 0.0:
                lex_coarse_raw = legacy_clean
            elif (
                rerank_coarse_active
                and sig.bm25_matched_terms >= 1
                and math.isfinite(sig.bm25_raw)
                and sig.bm25_raw >= 0.85
            ):
                # Single rare 2-char Chinese core term (1 bigram) with strong BM25 IDF:
                # keep uncalibrated_score strictly conservative (0.0), while admitting into
                # the coarse rerank pool so the cross-encoder can judge true relevance.
                lex_coarse_raw = sig.bm25_raw * 0.5
            else:
                lex_coarse_raw = 0.0

        vec_raw = (
            sig.vector_score
            if (sig.vector_score is not None and math.isfinite(sig.vector_score))
            else None
        )
        vec_strict = vec_raw if (vec_raw is not None and vec_raw >= strict_vector_threshold) else 0.0
        vec_coarse = vec_raw if (vec_raw is not None and vec_raw >= coarse_vec_thr) else 0.0
        alias_floor = 0.30 if sig.alias_hit else 0.0

        # Conservative uncalibrated score: never inflated by batch-max division!
        base_uncal = max(lex_floor, vec_strict, alias_floor)
        winning = "none"
        if vec_strict > 0.0 and vec_strict >= lex_floor and vec_strict >= alias_floor:
            winning = "semantic"
        elif lex_floor > 0.0 and lex_floor >= alias_floor:
            winning = "lexical"
        elif alias_floor > 0.0:
            winning = "alias"

        time_bonus = max(0.0, sig.time_boost) if math.isfinite(sig.time_boost) else 0.0
        standalone_time = max(0.0, sig.time_standalone_score) if math.isfinite(sig.time_standalone_score) else 0.0
        if base_uncal > 0.0 and time_bonus > 0.0:
            base_uncal = min(1.0, base_uncal + time_bonus)
        elif base_uncal <= 0.0 and standalone_time > 0.0:
            base_uncal = min(1.0, standalone_time)
            winning = "time"

        per_item[sig.item_id] = {
            "uncal": base_uncal,
            "lex_floor": lex_floor,
            "vec_strict": vec_strict,
            "bm25_ok": bm25_ok,
            "winning": winning,
            "time_bonus": time_bonus,
            "standalone_time": standalone_time,
        }
        if lex_coarse_raw > 0.0:
            lex_channel.append((sig.item_id, lex_coarse_raw))
        if vec_coarse > 0.0:
            vec_channel.append((sig.item_id, vec_coarse))
        if alias_floor > 0.0:
            alias_channel.append((sig.item_id, alias_floor))

    coarse_scores: dict[str, float] = {sig.item_id: 0.0 for sig in signals}
    if effective_mode == "legacy":
        for sig in signals:
            coarse_scores[sig.item_id] = per_item[sig.item_id]["uncal"]
    elif effective_mode == "score_max":
        max_lex = max((s for _, s in lex_channel), default=0.0)
        max_vec = max((s for _, s in vec_channel), default=0.0)
        if max_lex > 0.0:
            for item_id, score in lex_channel:
                contrib = lexical_weight * (score / max_lex)
                if contrib > coarse_scores[item_id]:
                    coarse_scores[item_id] = contrib
        if max_vec > 0.0:
            for item_id, score in vec_channel:
                contrib = vector_weight * (score / max_vec)
                if contrib > coarse_scores[item_id]:
                    coarse_scores[item_id] = contrib
        for item_id, _ in alias_channel:
            coarse_scores[item_id] = max(coarse_scores[item_id], 0.60 * lexical_weight)
        for item_id, meta in per_item.items():
            if coarse_scores[item_id] > 0.0 and meta["time_bonus"] > 0.0:
                coarse_scores[item_id] += meta["time_bonus"]
            elif coarse_scores[item_id] <= 0.0 and meta["standalone_time"] > 0.0:
                coarse_scores[item_id] = meta["standalone_time"]
    else:  # weighted_rrf
        k = max(1, int(rrf_k))
        for channel_items, weight in (
            (lex_channel, lexical_weight),
            (vec_channel, vector_weight),
            (alias_channel, 0.5 * lexical_weight),
        ):
            ranked = sorted(channel_items, key=lambda pair: pair[1], reverse=True)
            for rank, (item_id, _) in enumerate(ranked):
                coarse_scores[item_id] += weight / (k + rank + 1)
        for item_id, meta in per_item.items():
            if coarse_scores[item_id] > 0.0 and meta["time_bonus"] > 0.0:
                coarse_scores[item_id] += meta["time_bonus"] * 0.05
            elif coarse_scores[item_id] <= 0.0 and meta["standalone_time"] > 0.0:
                coarse_scores[item_id] = meta["standalone_time"] * 0.01

    return {
        item_id: FusedScore(
            item_id=item_id,
            uncalibrated_score=meta["uncal"],
            coarse_score=coarse_scores[item_id],
            lexical_signal=meta["lex_floor"],
            vector_signal=meta["vec_strict"],
            bm25_admitted=meta["bm25_ok"],
            winning_channel=meta["winning"],
        )
        for item_id, meta in per_item.items()
    }


def apply_threshold(
    items: Sequence[T],
    *,
    calibrated: bool,
    min_score: float = 0.25,
    min_score_ratio: float = 0.45,
    min_results: int = 0,
    min_score_ratio_uncalibrated: float = 0.0,
    ratio_protect_score: float = 0.28,
) -> tuple[list[T], dict[str, Any]]:
    """Apply dual-path relevance threshold, returning `(kept_items, zero_pii_detail)`.

    - Calibrated path (post-rerank): enforces absolute `min_score` and trims borderline
      lower-tier scores (`< ratio_protect_score`, default 0.28) that also fall below
      `min_score_ratio * top_score`, protecting clearly relevant calibrated hits (`>= 0.28`)
      from over-cutting when `top_score` is near 1.0.
    - Uncalibrated path (rerank off or degraded): enforces raw floor `min_score` and
      optional `min_score_ratio_uncalibrated` (default 0.0 so alias hits at 0.30 are kept).
    - 知间 defaults `min_results=0` so unrelated queries return empty rather than noise.
    """
    n_in = len(items)
    positive = sorted(
        (item for item in items if math.isfinite(float(getattr(item, "score", 0.0))) and float(getattr(item, "score", 0.0)) > 0.0),
        key=lambda item: float(getattr(item, "score", 0.0)),
        reverse=True,
    )
    abs_min = max(0.0, float(min_score))
    ratio = max(0.0, float(min_score_ratio if calibrated else min_score_ratio_uncalibrated))
    protect_floor = max(0.0, float(ratio_protect_score)) if calibrated else 0.0

    if not positive:
        return [], {
            "calibrated": calibrated,
            "threshold": round(abs_min, 4),
            "relevant_count": 0,
            "dropped": n_in,
        }

    top_score = float(getattr(positive[0], "score", 0.0))
    n_pass = 0
    for item in positive:
        sc = float(getattr(item, "score", 0.0))
        if abs_min > 0.0 and sc < abs_min:
            break
        if (
            ratio > 0.0
            and top_score > 0.0
            and sc < ratio * top_score
            and (not calibrated or protect_floor <= 0.0 or sc < protect_floor)
        ):
            break
        n_pass += 1

    floor = max(0, int(min_results))
    keep_n = max(n_pass, floor)
    kept = positive[:keep_n]
    return kept, {
        "calibrated": calibrated,
        "threshold": round(abs_min, 4),
        "relevant_count": len(kept),
        "dropped": n_in - len(kept),
    }


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _hyperbolic_recency(updated_at: datetime | None, now: datetime, tau_days: float) -> float:
    """Hyperbolic recency `1 / (1 + age_days / tau_days)`; missing -> 0.0, future -> 1.0."""
    if updated_at is None:
        return 0.0
    age_days = (_as_utc(now) - _as_utc(updated_at)).total_seconds() / _SECONDS_PER_DAY
    if age_days <= 0.0:
        return 1.0
    return 1.0 / (1.0 + age_days / tau_days)


def _item_importance(item: Any) -> float:
    explicit = getattr(item, "importance", None)
    if explicit is not None and not isinstance(explicit, bool):
        try:
            val = float(explicit)
            if math.isfinite(val):
                return min(1.0, max(0.0, val))
        except (TypeError, ValueError):
            pass
    explicit_category = normalize_importance_category(getattr(item, "importance_category", None))
    if explicit_category is not None:
        return importance_score_for_category(explicit_category)
    if getattr(item, "can_draft", False):
        return 0.65
    domain = str(getattr(item, "domain", "") or "")
    return _DOMAIN_IMPORTANCE_PRIOR.get(domain, _DEFAULT_IMPORTANCE)


def secondary_rank_with_detail(
    items: Sequence[T],
    *,
    calibrated: bool,
    score_band: float = 0.05,
    tau_days: float = 30.0,
    importance_weight: float = 0.5,
    recency_weight: float = 0.5,
    now: datetime | None = None,
) -> tuple[list[T], dict[str, Any]]:
    """Band-head anchored tie-break ranking (only runs when `calibrated=True`).

    Strictly preserves inter-band relevance order while sorting within each band
    (width <= `score_band`) by `importance * importance_weight + recency * recency_weight`.
    """
    item_list = list(items)
    if not calibrated:
        return item_list, {"skipped": True, "reason": "uncalibrated", "secondary_reordered": 0}
    if len(item_list) <= 1:
        return item_list, {"skipped": True, "reason": "too_few", "secondary_reordered": 0}

    band_width = max(0.0, float(score_band))
    tau = max(1e-6, float(tau_days))
    ref_now = _as_utc(now or datetime.now(timezone.utc))

    bands: list[list[T]] = []
    band_start = float(getattr(item_list[0], "score", 0.0))
    current: list[T] = []
    for item in item_list:
        sc = float(getattr(item, "score", 0.0))
        if sc >= band_start - band_width - _BAND_EPSILON:
            current.append(item)
        else:
            bands.append(current)
            current = [item]
            band_start = sc
    bands.append(current)

    def _sec_key(obj: T) -> float:
        imp = _item_importance(obj)
        rec = _hyperbolic_recency(getattr(obj, "updated_at", None), ref_now, tau)
        return imp * importance_weight + rec * recency_weight

    ordered: list[T] = []
    for band in bands:
        if len(band) == 1:
            ordered.extend(band)
        else:
            # Python's Timsort is stable: equal secondary keys keep original relevance order.
            ordered.extend(sorted(band, key=lambda obj: -_sec_key(obj)))

    reordered = sum(1 for before, after in zip(item_list, ordered) if before is not after)
    return ordered, {
        "skipped": False,
        "secondary_reordered": reordered,
    }


def secondary_rank(
    items: Sequence[T],
    *,
    calibrated: bool,
    score_band: float = 0.05,
    tau_days: float = 30.0,
    importance_weight: float = 0.5,
    recency_weight: float = 0.5,
    now: datetime | None = None,
) -> list[T]:
    """Return band-anchored secondary-ranked items (no-op unless `calibrated=True`)."""
    ranked, _ = secondary_rank_with_detail(
        items,
        calibrated=calibrated,
        score_band=score_band,
        tau_days=tau_days,
        importance_weight=importance_weight,
        recency_weight=recency_weight,
        now=now,
    )
    return ranked
