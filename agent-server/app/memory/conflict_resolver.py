"""Conservative conflict classification chain for personal memory consolidation.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/construction/conflict_resolver_impl/pipeline.py
- jiuwen_memory/construction/conflict_resolver_impl/strategies.py
- jiuwen_memory/construction/evolver_impl/conflict_consolidator.py

Iron laws tailored for 知间（Between Us）:
- NEVER auto-confirms a candidate and NEVER silently overwrites an existing memory.
- Every allowed conflict stays in `candidate` (`REVIEW_REQUIRED`) state for explicit
  user review via the frontend confirmation card ("替换旧分析" vs "同时保留").
- Reuses `compare_validity` to block older evidence from overwriting a newer memory.
- Adds explicit caution messaging when the existing memory was manually edited by the
  user (`user_authored=True`).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Mapping

from app.memory.extraction_guards import compare_validity

ConflictKind = Literal[
    "temporal_correction",
    "factual_conflict",
    "both_valid_different_scope",
    "complementary",
]
RecommendedAction = Literal["review_replace", "review_keep_both", "block_stale"]

MAX_CONFLICT_REASON_CHARS = 200
USER_AUTHORED_CAUTION = "旧记忆由你手动编辑过，请谨慎核对。"

# Explicit change / preference-transition markers (Chinese + English).
# Exclude everyday time adverbs ("最近", "近期", "目前", "现在", "以后") on their own
# so situational habits like "周末最近喜欢在家做瑜伽" can coexist with weekday habits
# as `both_valid_different_scope` unless an explicit shift/replacement cue is present.
_EXPLICIT_CHANGE_RE = re.compile(
    r"(?:改为|改成|改到|改在|换成|换到|变成|变为|"
    r"调整为|调整到|不再|再也不|戒掉|停止|取消|更正|改喝|改吃|改去|改用|"
    r"从[^，,。！？!?]{1,12}(?:改|变成|变为|换成)|"
    r"(?:以前|之前)[^。！？!?；;\n]{1,24}(?:现在|如今)|"
    r"previously|no longer|switched to|changed to)",
    re.IGNORECASE,
)

# Negation markers used to detect polarity reversals between old and new statements.
_NEGATION_RE = re.compile(
    r"(?:不喜欢|不爱|不想|不吃|不喝|不去|不用|不做|不习惯|不再|再也不|讨厌|厌恶|反感|忌口|过敏|戒掉|从不|几乎不)"
)

# Clock / numeric quantity tokens used to detect same-attribute value updates.
_CLOCK_RE = re.compile(r"[0-9一二三四五六七八九十百两零]+\s*(?:点半?|时|[:：][0-9]{1,2})")
_QUANTITY_RE = re.compile(
    r"[0-9一二三四五六七八九十百两零]+\s*(?:次|杯|份|圈|元|块|斤|公里|千米|分钟|小时|毫升|公斤|克|天|周|遍)"
)

# Scope / context buckets for detecting two statements valid under different conditions.
# Each tuple is `(dimension, bucket_id, pattern)`.
_SCOPE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("week", "weekday", re.compile(r"(?:工作日|周一到周五|周一至周五|周中|上班日|上学日|平时上班)")),
    ("week", "weekend", re.compile(r"(?:周末|周六|周日|礼拜六|礼拜天|节假日|假期|放假|休息日)")),
    ("daypart", "morning", re.compile(r"(?:早上|早晨|清晨|上午|早起|晨间|早餐)")),
    ("daypart", "noon", re.compile(r"(?:中午|午间|午休|午餐|午饭)")),
    ("daypart", "afternoon", re.compile(r"(?:下午|午后|傍晚)")),
    ("daypart", "night", re.compile(r"(?:晚上|夜间|夜晚|睡前|熬夜|晚餐|晚饭|夜里)")),
    ("place", "home", re.compile(r"(?:在家|家里|居家|家中)")),
    ("place", "work", re.compile(r"(?:在公司|公司里|办公室|上班时|工位|职场|工作时|出差)")),
    ("place", "outdoor", re.compile(r"(?:户外|公园|室外|河边|山上|露营|旅行|旅游|外出|外面|在外面)")),
    ("place", "indoor_venue", re.compile(r"(?:健身房|室内|咖啡馆|咖啡厅|图书馆|书店|电影院)")),
    ("season", "summer", re.compile(r"(?:夏天|夏季|天热|热天|炎热)")),
    ("season", "winter", re.compile(r"(?:冬天|冬季|天冷|冷天|寒冷)")),
    ("season", "rainy", re.compile(r"(?:下雨|雨天|阴天)")),
    ("social", "solo", re.compile(r"(?:独处|一个人|独自|自己一个人)")),
    ("social", "with_others", re.compile(r"(?:和朋友|跟朋友|与朋友|和伴侣|跟伴侣|和家人|聚会|社交|约会|一起)")),
    ("state", "stressed", re.compile(r"(?:压力大|焦虑|疲倦|累的时候|难过|低落|心情不好|加班|忙的时候)")),
    ("state", "relaxed", re.compile(r"(?:放松|开心|轻松|空闲|状态好|有空)")),
)

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class ConflictAssessment:
    """Result of the conservative conflict classification chain (never auto-commits)."""

    allow_candidate: bool
    conflict_kind: ConflictKind
    conflict_reason: str
    recommended_action: RecommendedAction
    user_authored_caution: bool = False


def _bigrams(text: str) -> set[str]:
    norm = unicodedata.normalize("NFKC", text).casefold()
    units = _TOKEN_RE.findall(norm)
    if not units:
        return set()
    grams = set(units)
    for idx in range(len(units) - 1):
        grams.add(units[idx] + units[idx + 1])
    return grams


def _extract_scopes(text: str) -> dict[str, set[str]]:
    scopes: dict[str, set[str]] = {}
    for dimension, bucket, pattern in _SCOPE_PATTERNS:
        if pattern.search(text):
            scopes.setdefault(dimension, set()).add(bucket)
    return scopes


def _has_disjoint_scope(cand_text: str, prev_text: str) -> bool:
    """True when both memories specify disjoint conditions on at least one shared dimension."""
    cand_scopes = _extract_scopes(cand_text)
    prev_scopes = _extract_scopes(prev_text)
    for dim in set(cand_scopes) & set(prev_scopes):
        if cand_scopes[dim].isdisjoint(prev_scopes[dim]):
            return True
    # Also allow one memory carrying an explicit situational scope (e.g. "出差时" / "下雨天")
    # paired with a clearly different domain scope on the other when neither has an override cue.
    if cand_scopes and prev_scopes:
        cand_pairs = {(d, b) for d, bs in cand_scopes.items() for b in bs}
        prev_pairs = {(d, b) for d, bs in prev_scopes.items() for b in bs}
        if cand_pairs.isdisjoint(prev_pairs) and (
            ("week" in cand_scopes and "week" in prev_scopes)
            or ("season" in cand_scopes and "season" in prev_scopes)
            or ("place" in cand_scopes and "place" in prev_scopes)
            or ("social" in cand_scopes and "social" in prev_scopes)
            or ("state" in cand_scopes and "state" in prev_scopes)
        ):
            return True
    return False


def _extract_evidence_quotes(candidate: Mapping[str, Any]) -> str:
    evidence = candidate.get("evidence")
    if not isinstance(evidence, list):
        return ""
    parts: list[str] = []
    for item in evidence:
        if isinstance(item, Mapping):
            quote = item.get("quote")
            if isinstance(quote, str) and quote.strip():
                parts.append(quote.strip())
    return " ".join(parts)


def _has_attribute_shift(cand_text: str, prev_text: str) -> bool:
    """Detect negation polarity flip or clock/quantity value difference."""
    if bool(_NEGATION_RE.search(cand_text)) != bool(_NEGATION_RE.search(prev_text)):
        return True
    cand_clocks = set(_CLOCK_RE.findall(cand_text))
    prev_clocks = set(_CLOCK_RE.findall(prev_text))
    if cand_clocks and prev_clocks and cand_clocks != prev_clocks:
        return True
    cand_qty = set(_QUANTITY_RE.findall(cand_text))
    prev_qty = set(_QUANTITY_RE.findall(prev_text))
    if cand_qty and prev_qty and cand_qty != prev_qty:
        return True
    return False


def _is_complementary(cand_text: str, prev_text: str) -> bool:
    """True only when candidate elaborates previous without contradicting polarity or values."""
    if not cand_text or not prev_text:
        return False
    if _EXPLICIT_CHANGE_RE.search(cand_text):
        return False
    if _has_attribute_shift(cand_text, prev_text):
        return False
    if len(cand_text) < len(prev_text) + 4:
        return False
    prev_grams = _bigrams(prev_text)
    cand_grams = _bigrams(cand_text)
    if not prev_grams or not cand_grams:
        return False
    coverage = len(prev_grams & cand_grams) / len(prev_grams)
    return coverage >= 0.70 and len(cand_grams - prev_grams) >= 4


def _format_reason(base_reason: str, *, user_authored: bool) -> str:
    clean = _CTRL_RE.sub("", base_reason).strip()
    if user_authored:
        combined = f"{clean} {USER_AUTHORED_CAUTION}"
        if len(combined) <= MAX_CONFLICT_REASON_CHARS:
            return combined
        budget = MAX_CONFLICT_REASON_CHARS - len(USER_AUTHORED_CAUTION) - 1
        return f"{clean[: max(1, budget)].rstrip()} {USER_AUTHORED_CAUTION}"
    return clean[:MAX_CONFLICT_REASON_CHARS]


def classify_conflict(
    candidate: Mapping[str, Any],
    previous: Mapping[str, Any],
    candidate_time: str | datetime | None = None,
    existing_time: str | datetime | None = None,
    *,
    now: str | datetime | None = None,
) -> ConflictAssessment:
    """Classify a candidate vs existing personal memory conflict conservatively.

    Strategy chain order (aligned with upstream conservative policies):
    1. Temporal validity guard (`compare_validity`): blocks older evidence from
       overwriting a newer existing memory (`allow_candidate=False`).
    2. Explicit temporal correction / preference shift: explicit change cue or
       verified newer record with attribute/polarity shift -> `temporal_correction`.
    3. Different-scope coexistence: disjoint situational conditions (weekday vs weekend,
       home vs office, summer vs winter, solo vs social, etc.) without global override ->
       `both_valid_different_scope`.
    4. Complementary refinement: high containment elaboration without contradiction ->
       `complementary`.
    5. Conservative default fallback -> `factual_conflict`.

    Never auto-confirms or mutates state; every allowed outcome stays pending user review.
    """
    cand_text = str(candidate.get("content") or "").strip()
    prev_text = str(previous.get("content") or "").strip()
    user_authored = bool(previous.get("user_authored"))
    evidence_text = _extract_evidence_quotes(candidate)
    change_blob = f"{cand_text} {evidence_text}".strip()

    # 1. Temporal validity guard: block stale older evidence overwriting newer portrait.
    verdict = compare_validity(candidate_time, existing_time, now=now)
    if verdict.action == "older":
        return ConflictAssessment(
            allow_candidate=False,
            conflict_kind="factual_conflict",
            conflict_reason=_format_reason(
                "新提取依据早于已有记忆的更新时间，已拦截旧陈述覆写新画像。",
                user_authored=user_authored,
            ),
            recommended_action="block_stale",
            user_authored_caution=user_authored,
        )

    explicit_change = bool(_EXPLICIT_CHANGE_RE.search(change_blob))
    attribute_shift = _has_attribute_shift(cand_text, prev_text)

    # 2. Different-scope coexistence (only when there is no explicit global override cue).
    if not explicit_change and _has_disjoint_scope(cand_text, prev_text):
        return ConflictAssessment(
            allow_candidate=True,
            conflict_kind="both_valid_different_scope",
            conflict_reason=_format_reason(
                "两条记忆对应不同场景或条件（如时间、地点或状态不同），可以同时保留，请按实际决定。",
                user_authored=user_authored,
            ),
            recommended_action="review_keep_both",
            user_authored_caution=user_authored,
        )

    # 3. Temporal correction / preference update.
    if explicit_change or (verdict.action == "newer" and attribute_shift):
        reason = (
            "近期记录显示你的习惯或偏好发生了明确变化，请核对后决定替换旧分析或同时保留。"
            if explicit_change
            else "较新的记录在具体时间、数量或态度上与旧记忆不同，可能属于偏好更新，请核对。"
        )
        return ConflictAssessment(
            allow_candidate=True,
            conflict_kind="temporal_correction",
            conflict_reason=_format_reason(reason, user_authored=user_authored),
            recommended_action="review_replace",
            user_authored_caution=user_authored,
        )

    # 4. Complementary elaboration.
    if _is_complementary(cand_text, prev_text):
        return ConflictAssessment(
            allow_candidate=True,
            conflict_kind="complementary",
            conflict_reason=_format_reason(
                "新发现像是对旧记忆的补充细化，两条可能并不矛盾，可按需替换或同时保留。",
                user_authored=user_authored,
            ),
            recommended_action="review_keep_both",
            user_authored_caution=user_authored,
        )

    # 5. Conservative default: factual conflict escalated to user review.
    return ConflictAssessment(
        allow_candidate=True,
        conflict_kind="factual_conflict",
        conflict_reason=_format_reason(
            "新旧两条记忆在具体内容上存在冲突，请由你核对哪一条更符合当前情况。",
            user_authored=user_authored,
        ),
        recommended_action="review_replace",
        user_authored_caution=user_authored,
    )
