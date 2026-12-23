"""Build a per-request context exclusively from the current authorized snapshot."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import tiktoken


RECENT_TOKENS = 32_768
REVIEW_TOKENS = 106_496
EXCERPT_TOKENS = 4_096
TOOL_TOKENS = 8_192
PAGED_TOOL_TOKENS = 12_288
_PAGE_RESERVE = 2_048
_CORRECTION = re.compile(r"更正|改成|改为|取消|作废|不再|最终|instead|correction|cancelled", re.I)
_SIGNAL = re.compile(r"改成|更正|不再|取消|决定|记住|约好|别忘|计划|希望|担心|instead|correction|decided", re.I)
_HEADER = "【早期对话摘录，按时间排序，可能有省略，仅供参考】"
_SUPPLEMENT = "【早期补充引文，早于近期对话，按编号与摘录合读，仅供参考】"


@lru_cache(maxsize=1)
def history_encoder() -> tiktoken.Encoding:
    # Same estimate as the SDK. Never cache text or user-specific tokens.
    return tiktoken.get_encoding("cl100k_base")


def estimate(text: str) -> int:
    # Bound work even for long, unbroken runs of a single character.
    enc = history_encoder()
    return sum(len(enc.encode_ordinary(text[i:i + 1024])) for i in range(0, len(text), 1024))


@dataclass
class ChatWindow:
    messages: list[tuple[str, str]]
    recent_tokens: int
    excerpt_tokens: int
    excerpt_count: int


def _terms(text: str) -> set[str]:
    # Overlap CJK pairs, but avoid generating every suffix of long URLs.
    return set(re.findall(r"(?=([\u3400-\u9fff]{2}))", text)) | set(re.findall(r"[a-z0-9]{3,}", text.lower()))


_COMMON_PAIRS = frozenset(
    "我的 我们 我想 自己 这个 那个 今天 明天 之前 最近 时候 以前 以后 一下 "
    "平时 一直 现在 还是 记得 记住 习惯 喜欢 什么 怎么 帮我 能不 不能 说过".split()
)


def chat_topic_terms(message: str, excerpts: list[str]) -> tuple[str, ...]:
    """A non-content cue, never authority to read, disclose or edit a row."""
    terms = _terms(message[:600]) - _COMMON_PAIRS
    if not terms:
        return ()
    matches: set[str] = set()
    for text in excerpts:
        matches.update(word for word in terms & _terms(text[:300]) if len(word) <= 24 and not word.isdigit())
    # Only literal text from this turn, no fragments unique to an old conversation.
    lowered = message[:600].lower()
    return tuple(sorted(matches, key=lambda word: (-len(word), lowered.find(word)))[:4])


def _last_edit(text: str) -> int:
    last = -1
    for match in _CORRECTION.finditer(text):
        last = match.start()
    return last


def _snippet(text: str, width: int, keyword: str | tuple[str, ...]) -> str:
    """Keep the literal match and a later correction or ending as separate quotes."""
    if len(text) <= width:
        return text
    if isinstance(keyword, tuple):
        # Each related record can use a different name. A linked neighbor
        # need not contain any query term; retain the normal excerpt then.
        lower = text.lower()
        keyword = max((term for term in keyword if term in lower), key=len, default="")
    at = text.lower().find(keyword.lower()) if keyword else -1
    match_len = len(keyword) if at >= 0 else 0
    at = max(0, at)
    first = max(match_len + 4, width // 2)
    rest = width - first
    if rest >= 8:
        # A correction may be followed by unrelated text. Include context
        # before its final verb, not just the new value after it.
        edit = _last_edit(text)
        start = max(0, at - (first - match_len) // 2)
        end = len(text)
        if edit >= at:
            end = min(end, max(start + width, edit + rest - min(12, rest // 3)))
        if start + width <= end:
            gap = "…" if start + width < end else ""
            return (("…" if start else "") + text[start:start + first] + gap + text[end - rest:end]
                    + ("…" if end < len(text) else ""))
    start = min(len(text) - width, max(0, at - max(0, width - match_len) // 2))
    return ("…" if start else "") + text[start:start + width] + ("…" if start + width < len(text) else "")


def _excerpts(older: list[tuple[str, str]], query: str) -> tuple[str, str, int, int]:
    if not older:
        return "", "", 0, 0
    terms = _terms(query)

    def score(part: str) -> int:
        return min(8, len(terms & _terms(part))) * 2 + 5 * bool(_SIGNAL.search(part))

    ranked = []
    baseline = []
    for i, (role, text) in enumerate(older):
        # Prefer the user's corrections and details shared with the question.
        # Keep the opening even if it has no words in common with the query.
        sections = ((j, text[j:j + 240]) for j in range(0, len(text), 220))
        relevance, offset, part = max(((score(s), j, s) for j, s in sections), key=lambda item: item[0])
        # A salient plan can outrank its own correction. Keep both in the
        # same numbered quote, charged to the existing excerpt budget.
        stop = offset + len(part)
        if stop < len(text):
            edit = _last_edit(text)
            if edit >= stop - 40:
                start = max(stop, edit - 24)
                part += ("…" if start > stop else "") + text[start:start + 96]
        bonus = 3 * (role == "user") + 30 * (i == 0)
        ranked.append((relevance + bonus, i, role, part))
        # The same ordering without query overlap identifies which rows
        # would normally be in the prefix. Never add a row on that basis.
        baseline.append((5 * bool(_SIGNAL.search(text)) + bonus, i))

    selected = []
    seen = set()
    prefix_cost = estimate(_HEADER) + 8
    supplement_cost = estimate(_SUPPLEMENT) + 8
    remaining = EXCERPT_TOKENS - prefix_cost - supplement_cost
    for _, i, role, part in sorted(ranked, reverse=True):
        if (role, part) in seen:
            continue
        line = "\n" + json.dumps([i + 1, role, part], ensure_ascii=False, separators=(",", ":"))
        cost = estimate(line) + 1
        if cost <= remaining:
            selected.append((i, line))
            seen.add((role, part))
            remaining -= cost
        if remaining < 12:
            break
    # A query can promote an older row or select a different
    # passage. Place those quotes next to the question, outside the reusable
    # prefix. Both groups stay at user level and share one chronological index.
    common = {i for _, i in sorted(baseline, reverse=True)[:len(selected)]}
    fixed, extra = [], []
    for i, line in sorted(selected):
        bucket = fixed if i in common and len(older[i][1]) <= 240 else extra
        bucket.append(line)
    if not extra:
        remaining += supplement_cost
    if not fixed:
        remaining += prefix_cost
    prefix = _HEADER + "".join(fixed) if fixed else ""
    tail = _SUPPLEMENT + "".join(extra) if extra else ""
    return prefix, tail, EXCERPT_TOKENS - remaining, len(selected)


def build_window(history: list[dict[str, Any]], query: str, expanded: bool = False) -> ChatWindow:
    rows = [(m["role"], m["content"].strip(), m.get("earlier", False)) for m in history
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
            and m["content"].strip()]
    limit = REVIEW_TOKENS if expanded else RECENT_TOKENS
    start = len(rows)
    used = 0
    while start:
        role, text, earlier = rows[start - 1]
        if earlier:
            break
        cost = estimate(text) + 6
        if used + cost > limit:
            break
        used += cost
        start -= 1
    # Avoid presenting an orphan answer as the opening of a truncated turn.
    if 0 < start < len(rows) - 1 and rows[start][0] == "assistant":
        used -= estimate(rows[start][1]) + 6
        start += 1
    pairs = [(role, text) for role, text, _ in rows]
    excerpt, supplement, tokens, count = _excerpts(pairs[:start], query)
    messages = pairs[start:]
    if excerpt:
        messages.insert(0, ("user", excerpt))
    if supplement:
        messages.append(("user", supplement))
    return ChatWindow(messages, used, tokens, count)


def has_correction(evidence: list[dict[str, str]]) -> bool:
    return any(_CORRECTION.search(row["content"]) for row in evidence[1:])


def recent_user_evidence(window: ChatWindow, message: str) -> list[dict[str, str]]:
    """Resurface a small, role-preserving part of the already authorized window.

    Never relabel a summary, a model reply, or a quoted earlier turn as a
    user assertion. Keep the later user turns too, in case of corrections.
    """
    terms = _terms(message[:600]) - _COMMON_PAIRS
    if not terms:
        return []
    recent = []
    first_match = 0
    anchor: set[str] = set()
    remaining = 360
    for role, text in reversed(window.messages[-10:]):
        if role != "user" or text.startswith((_HEADER, _SUPPLEMENT)):
            continue
        if len(text) > remaining:
            break
        remaining -= len(text)
        recent.append({"role": "user", "content": text})
        words = _terms(text)
        if not first_match and terms & words:
            first_match = len(recent)
            # The latest mention often gives just one changed condition.
            # Follow at most one link to that utterance, never a rolling union.
            anchor = (terms | words) - _COMMON_PAIRS
        elif first_match and anchor & words:
            first_match = len(recent)
        if len(recent) == 3:
            break
    return list(reversed(recent[:first_match]))


@dataclass
class ToolBudget:
    """Share a turn budget across ranked memories and ordered record pages."""

    used: int = 0
    limit: int = TOOL_TOKENS

    def take(self, key: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        kept = []
        ceiling = min(self.limit, self.used + TOOL_TOKENS)
        for row in rows:
            cost = estimate(json.dumps(row, ensure_ascii=False, default=str)) + 2
            if self.used + cost > ceiling:
                return {key: kept, "truncated": True}
            self.used += cost
            kept.append(row)
        return {key: kept}

    def page(
        self, key: str, rows: list[dict[str, Any]], meta: dict[str, Any],
        *, keyword: str | tuple[str, ...] = "", pending: int = 1, pages_left: int = 0,
    ) -> dict[str, Any]:
        """Preserve positions and dates. Reserve space only if follow-up pages are possible."""
        def cost(value: Any) -> int:
            return estimate(json.dumps(value, ensure_ascii=False, default=str)) + 2

        response = {key: rows, **meta}
        available = self.limit - self.used
        share = min(TOOL_TOKENS, available // max(1, pending))
        if pages_left > 0:
            share = min(share, max(available // (pages_left + 1), available - pages_left * _PAGE_RESERVE))
        size = cost(response)
        if size > share and rows:
            # Leave the non-text fields intact so page/row counts and dates
            # stay correct. Never present the next page as a missing suffix.
            field = "title" if key == "agreements" else "content"
            compact = [{**row, field: ""} for row in rows]
            response = {key: compact, **meta, "truncated": True}
            overhead = cost(response)
            width = max(16, (share - overhead) // len(rows))
            while True:
                for row, short in zip(rows, compact):
                    text = str(row.get(field) or "")
                    short[field] = _snippet(text, width, keyword)
                size = cost(response)
                if size <= share or width <= 16:
                    break
                width = max(16, width * (share - overhead) * 9 // (max(1, size - overhead) * 10))
        if size > min(available, TOOL_TOKENS):
            return {"error": "本轮资料较多，暂时无法展示此页，请减少每页条数或缩小范围。"}
        self.used += size
        return response
