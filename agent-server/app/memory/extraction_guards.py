"""Extraction and consolidation safety guards for 知间（Between Us）.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/construction/prompt_guard.py & common/text_split.py (lossless chunking)
- jiuwen_memory/construction/common.py (short-reference ID map & shell stripping)
- jiuwen_memory/construction/extractor_impl/observation_time.py (observation_date context)
- jiuwen_memory/construction/evolver_impl/temporal_validity.py (compare_validity)
- jiuwen_memory/construction/message_role.py (role fencing against prompt spoofing)
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal

BEIJING_TZ = timezone(timedelta(hours=8))
CONTENT_MAX_UNIT_CHARS = 4000

_SHELL_REF_RE = re.compile(r"^\s*\[\s*(?:ID\s*:\s*)?(?P<id>[^\[\]]+?)\s*\]\s*$", re.IGNORECASE)
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_ORDINAL_DIGITS_RE = re.compile(r"^[1-9]\d*$")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CLOSING_CONTENT_TAG_RE = re.compile(r"<\s*/\s*message_content\b", re.IGNORECASE)
_SAFE_ROLE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_SENTENCE_END_CHARS = frozenset("。！？!?；;.")

# Third-party habit guard: catches memories whose grammatical subject is a third party
# describing that person's own habit/preference/allergy, while preserving user-subject
# relationship styles ("我希望和对方沟通时先冷静") and user emotional triggers
# ("对方语气重时我会感到委屈").
_TIME_OR_MODAL_PREFIX = (
    r"(?:(?:平时|通常|一般|每天|每周|每月|周末|最近|目前|现在|一直|总是|经常|据说|听说|好像|似乎)[，,\s]*){0,2}"
)
_THIRD_PARTY_NOUN = (
    r"(?:(?:我|用户|本人|你)(?:的)?)?"
    r"(?:(?:同事|朋友|室友|同学|老板|领导|上司|客户|邻居|闺蜜|哥们|伙伴|搭档"
    r"|伴侣|对象|对方|另一半|爱人|男友|女友|男朋友|女朋友|老公|老婆"
    r"|爸爸|妈妈|老爸|老妈|父亲|母亲|爸妈|父母|哥哥|姐姐|弟弟|妹妹|家人|亲戚|孩子|小孩|儿子|女儿)"
    r"(?:(?:小|老|阿|大)?[\u4e00-\u9fff]{1,2}|[A-Za-z]{2,12})?"
    r"|(?:(?:我|用户|本人|你)(?:的)?)(?:爸|妈|哥|姐|弟|妹))"
)
_THIRD_PARTY_SUBJECT = rf"(?:{_THIRD_PARTY_NOUN}|他|她|TA|ta)"
_PREDICATE_MODIFIERS = (
    r"(?:平时|通常|一般|每天|天天|每晚|每早|每周|每月|周末|早上|上午|中午|下午|午后|傍晚|晚上|凌晨|"
    r"睡前|饭后|早起|晚饭后|午饭后|熬夜|准时|总是|经常|一直|常常|"
    r"[0-9一二三四五六七八九十百两零]+(?:[:：][0-9]{1,2}|点半?|时)(?:前|后|左右|多|准时)?|"
    r"雷打不动|固定|比较|很|特别|非常|更|最|都|也|不太|从不|不再|已经|目前|最近|现在|还|会|爱|偏|"
    r"对[^\s，,。！？!?]{1,8})*"
)
_ROUTINE_CUE = r"(?:平时|通常|一般|每天|天天|每晚|每早|每周|每月|周末|总是|经常|一直|常常|雷打不动|固定|从不|不再)"
_HABIT_PREDICATE = (
    r"(?:喜欢|喜爱|偏爱|偏好|爱好|习惯|倾向于?|热衷于?|讨厌|厌恶|反感"
    r"|不喜欢|不爱|不吃|不喝|忌口|过敏|害怕|擅长|坚持|戒掉|改为|改成)"
)
_ROUTINE_ACTION_PREDICATE = r"(?:喝|吃|抽|跑|睡|打|玩|看|点|买|泡|练)"
_THIRD_PARTY_HABIT_RE = re.compile(
    rf"^\s*{_TIME_OR_MODAL_PREFIX}(?P<subject>{_THIRD_PARTY_SUBJECT})"
    rf"(?:们)?\s*(?:{_PREDICATE_MODIFIERS}{_HABIT_PREDICATE}"
    rf"|{_PREDICATE_MODIFIERS}{_ROUTINE_CUE}{_PREDICATE_MODIFIERS}{_ROUTINE_ACTION_PREDICATE})"
)
_USER_EXPERIENCER_RE = re.compile(
    r"(?:让我|使我|令我|叫我|我会|我容易|我感到|我觉得|我希望|我需要|我更想|我想要|我偏好|我喜欢|我习惯"
    r"|(?:给|陪|帮|替|为|安抚|安慰|缓解|支持|提醒|照顾|鼓励|陪伴|拥抱|倾听)我"
    r"|对我来说|于我而言"
    r"|让你|使你|令你|叫你|你会|你容易|你感到|你觉得|你希望|你需要|你更想|你想要|你偏好|你喜欢|你习惯"
    r"|(?:给|陪|帮|替|为|安抚|安慰|缓解|支持|提醒|照顾|鼓励|陪伴|拥抱|倾听)你)"
)
_FIRST_OR_SECOND_SELF_PREFIX_RE = re.compile(
    r"^\s*(?:我|本人|用户|你)(?!的?(?:同事|朋友|室友|同学|老板|领导|上司|客户|邻居|闺蜜|哥们|伙伴|搭档"
    r"|伴侣|对象|对方|另一半|爱人|男友|女友|男朋友|女朋友|老公|老婆"
    r"|爸爸|妈妈|老爸|老妈|爸|妈|父亲|母亲|爸妈|父母|哥哥|姐姐|弟弟|妹妹|哥|姐|弟|妹|家人|亲戚|孩子|小孩|儿子|女儿))"
)


def chunk_content_lossless(text: str, max_chars: int = CONTENT_MAX_UNIT_CHARS) -> list[str]:
    """Split long content losslessly into chunks <= `max_chars` without middle truncation.

    Invariants:
    - `"".join(chunks) == text` (zero bytes lost).
    - Every chunk is a strict contiguous substring of `text`, guaranteeing SQL `strpos`
      evidence verification succeeds for any quote extracted from any chunk.
    - Prefers paragraph (`\\n\\n`), line (`\\n`), then sentence boundaries before hard cut.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a str")
    if max_chars <= 0 or len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    n = len(text)
    start = 0
    while start < n:
        remaining = n - start
        if remaining <= max_chars:
            chunks.append(text[start:])
            break

        window_end = start + max_chars
        min_preferred = start + max(1, max_chars // 2)
        cut: int | None = None

        # 1. Prefer paragraph break (`\n\n`) ending within the window.
        para_idx = text.rfind("\n\n", start, window_end - 1)
        if para_idx >= start:
            candidate_cut = para_idx + 2
            if candidate_cut > start and candidate_cut <= window_end:
                cut = candidate_cut

        # 2. Fall back to a single newline in the second half of the window.
        if cut is None:
            nl_idx = text.rfind("\n", min_preferred, window_end)
            if nl_idx >= min_preferred:
                cut = nl_idx + 1

        # 3. Fall back to a sentence-ending punctuation mark in the second half.
        if cut is None:
            for pos in range(window_end - 1, min_preferred - 1, -1):
                if text[pos] in _SENTENCE_END_CHARS:
                    cut = pos + 1
                    break

        # 4. Hard cut at `max_chars` when no boundary exists.
        if cut is None or cut <= start or cut > window_end:
            cut = window_end

        chunks.append(text[start:cut])
        start = cut

    return chunks


def strip_reference_shell(raw: str) -> str:
    """Strip LLM-echoed reference wrappers such as `[ID: s1]` or `[m1]`."""
    cleaned = raw.strip()
    matched = _SHELL_REF_RE.match(cleaned)
    return matched.group("id").strip() if matched else cleaned


def is_ordinal_reference(reference: str, *, prefix: str = "") -> bool:
    """Validate 1-based ordinal reference with optional prefix; rejects 0, leading zeros, and UUIDs."""
    if not isinstance(reference, str) or not reference:
        return False
    if _UUID_RE.search(reference):
        return False
    if prefix:
        if not reference.startswith(prefix):
            return False
        digits = reference[len(prefix) :]
    else:
        digits = reference
    return _ORDINAL_DIGITS_RE.fullmatch(digits) is not None


def build_prompt_id_map(
    ids: Sequence[str],
    prefix: str = "",
) -> tuple[dict[str, str], dict[str, str]]:
    """Build bidirectional `(real_id -> short_ref, short_ref -> real_id)` maps starting at 1."""
    if not isinstance(prefix, str):
        raise ValueError("prefix must be a string")
    id_to_prompt: dict[str, str] = {}
    prompt_to_id: dict[str, str] = {}
    for idx, raw_id in enumerate(ids, start=1):
        real_id = str(raw_id).strip()
        if not real_id:
            raise ValueError("prompt id source must not be empty")
        if real_id in id_to_prompt:
            raise ValueError(f"duplicate prompt id source: {real_id!r}")
        short_ref = f"{prefix}{idx}"
        id_to_prompt[real_id] = short_ref
        prompt_to_id[short_ref] = real_id
    return id_to_prompt, prompt_to_id


def resolve_prompt_id(
    raw: object,
    prompt_to_id: Mapping[str, str],
    *,
    prefix: str = "",
) -> str | None:
    """Normalize a model-returned short reference and map it back to the real ID.

    Strips `[ID: ...]` / `[...]` shells, rejects `0`, leading zeros (`01`, `s01`),
    and raw UUIDs, and never falls back to matching unmapped real IDs.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        return None
    ref = strip_reference_shell(str(raw))
    if not ref or _UUID_RE.search(ref):
        return None
    if prefix:
        if not is_ordinal_reference(ref, prefix=prefix):
            return None
    else:
        # When prefix is unspecified, still reject bare "0" or leading-zero numbers like "01".
        if ref.isdigit() and not _ORDINAL_DIGITS_RE.fullmatch(ref):
            return None
        # Also reject prefixed leading-zero patterns like "s0" / "m01".
        tail_digits = re.search(r"\d+$", ref)
        if tail_digits and not _ORDINAL_DIGITS_RE.fullmatch(tail_digits.group(0)):
            return None
    return prompt_to_id.get(ref)


def parse_aware_utc(ts: str | datetime | None) -> datetime | None:
    """Parse a timezone-aware timestamp into UTC. Naive/missing/invalid inputs return None."""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        if ts.utcoffset() is None:
            return None
        return ts.astimezone(timezone.utc)
    if isinstance(ts, str):
        cleaned = ts.strip()
        if not cleaned:
            return None
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.utcoffset() is None:
            return None
        return dt.astimezone(timezone.utc)
    return None


def beijing_observation_date(
    ts: str | datetime | None,
    *,
    now: datetime | None = None,
) -> str:
    """Format an observation timestamp as a Beijing (UTC+8) calendar date `YYYY-MM-DD`."""
    if isinstance(ts, str):
        cleaned = ts.strip()
        if _DATE_ONLY_RE.fullmatch(cleaned):
            try:
                return date.fromisoformat(cleaned).isoformat()
            except ValueError:
                pass
    aware = parse_aware_utc(ts)
    if aware is not None:
        return aware.astimezone(BEIJING_TZ).date().isoformat()
    fallback = parse_aware_utc(now) if now is not None else None
    if fallback is None:
        fallback = datetime.now(timezone.utc)
    return fallback.astimezone(BEIJING_TZ).date().isoformat()


@dataclass(frozen=True, slots=True)
class TemporalVerdict:
    """Conservative validity verdict for candidate vs existing memory timestamps."""

    action: Literal["newer", "older", "preserve"]
    reason: str


def compare_validity(
    candidate_time: str | datetime | None,
    existing_time: str | datetime | None,
    *,
    now: datetime | None = None,
) -> TemporalVerdict:
    """Prevent older evidence from overwriting a newer existing memory.

    - Returns `older` only when both timestamps are timezone-aware, <= now, and
      `candidate_time < existing_time`.
    - Returns `newer` when both are valid, <= now, and `candidate_time > existing_time`.
    - Returns `preserve` for missing, naive, equal, or future timestamps.
    """
    ref_now = parse_aware_utc(now) if now is not None else datetime.now(timezone.utc)
    if ref_now is None:
        ref_now = datetime.now(timezone.utc)

    c_time = parse_aware_utc(candidate_time)
    e_time = parse_aware_utc(existing_time)
    if c_time is None or e_time is None:
        return TemporalVerdict("preserve", "unknown_time")
    if c_time > ref_now or e_time > ref_now:
        return TemporalVerdict("preserve", "future_time")
    if c_time == e_time:
        return TemporalVerdict("preserve", "equal_time")
    if c_time < e_time:
        return TemporalVerdict("older", "older_statement")
    return TemporalVerdict("newer", "newer_statement")


def fence_role_content(content: str, role: str = "user") -> str:
    """Wrap untrusted source text in a `<message_content>` fence and escape closing tags."""
    safe_body = _CLOSING_CONTENT_TAG_RE.sub(r"<\/message_content", content)
    clean_role = role.strip() if isinstance(role, str) else ""
    if clean_role and _SAFE_ROLE_RE.fullmatch(clean_role):
        return f"[ROLE: {clean_role}]\n<message_content>\n{safe_body}\n</message_content>"
    return f"<message_content>\n{safe_body}\n</message_content>"


def is_third_party_habit(content: str) -> bool:
    """Return True if a candidate memory states a third party's own personal habit/preference.

    Deliberately preserves user-subject relationship styles (e.g. "我希望和对方沟通时先冷静")
    and user emotional triggers (e.g. "对方语气重时我会感到委屈").
    """
    if not isinstance(content, str):
        return False
    cleaned = content.strip()
    if not cleaned:
        return False
    if _FIRST_OR_SECOND_SELF_PREFIX_RE.match(cleaned):
        return False
    if _USER_EXPERIENCER_RE.search(cleaned):
        return False
    return _THIRD_PARTY_HABIT_RE.match(cleaned) is not None
