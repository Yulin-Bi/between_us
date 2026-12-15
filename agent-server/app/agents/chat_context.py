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
_SIGNAL = re.compile(r"改成|更正|不再|取消|决定|记住|约好|别忘|计划|希望|担心|instead|correction|decided", re.I)
_HEADER = "【早期对话摘录，按时间排序，可能有省略，仅供参考】"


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


def _excerpts(older: list[tuple[str, str]], query: str) -> tuple[str, int, int]:
    if not older:
        return "", 0, 0
    terms = _terms(query)

    def score(part: str) -> int:
        return min(8, len(terms & _terms(part))) * 2 + 5 * bool(_SIGNAL.search(part))

    ranked = []
    for i, (role, text) in enumerate(older):
        # Prefer the user's corrections and details shared with the question.
        # Keep the opening even if it has no words in common with the query.
        sections = (text[j:j + 240] for j in range(0, len(text), 220))
        relevance, part = max(((score(s), s) for s in sections), key=lambda item: item[0])
        priority = relevance + 3 * (role == "user") + 30 * (i == 0)
        ranked.append((priority, i, role, part))

    selected = []
    seen = set()
    remaining = EXCERPT_TOKENS - estimate(_HEADER) - 8
    for _, i, role, part in sorted(ranked, reverse=True):
        if (role, part) in seen:
            continue
        line = "\n" + json.dumps([role, part], ensure_ascii=False)
        cost = estimate(line) + 1
        if cost <= remaining:
            selected.append((i, line))
            seen.add((role, part))
            remaining -= cost
        if remaining < 12:
            break
    text = _HEADER + "".join(line for _, line in sorted(selected))
    return text, EXCERPT_TOKENS - remaining, len(selected)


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
    excerpt, tokens, count = _excerpts(pairs[:start], query)
    messages = pairs[start:]
    if excerpt:
        messages.insert(0, ("user", excerpt))
    return ChatWindow(messages, used, tokens, count)


@dataclass
class ToolBudget:
    """Shared by all reads in one turn. Keep complete rows in relevance order."""

    used: int = 0

    def take(self, key: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        kept = []
        for row in rows:
            cost = estimate(json.dumps(row, ensure_ascii=False, default=str)) + 2
            if self.used + cost > TOOL_TOKENS:
                return {key: kept, "truncated": True}
            self.used += cost
            kept.append(row)
        return {key: kept}
