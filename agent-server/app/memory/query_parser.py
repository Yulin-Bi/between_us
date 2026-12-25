"""Query sanitization, attribute-query gating, and Beijing-timezone Chinese time parsing.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/retrieval/query_parser_impl/sanitize.py
- jiuwen_memory/retrieval/query_parser_impl/time_parse.py
- jiuwen_memory/common/time_utils.py
- jiuwen_memory/schema_temporal/time_extractor.py

知间 Phase 1 constraints:
- All calendar day/week/month/year boundaries are strictly anchored to Beijing time (UTC+8).
- Before Phase 3 introduces an explicit `event_at` column, `TimeWindow` is NEVER pushed down
  as a hard SQL filter on `updated_at`; it is used ONLY to strip redundant framing words from
  the semantic embedding query, provide a gentle soft boost when memory content dates match,
  and assist relative-date resolution in `chat_search.py`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from app.memory.ranking import tokenize_zh_search

BEIJING_TZ = timezone(timedelta(hours=8))

# Zero-width, BOM, directional marks, and ASCII control characters (keeping \t/\n/\r for whitespace collapse).
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Copied chat metadata / timestamp headers (preserves genuine inline dates like "2026-06-08 去哪了").
_BRACKET_UTC_RE = re.compile(r"\[[^\[\]]*UTC\]\s*")
_BRACKET_TS_RE = re.compile(
    r"\[\s*(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+)?\d{1,2}:\d{2}(?::\d{2})?\s*\]\s*"
)
_SENDER_META_RE = re.compile(
    r"(?im)^[^\S\r\n]*Sender[^\S\r\n]*\(untrusted metadata\)[^\S\r\n]*:[^\r\n]*(?:\r?\n|$)"
)
# Copied WeChat/QQ multi-line header: "张三 2026-06-08 14:30:05\n正文" or "2026-06-08 14:30 张三: 正文"
_COPIED_HEADER_LINE_RE = re.compile(
    r"(?m)^[^\S\r\n]*\S{1,20}\s+\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?[^\S\r\n]*\r?\n"
)
_TS_SPEAKER_PREFIX_RE = re.compile(
    r"(?m)^[^\S\r\n]*\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?\s+\S{1,20}\s*[:：]\s*"
)
_SPEAKER_LABEL_PREFIX_RE = re.compile(
    r"(?im)^[^\S\r\n]*(?:user|assistant|system|mango)\s*[:：]\s*"
)
_WHITESPACE_RE = re.compile(r"\s+")

# Attribute-query gate: suppresses time window so "我今年爱好/生日是什么" is not treated as an event window.
_STRONG_ATTRIBUTE_QUERY_RE = re.compile(
    r"多大|几岁|多少岁|多大了|爱好|是谁|叫什么|名字|住址|住哪|住在哪|地址|"
    r"生日|年龄|岁数|偏好|习惯|忌口|过敏|雷区|纪念日|性格|怕什么"
)
_SOFT_LIKE_ATTRIBUTE_RE = re.compile(r"喜欢")
_PAST_EVENT_CUE_RE = re.compile(
    r"去过|住过|吃过|玩过|看过|买过|待过|遇到过|聊过|发生|旅行|出差|那次|当时"
)
_EXPLICIT_PAST_TIME_RE = re.compile(
    r"去年\s*(?:\d{1,2}|十[一二]?|[一二三四五六七八九])\s*月|"
    r"\d{4}\s*年\s*\d{1,2}\s*月|上个月|上月|上周|上星期|昨天|昨日|前天"
)

YEAR_MONTH_SEPARATORS = "的，,：:（(【[「『"
_YEAR_MONTH_RANGE_RE = re.compile(
    r"(?P<sy>\d{4})\s*年(?:\s*(?P<sm>\d{1,2})\s*月)?"
    r"\s*(?:至|到|—|-|~|～)\s*"
    r"(?P<ey>\d{4})\s*年(?:\s*(?P<em>\d{1,2})\s*月)?"
)
_DATE_SEPARATOR = r"[的，,\s]*"
_ABSOLUTE_DATE_PATTERNS = (
    re.compile(
        rf"(?<!\d)(\d{{4}})[-/年]{_DATE_SEPARATOR}(\d{{1,2}})[-/月]"
        rf"{_DATE_SEPARATOR}(\d{{1,2}})(?:[日号])?(?!\d)"
    ),
    re.compile(r"(?<![\d年])(\d{1,2})月(\d{1,2})[日号]"),
)
_ABSOLUTE_MONTH_PATTERN = re.compile(
    rf"(?<![\d年])(?:(\d{{4}})年{_DATE_SEPARATOR})?(\d{{1,2}})月"
    rf"(?!龄|\d|{_DATE_SEPARATOR}\d+\s*[日号])"
)

_REL_YEAR_MONTH_RE = re.compile(
    rf"(?P<year>去年|今年|明年)[{re.escape(YEAR_MONTH_SEPARATORS)}\s]*"
    r"(?P<month>\d{1,2}|十[一二]?|[一二三四五六七八九])\s*月"
)
_ROLLING_HALF_MONTH_RE = re.compile(r"(?:(?:最近|过去|近)\s*)?半个月")
_ROLLING_WINDOW_RE = re.compile(
    r"(?P<prefix>最近|过去|近)\s*(?P<num>\d+|[一二两三四五六七八九十]{1,3})\s*(?P<unit>天|日|周|星期|个月)"
)
_PRE_TWO_DAYS_RE = re.compile(r"前两天")
_THIS_TWO_DAYS_RE = re.compile(r"这两天")

_ZH_DIGITS: dict[str, int] = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_STRIP_GLUE_TRIM = " \t\r\n，,。！？!?；;：:的里内左右前后"
_SUBSTANTIVE_CHAR_RE = re.compile(r"[\u3400-\u9fffA-Za-z0-9]")


@dataclass(frozen=True, slots=True)
class TimeWindow:
    """Half-open Beijing-time (UTC+8) interval `[start, end)`."""

    start: datetime
    end: datetime
    matched_text: str = ""
    granularity: str = "day"  # "day" | "week" | "weekend" | "month" | "year" | "rolling"

    def date_range(self) -> tuple[date, date]:
        """Inclusive `(start_date, end_date)` in Beijing calendar dates."""
        start_bj = self.start.astimezone(BEIJING_TZ)
        end_bj = self.end.astimezone(BEIJING_TZ)
        start_d = start_bj.date()
        if end_bj.time() == time(0, 0) and end_bj > start_bj:
            end_d = (end_bj - timedelta(microseconds=1)).date()
        else:
            end_d = end_bj.date()
        if end_d < start_d:
            end_d = start_d
        return start_d, end_d

    def overlaps(self, other: TimeWindow) -> bool:
        return self.start < other.end and other.start < self.end

    def contains(self, value: datetime | date) -> bool:
        if isinstance(value, datetime):
            dt = value.replace(tzinfo=BEIJING_TZ) if value.tzinfo is None else value.astimezone(BEIJING_TZ)
            return self.start <= dt < self.end
        day_start = datetime(value.year, value.month, value.day, tzinfo=BEIJING_TZ)
        day_end = day_start + timedelta(days=1)
        return self.start < day_end and day_start < self.end


@dataclass(frozen=True, slots=True)
class ParsedMemoryQuery:
    """Structured query representation for Phase 1 memory recall."""

    raw: str
    sanitized: str
    semantic_text: str
    time_window: TimeWindow | None
    is_attribute_query: bool
    tokens: tuple[str, ...]
    time_stripped: bool = False


def _to_beijing(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(BEIJING_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=BEIJING_TZ)
    return now.astimezone(BEIJING_TZ)


def _day_bounds(dt: datetime) -> tuple[datetime, datetime]:
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _month_start(dt: datetime) -> datetime:
    return dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _month_bounds(start: datetime) -> tuple[datetime, datetime]:
    if start.month == 12:
        return start, start.replace(year=start.year + 1, month=1)
    return start, start.replace(month=start.month + 1)


def _parse_small_zh_int(raw: str) -> int | None:
    """Parse small Arabic or Chinese integers in [1, 3650] safely (guards >4300-digit DoS)."""
    s = raw.strip()
    if not s:
        return None
    if s.isdigit():
        if len(s) > 6:
            return None
        val = int(s)
        return val if 1 <= val <= 3650 else None
    if s in _ZH_DIGITS:
        return _ZH_DIGITS[s]
    if s == "十":
        return 10
    if s.startswith("十") and len(s) == 2 and s[1] in _ZH_DIGITS:
        return 10 + _ZH_DIGITS[s[1]]
    if s.endswith("十") and len(s) == 2 and s[0] in _ZH_DIGITS:
        return _ZH_DIGITS[s[0]] * 10
    if len(s) == 3 and s[1] == "十" and s[0] in _ZH_DIGITS and s[2] in _ZH_DIGITS:
        return _ZH_DIGITS[s[0]] * 10 + _ZH_DIGITS[s[2]]
    return None


def _has_year_prefix(text: str, position: int) -> bool:
    while position:
        char = text[position - 1]
        if char not in YEAR_MONTH_SEPARATORS and not char.isspace():
            return char == "年"
        position -= 1
    return False


def sanitize_query(raw: str | None) -> str:
    """Normalize query text: NFKC, strip control/zero-width chars and copied chat headers.

    Preserves normal quotes and main query content; never raises on malformed inputs.
    """
    if not raw:
        return ""
    text = unicodedata.normalize("NFKC", str(raw))
    text = _ZERO_WIDTH_RE.sub("", text)
    text = _CONTROL_RE.sub("", text)
    text = _SENDER_META_RE.sub("", text)
    text = _COPIED_HEADER_LINE_RE.sub("", text)
    text = _TS_SPEAKER_PREFIX_RE.sub("", text)
    text = _BRACKET_UTC_RE.sub("", text)
    text = _BRACKET_TS_RE.sub("", text)
    text = _SPEAKER_LABEL_PREFIX_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def is_attribute_query(text: str) -> bool:
    """Return True when the query asks for a durable personal attribute rather than an event time.

    Allows explicit past-event queries that happen to contain "喜欢" as a modifier
    (e.g. "去年12月旅行住过什么喜欢的酒店？") to keep their event time window.
    """
    if not text:
        return False
    if _STRONG_ATTRIBUTE_QUERY_RE.search(text):
        return True
    if _SOFT_LIKE_ATTRIBUTE_RE.search(text):
        if _PAST_EVENT_CUE_RE.search(text) and _EXPLICIT_PAST_TIME_RE.search(text):
            return False
        return True
    return False


def _first_absolute_window(text: str, bj_now: datetime) -> TimeWindow | None:
    if _YEAR_MONTH_RANGE_RE.search(text):
        # Preserve multi-year/month ranges rather than truncating to just the start month.
        pass
    matches: list[tuple[int, re.Match[str]]] = []
    for pat in _ABSOLUTE_DATE_PATTERNS:
        matches.extend((m.start(), m) for m in pat.finditer(text))
    matches.extend((m.start(), m) for m in _ABSOLUTE_MONTH_PATTERN.finditer(text))
    matches.sort(key=lambda pair: pair[0])

    full_date_end = 0
    for pos, m in matches:
        month_only = m.re is _ABSOLUTE_MONTH_PATTERN
        if month_only:
            if m.end() <= full_date_end:
                continue
            if _YEAR_MONTH_RANGE_RE.search(text):
                return None
            year_s, month_s = m.groups()
            if year_s is None and _has_year_prefix(text, pos):
                continue
            day_s = "1"
        else:
            # Record full span even when invalid (e.g. "6月32日") so bare month does not reinterpret it.
            full_date_end = max(full_date_end, m.end())
            *years, month_s, day_s = m.groups()
            year_s = years[0] if years else None
        try:
            year = int(year_s) if year_s else bj_now.year
            month = int(month_s)
            day = int(day_s)
            if not (1900 <= year <= 2200):
                continue
            start = datetime(year, month, day, tzinfo=BEIJING_TZ)
            w_start, w_end = _month_bounds(start) if month_only else _day_bounds(start)
            return TimeWindow(
                start=w_start,
                end=w_end,
                matched_text=m.group(0),
                granularity="month" if month_only else "day",
            )
        except (ValueError, OverflowError):
            continue
    return None


def parse_chinese_time_window(
    text: str,
    now: datetime | None = None,
    *,
    respect_attribute_gate: bool = True,
) -> TimeWindow | None:
    """Parse Chinese relative/absolute time expressions strictly in Beijing time (UTC+8).

    Returns a half-open `TimeWindow(start, end, matched_text, granularity)` or `None`.
    """
    if not text or not text.strip():
        return None
    cleaned = sanitize_query(text)
    if not cleaned:
        return None
    if respect_attribute_gate and is_attribute_query(cleaned):
        return None

    bj_now = _to_beijing(now)
    today_start, _ = _day_bounds(bj_now)

    # 1. Rolling windows: 半个月 / 最近|过去|近 N 天|周|个月 (supports Arabic & Chinese numerals).
    m_half = _ROLLING_HALF_MONTH_RE.search(cleaned)
    if m_half:
        return TimeWindow(
            start=bj_now - timedelta(days=15),
            end=bj_now,
            matched_text=m_half.group(0),
            granularity="rolling",
        )

    m_roll = _ROLLING_WINDOW_RE.search(cleaned)
    if m_roll:
        n = _parse_small_zh_int(m_roll.group("num"))
        if n is not None:
            unit = m_roll.group("unit")
            try:
                if unit in ("周", "星期"):
                    delta = timedelta(weeks=n)
                elif unit == "个月":
                    delta = timedelta(days=30 * n)
                else:
                    delta = timedelta(days=n)
                start = bj_now - delta
                return TimeWindow(
                    start=start,
                    end=bj_now,
                    matched_text=m_roll.group(0),
                    granularity="rolling",
                )
            except (OverflowError, ValueError):
                pass

    m_pre2 = _PRE_TWO_DAYS_RE.search(cleaned)
    if m_pre2:
        return TimeWindow(
            start=today_start - timedelta(days=2),
            end=today_start,
            matched_text=m_pre2.group(0),
            granularity="rolling",
        )

    m_this2 = _THIS_TWO_DAYS_RE.search(cleaned)
    if m_this2:
        return TimeWindow(
            start=today_start - timedelta(days=1),
            end=today_start + timedelta(days=1),
            matched_text=m_this2.group(0),
            granularity="rolling",
        )

    # 2. Specific relative year + month (e.g. "去年12月", "今年3月", "明年1月") before bare year words.
    m_ym = _REL_YEAR_MONTH_RE.search(cleaned)
    if m_ym:
        month = _parse_small_zh_int(m_ym.group("month"))
        if month is not None and 1 <= month <= 12:
            offset = {"去年": -1, "今年": 0, "明年": 1}[m_ym.group("year")]
            try:
                start = datetime(bj_now.year + offset, month, 1, tzinfo=BEIJING_TZ)
                w_start, w_end = _month_bounds(start)
                return TimeWindow(
                    start=w_start,
                    end=w_end,
                    matched_text=m_ym.group(0),
                    granularity="month",
                )
            except (ValueError, OverflowError):
                pass

    # 3. Relative days (past & future).
    for token, day_offset in (
        ("前天", -2),
        ("昨天", -1),
        ("昨日", -1),
        ("今天", 0),
        ("今日", 0),
        ("明天", 1),
        ("明日", 1),
        ("后天", 2),
    ):
        if token in cleaned:
            w_start, w_end = _day_bounds(today_start + timedelta(days=day_offset))
            return TimeWindow(start=w_start, end=w_end, matched_text=token, granularity="day")

    # 4. Relative weekends (checked BEFORE bare week words so "这周末" isn't eaten by "这周").
    week_start = today_start - timedelta(days=bj_now.weekday())
    for token, offset_days in (
        ("上周末", -2),
        ("这周末", 5),
        ("本周末", 5),
        ("下周末", 12),
    ):
        if token in cleaned:
            w_start = week_start + timedelta(days=offset_days)
            return TimeWindow(
                start=w_start,
                end=w_start + timedelta(days=2),
                matched_text=token,
                granularity="weekend",
            )

    # 5. Relative weeks (past, current, future — Beijing Monday..Sunday).
    for token, week_offset in (
        ("上周", -1),
        ("上星期", -1),
        ("本周", 0),
        ("这周", 0),
        ("这星期", 0),
        ("下周", 1),
        ("下星期", 1),
    ):
        if token in cleaned:
            w_start = week_start + timedelta(days=7 * week_offset)
            return TimeWindow(
                start=w_start,
                end=w_start + timedelta(days=7),
                matched_text=token,
                granularity="week",
            )

    # 6. Relative months (past, current, future).
    month_start = _month_start(bj_now)
    for token in ("上个月", "上月"):
        if token in cleaned:
            prev_start = _month_start(month_start - timedelta(days=1))
            return TimeWindow(start=prev_start, end=month_start, matched_text=token, granularity="month")
    for token in ("本月", "这个月"):
        if token in cleaned:
            w_start, w_end = _month_bounds(month_start)
            return TimeWindow(start=w_start, end=w_end, matched_text=token, granularity="month")
    for token in ("下个月", "下月"):
        if token in cleaned:
            _, next_start = _month_bounds(month_start)
            w_start, w_end = _month_bounds(next_start)
            return TimeWindow(start=w_start, end=w_end, matched_text=token, granularity="month")

    # 7. Relative years (past, current, future).
    year_start = datetime(bj_now.year, 1, 1, tzinfo=BEIJING_TZ)
    for token, yr_offset in (("去年", -1), ("今年", 0), ("明年", 1)):
        if token in cleaned:
            try:
                y0 = year_start.replace(year=bj_now.year + yr_offset)
                y1 = year_start.replace(year=bj_now.year + yr_offset + 1)
                return TimeWindow(start=y0, end=y1, matched_text=token, granularity="year")
            except (ValueError, OverflowError):
                pass

    # 8. Absolute dates (YYYY年M月D日 / YYYY-MM-DD / M月D号 / YYYY年M月 / M月).
    return _first_absolute_window(cleaned, bj_now)


def extract_content_time_windows(content: str, now: datetime | None = None) -> list[TimeWindow]:
    """Extract explicit absolute/year-month date windows mentioned inside a memory text."""
    if not content:
        return []
    bj_now = _to_beijing(now)
    windows: list[TimeWindow] = []

    m_ym = _REL_YEAR_MONTH_RE.search(content)
    if m_ym:
        month = _parse_small_zh_int(m_ym.group("month"))
        if month is not None and 1 <= month <= 12:
            offset = {"去年": -1, "今年": 0, "明年": 1}[m_ym.group("year")]
            try:
                start = datetime(bj_now.year + offset, month, 1, tzinfo=BEIJING_TZ)
                w_start, w_end = _month_bounds(start)
                windows.append(TimeWindow(w_start, w_end, m_ym.group(0), "month"))
            except (ValueError, OverflowError):
                pass

    matches: list[tuple[int, re.Match[str]]] = []
    for pat in _ABSOLUTE_DATE_PATTERNS:
        matches.extend((m.start(), m) for m in pat.finditer(content))
    matches.extend((m.start(), m) for m in _ABSOLUTE_MONTH_PATTERN.finditer(content))
    matches.sort(key=lambda pair: pair[0])

    full_date_end = 0
    for pos, m in matches:
        month_only = m.re is _ABSOLUTE_MONTH_PATTERN
        if month_only:
            if m.end() <= full_date_end:
                continue
            year_s, month_s = m.groups()
            if year_s is None and _has_year_prefix(content, pos):
                continue
            day_s = "1"
        else:
            full_date_end = max(full_date_end, m.end())
            *years, month_s, day_s = m.groups()
            year_s = years[0] if years else None
        try:
            year = int(year_s) if year_s else bj_now.year
            month = int(month_s)
            day = int(day_s)
            if not (1900 <= year <= 2200):
                continue
            start = datetime(year, month, day, tzinfo=BEIJING_TZ)
            w_start, w_end = _month_bounds(start) if month_only else _day_bounds(start)
            windows.append(TimeWindow(w_start, w_end, m.group(0), "month" if month_only else "day"))
        except (ValueError, OverflowError):
            continue
    return windows


def content_matches_time_window(
    content: str,
    window: TimeWindow | None,
    now: datetime | None = None,
) -> bool:
    """Return True when explicit dates in `content` overlap `window` (for soft boost only)."""
    if window is None or not content:
        return False
    return any(window.overlaps(cw) for cw in extract_content_time_windows(content, now=now))


def _strip_time_phrase(sanitized: str, matched_text: str) -> tuple[str, bool]:
    """Remove redundant pure time-framing phrase from query; fallback if result is too short."""
    if not matched_text or matched_text not in sanitized:
        return sanitized, False
    idx = sanitized.find(matched_text)
    left = sanitized[:idx].rstrip(_STRIP_GLUE_TRIM)
    right = sanitized[idx + len(matched_text):].lstrip(_STRIP_GLUE_TRIM)
    candidate = _WHITESPACE_RE.sub(" ", f"{left} {right}").strip(" \t\r\n，,。！？!?；;：:")
    substantive_chars = _SUBSTANTIVE_CHAR_RE.findall(candidate)
    if len(substantive_chars) < 2:
        return sanitized, False
    # Also ensure stripping leaves at least one non-stopword search token.
    if not tokenize_zh_search(candidate):
        return sanitized, False
    return candidate, True


def parse_memory_query(
    raw: str,
    now: datetime | None = None,
    *,
    time_filter_enabled: bool = True,
) -> ParsedMemoryQuery:
    """Parse raw user query into sanitized text, semantic query, Beijing time window, and tokens."""
    sanitized = sanitize_query(raw)
    attr_query = is_attribute_query(sanitized)
    window: TimeWindow | None = None
    if time_filter_enabled and sanitized and not attr_query:
        window = parse_chinese_time_window(sanitized, now=now, respect_attribute_gate=False)

    semantic_text = sanitized
    time_stripped = False
    if window is not None and window.matched_text:
        semantic_text, time_stripped = _strip_time_phrase(sanitized, window.matched_text)

    tokens = tuple(tokenize_zh_search(semantic_text))
    return ParsedMemoryQuery(
        raw=raw or "",
        sanitized=sanitized,
        semantic_text=semantic_text,
        time_window=window,
        is_attribute_query=attr_query,
        tokens=tokens,
        time_stripped=time_stripped,
    )
