"""Hybrid lexical/BM25+semantic+alias recall ranker, Chinese time-window parser,
conservative 4-class conflict resolver, and verbatim-evidence memory verifier (v1.2.0).
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import math
import re
from typing import Any, AsyncIterator, Mapping, Sequence
import unicodedata

from openjiuwen.core.foundation.tool import Tool, ToolCard

PLUGIN_VERSION = "1.2.0"
BEIJING_TZ = timezone(timedelta(hours=8))

_QUERY_PUNCTUATION = " \t\r\n，,。！？!?；;"
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_VALID_MEMORY_TYPES = frozenset(
    {"habit_pattern", "preference", "emotional_trigger", "life_goal", "relationship_style"}
)
_VALID_DECISIONS = frozenset({"new", "redundant", "conflicting"})
_VALID_FUSION_MODES = frozenset({"score_max", "weighted_rrf"})

# Query sanitization & Chinese time-window patterns (UTC+8)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BRACKET_TS_RE = re.compile(
    r"\[\s*(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+)?\d{1,2}:\d{2}(?::\d{2})?(?:\s*UTC)?\s*\]\s*",
    re.IGNORECASE,
)
_SPEAKER_PREFIX_RE = re.compile(r"(?im)^[^\S\r\n]*(?:user|assistant|system)\s*[:：]\s*")
_WHITESPACE_RE = re.compile(r"\s+")

_STRONG_ATTRIBUTE_RE = re.compile(
    r"多大|几岁|多少岁|多大了|爱好|是谁|叫什么|名字|住址|住哪|住在哪|地址|"
    r"生日|年龄|岁数|偏好|习惯|忌口|过敏|雷区|纪念日|性格|怕什么"
)
_EXPLICIT_PAST_TIME_RE = re.compile(
    r"去年\s*(?:\d{1,2}|十[一二]?|[一二三四五六七八九])\s*月|"
    r"\d{4}\s*年\s*\d{1,2}\s*月|上个月|上月|上周|上星期|昨天|昨日|前天|最近\s*\d+\s*天"
)
YEAR_MONTH_SEPARATORS = "的，,：:（(【[「『"
_DATE_SEPARATOR = r"[的，,\s]*"
_ABS_DATE_RE = re.compile(
    rf"(?<!\d)(\d{{4}})[-/年]{_DATE_SEPARATOR}(\d{{1,2}})[-/月]{_DATE_SEPARATOR}(\d{{1,2}})(?:[日号])?(?!\d)"
)
_ABSOLUTE_DATE_PATTERNS = (
    _ABS_DATE_RE,
    re.compile(r"(?<![\d年])(\d{1,2})月(\d{1,2})[日号]"),
)
_ABSOLUTE_MONTH_PATTERN = re.compile(
    rf"(?<![\d年])(?:(\d{{4}})年{_DATE_SEPARATOR})?(\d{{1,2}})月"
    rf"(?!龄|\d|{_DATE_SEPARATOR}\d+\s*[日号])"
)
_REL_YEAR_MONTH_DAY_RE = re.compile(
    rf"(?P<year>去年|今年|明年)[{re.escape(YEAR_MONTH_SEPARATORS)}\s]*"
    r"(?P<month>\d{1,2}|十[一二]?|[一二三四五六七八九])\s*月\s*"
    r"(?P<day>\d{1,2})\s*[日号]"
)
_REL_YEAR_MONTH_RE = re.compile(
    rf"(?P<year>去年|今年|明年)[{re.escape(YEAR_MONTH_SEPARATORS)}\s]*"
    r"(?P<month>\d{1,2}|十[一二]?|[一二三四五六七八九])\s*月"
)
_ROLLING_WINDOW_RE = re.compile(
    r"(?P<prefix>最近|过去|近)\s*(?P<num>\d+|[一二两三四五六七八九十]{1,3})\s*(?P<unit>天|日|周|星期|个月)"
)
_ZH_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_STRIP_GLUE_TRIM = " \t\r\n，,。！？!?；;：:的里内左右前后"
_SUBSTANTIVE_CHAR_RE = re.compile(r"[\u3400-\u9fffA-Za-z0-9]")
_GENERIC_RECALL_PHRASE_RE = re.compile(
    r"有没有|是不是|那时候|帮我|帮忙|请问|告诉|知道|记得|回忆|记忆|事情|发生|记录|安排|"
    r"经历|内容|情况|事项|信息|什么|哪些|干嘛|干啥|怎么|怎样|如何|一下|一些|一点|还有|"
    r"关于|相关|有关|全部|所有|我们|自己|这个|那个|这些|那些|之前|以前|当时|时候"
)
_GENERIC_RECALL_CHARS: frozenset[str] = frozenset(
    "我你他她它这那的了吗呢吧啊呀哦哈嘛啦么有在是和与跟及或都也还很太真更最把被给对向从到为得地着过谁哪几事记查问看"
)

# Zero-RAM Chinese/English BM25 tokenizer (preserves negation characters)
_ZH_SPLIT_PARTICLE_RE = re.compile(r"(?:(?<!目)的(?!确)|[了吗呢吧啊呀哦哈嘛啦])")
_SEGMENT_RE = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
_ZH_STOP_CHARS = frozenset(
    "的了吗呢吧啊呀哦哈嘛啦么我你他她它这那是就在有和与跟及或都也还很太真更最挺把被给对向从到为得地着过谁哪几"
)
_ZH_NEGATION_CHARS = frozenset("不没别无非未莫勿")
_ZH_STOP_BIGRAMS = frozenset({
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
_EN_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with",
    "is", "are", "was", "were", "be", "been", "being", "has", "have", "had",
    "do", "does", "did", "it", "its", "this", "that", "my", "your", "what", "when", "where", "how",
})

# Near-duplicate factual contrast guards
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_ASCII_IDENT_RE = re.compile(r"[a-z][a-z0-9_-]*")
_NEGATION_RE = re.compile(
    r"(?:不喜欢|不爱|不想|不吃|不喝|不去|不用|不做|不习惯|不再|再也不|讨厌|厌恶|反感|忌口|过敏|戒掉|从不|几乎不)|"
    r"[不没别无非未莫勿]|(?:^|\b)(?:no|not|never|don't|without)(?:\b|$)",
    re.IGNORECASE,
)

# Third-party habit firewall (preserves user-experiencer statements)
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
_PREDICATE_MODIFIERS = (
    r"(?:平时|通常|一般|每天|天天|每周|每月|周末|早上|上午|中午|下午|晚上|熬夜|总是|经常|一直|常常|"
    r"雷打不动|固定|比较|很|特别|非常|更|最|都|也|不太|从不|不再|已经|目前|最近|现在|还|会|爱|偏|"
    r"对[^\s，,。！？!?]{1,8})*"
)
_ROUTINE_CUE = r"(?:平时|通常|一般|每天|天天|每周|每月|周末|总是|经常|一直|常常|雷打不动|固定|从不|不再|爱)"
_HABIT_PREDICATE = (
    r"(?:喜欢|喜爱|偏爱|偏好|爱好|习惯|倾向于?|热衷于?|讨厌|厌恶|反感"
    r"|不喜欢|不爱|不吃|不喝|忌口|过敏|害怕|擅长|坚持|戒掉|改为|改成)"
)
_ROUTINE_ACTION_PREDICATE = r"(?:喝|吃|抽|跑|睡|打|玩|看|点|买|泡|练)"
_THIRD_PARTY_HABIT_RE = re.compile(
    rf"^\s*{_TIME_OR_MODAL_PREFIX}(?:{_THIRD_PARTY_NOUN}|他|她|TA|ta)(?:们)?\s*"
    rf"(?:{_PREDICATE_MODIFIERS}{_HABIT_PREDICATE}"
    rf"|{_PREDICATE_MODIFIERS}{_ROUTINE_CUE}{_PREDICATE_MODIFIERS}{_ROUTINE_ACTION_PREDICATE})"
)
_USER_EXPERIENCER_RE = re.compile(
    r"(?:让我|使我|令我|叫我|我会|我容易|我感到|我觉得|我希望|我需要|我更想|我想要|我偏好|我喜欢|我习惯"
    r"|对我来说|于我而言|让你|使你|你会|你容易|你感到|你觉得|你希望|你需要|你喜欢|你习惯)"
)

# Clinical/pathological diagnosis single-item pre-filter (does not fail the rest of a batch)
_PATHOLOGICAL_LABEL_RE = re.compile(
    r"(?:"
    r"抑郁症|焦虑症|躁郁症|人格障碍|精神疾病|精神障碍|精神分裂|双相(?:情感)?障碍|心理疾病|神经衰弱症"
    r"|依恋类型|(?:焦虑型|回避型|恐惧型|紊乱型|不安全型)依恋"
    r"|性取向|政治倾向|宗教信仰"
    r"|(?:病理|精神科|心理科|临床)\s*(?:诊断|确诊)"
    r"|(?:确诊|诊断)(?:为|患有|有)?[\u4e00-\u9fff]{0,6}(?:抑郁|焦虑|躁郁|双相|精神|人格|心理|神经|依恋|障碍)"
    r"|(?:患有|患上|得了)[\u4e00-\u9fff]{0,4}(?:抑郁|焦虑症|躁郁|双相|精神|人格障碍|心理疾病)"
    r")",
    re.IGNORECASE,
)

# Conservative 4-class conflict classification patterns.
# Exclude bare everyday time adverbs ("最近", "近期", "目前", "现在", "如今", "以后") so
# situational habits like "周末最近喜欢在家做瑜伽" can coexist as `both_valid_different_scope`.
_EXPLICIT_CHANGE_RE = re.compile(
    r"(?:改为|改成|改到|改在|换成|换到|变成|变为|"
    r"调整为|调整到|不再|再也不|戒掉|停止|取消|更正|改喝|改吃|改去|改用|"
    r"从[^，,。！？!?]{1,12}(?:改|变成|变为|换成)|"
    r"(?:以前|之前)[^。！？!?；;\n]{1,24}(?:现在|如今)|"
    r"previously|no longer|switched to|changed to)",
    re.IGNORECASE,
)
_CLOCK_OR_QTY_RE = re.compile(
    r"[0-9一二三四五六七八九十百两零]+\s*(?:点半?|时|[:：][0-9]{1,2}|次|杯|份|圈|元|块|斤|公里|千米|分钟|小时|毫升|公斤|克|天|周|遍)"
)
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
USER_AUTHORED_CAUTION = "旧记忆由用户手动编辑过，请谨慎核对。"


class TimeWindow:
    """Half-open Beijing-time (UTC+8) interval `[start, end)` (safe under bare exec_module)."""

    __slots__ = ("start", "end", "matched_text", "granularity")

    def __init__(
        self,
        start: datetime,
        end: datetime,
        matched_text: str = "",
        granularity: str = "day",
    ) -> None:
        self.start = start
        self.end = end
        self.matched_text = matched_text
        self.granularity = granularity

    def overlaps(self, other: TimeWindow) -> bool:
        return self.start < other.end and other.start < self.end

    def contains(self, value: datetime | date) -> bool:
        if isinstance(value, datetime):
            dt = value.replace(tzinfo=BEIJING_TZ) if value.tzinfo is None else value.astimezone(BEIJING_TZ)
            return self.start <= dt < self.end
        day_start = datetime(value.year, value.month, value.day, tzinfo=BEIJING_TZ)
        day_end = day_start + timedelta(days=1)
        return self.start < day_end and day_start < self.end

    def to_dict(self) -> dict[str, str]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "matched_text": self.matched_text,
            "granularity": self.granularity,
        }


def _to_beijing(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(BEIJING_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=BEIJING_TZ)
    return now.astimezone(BEIJING_TZ)


def _day_bounds(dt: datetime) -> tuple[datetime, datetime]:
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _month_bounds(start: datetime) -> tuple[datetime, datetime]:
    if start.month == 12:
        return start, start.replace(year=start.year + 1, month=1)
    return start, start.replace(month=start.month + 1)


def _has_year_prefix(text: str, position: int) -> bool:
    while position:
        char = text[position - 1]
        if char not in YEAR_MONTH_SEPARATORS and not char.isspace():
            return char == "年"
        position -= 1
    return False


def _parse_zh_number(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if len(token) == 1 and token in _ZH_DIGITS:
        return _ZH_DIGITS[token]
    if token.startswith("十") and len(token) == 2 and token[1] in _ZH_DIGITS:
        return 10 + _ZH_DIGITS[token[1]]
    if token.endswith("十") and len(token) == 2 and token[0] in _ZH_DIGITS:
        return _ZH_DIGITS[token[0]] * 10
    if len(token) == 3 and token[1] == "十" and token[0] in _ZH_DIGITS and token[2] in _ZH_DIGITS:
        return _ZH_DIGITS[token[0]] * 10 + _ZH_DIGITS[token[2]]
    return None


def _parse_iso_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=BEIJING_TZ).astimezone(timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.replace(tzinfo=BEIJING_TZ).astimezone(timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta
    return idx // 12, (idx % 12) + 1


def sanitize_query(raw: str) -> str:
    """Strip zero-width characters, control chars, and copied chat metadata headers."""
    text = unicodedata.normalize("NFKC", raw or "")
    text = _ZERO_WIDTH_RE.sub("", text)
    text = _CONTROL_RE.sub(" ", text)
    text = _BRACKET_TS_RE.sub("", text)
    text = _SPEAKER_PREFIX_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def extract_content_time_windows(
    content: str,
    now: datetime | None = None,
    *,
    reference_time: datetime | None = None,
) -> list[TimeWindow]:
    """Extract all explicit absolute/year-month date windows mentioned inside a memory text.

    Uses `finditer` to collect every date mention in `content`, anchoring relative expressions
    (e.g. "去年12月", "5月10日") to `reference_time` when supplied (typically `updated_at`),
    falling back to `now`.
    """
    if not content:
        return []
    anchor = _to_beijing(reference_time if reference_time is not None else now)
    windows: list[TimeWindow] = []
    rel_spans: list[tuple[int, int]] = []

    for m_ymd in _REL_YEAR_MONTH_DAY_RE.finditer(content):
        month = _parse_zh_number(m_ymd.group("month"))
        day = _parse_zh_number(m_ymd.group("day"))
        if month is not None and day is not None and 1 <= month <= 12 and 1 <= day <= 31:
            offset = {"去年": -1, "今年": 0, "明年": 1}[m_ymd.group("year")]
            try:
                start = datetime(anchor.year + offset, month, day, tzinfo=BEIJING_TZ)
                w_start, w_end = _day_bounds(start)
                windows.append(TimeWindow(w_start, w_end, m_ymd.group(0), "day"))
                rel_spans.append((m_ymd.start(), m_ymd.end()))
            except (ValueError, OverflowError):
                pass

    for m_ym in _REL_YEAR_MONTH_RE.finditer(content):
        if any(rs <= m_ym.start() and m_ym.end() <= re_ for rs, re_ in rel_spans):
            continue
        month = _parse_zh_number(m_ym.group("month"))
        if month is not None and 1 <= month <= 12:
            offset = {"去年": -1, "今年": 0, "明年": 1}[m_ym.group("year")]
            try:
                start = datetime(anchor.year + offset, month, 1, tzinfo=BEIJING_TZ)
                w_start, w_end = _month_bounds(start)
                windows.append(TimeWindow(w_start, w_end, m_ym.group(0), "month"))
                rel_spans.append((m_ym.start(), m_ym.end()))
            except (ValueError, OverflowError):
                pass

    matches: list[tuple[int, re.Match[str]]] = []
    for pat in _ABSOLUTE_DATE_PATTERNS:
        matches.extend((m.start(), m) for m in pat.finditer(content))
    matches.extend((m.start(), m) for m in _ABSOLUTE_MONTH_PATTERN.finditer(content))
    matches.sort(key=lambda pair: pair[0])

    full_date_end = 0
    for pos, m in matches:
        if any(rs <= m.start() and m.end() <= re_ for rs, re_ in rel_spans):
            continue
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
            year = int(year_s) if year_s else anchor.year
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
    *,
    reference_time: datetime | None = None,
) -> bool:
    """Return True when any explicit date mention in `content` overlaps `window`."""
    if window is None or not content:
        return False
    return any(
        window.overlaps(cw)
        for cw in extract_content_time_windows(content, now=now, reference_time=reference_time)
    )


def _is_generic_recall_only(candidate: str) -> bool:
    """Return True when only generic recall framing nouns/stop-words remain after time stripping."""
    without_phrases = _GENERIC_RECALL_PHRASE_RE.sub("", candidate)
    remaining = [
        ch
        for ch in _SUBSTANTIVE_CHAR_RE.findall(without_phrases)
        if ch not in _GENERIC_RECALL_CHARS
    ]
    return len(remaining) == 0


def _strip_time_phrase(sanitized: str, matched_text: str) -> tuple[str, bool]:
    """Strip pure time phrase when a concrete topic remains; keep fallback on generic time queries."""
    if not matched_text or matched_text not in sanitized:
        return sanitized, False
    idx = sanitized.find(matched_text)
    left = sanitized[:idx].rstrip(_STRIP_GLUE_TRIM)
    right = sanitized[idx + len(matched_text) :].lstrip(_STRIP_GLUE_TRIM)
    candidate = _WHITESPACE_RE.sub(" ", f"{left} {right}").strip(" \t\r\n，,。！？!?；;：:")
    if len(_SUBSTANTIVE_CHAR_RE.findall(candidate)) < 2:
        return sanitized, False
    if _is_generic_recall_only(candidate):
        return sanitized, False
    if not tokenize_zh_search(candidate):
        return sanitized, False
    return candidate, True


def parse_query_window(query: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Parse Chinese/ISO time windows in UTC+8 while gating attribute queries and preserving pure-time fallback."""
    sanitized = sanitize_query(query)
    ref = _to_beijing(now)
    is_attr = bool(_STRONG_ATTRIBUTE_RE.search(sanitized)) and not bool(_EXPLICIT_PAST_TIME_RE.search(sanitized))
    today_start = datetime(ref.year, ref.month, ref.day, tzinfo=BEIJING_TZ)

    window_start: datetime | None = None
    window_end: datetime | None = None
    matched_text = ""
    granularity = ""

    if not is_attr and sanitized:
        m_ym = _REL_YEAR_MONTH_RE.search(sanitized)
        m_abs = _ABS_DATE_RE.search(sanitized)
        m_roll = _ROLLING_WINDOW_RE.search(sanitized)
        if m_ym:
            offset = {"去年": -1, "今年": 0, "明年": 1}[m_ym.group("year")]
            mo = _parse_zh_number(m_ym.group("month"))
            if mo and 1 <= mo <= 12:
                y = ref.year + offset
                ny, nmo = _add_months(y, mo, 1)
                window_start = datetime(y, mo, 1, tzinfo=BEIJING_TZ)
                window_end = datetime(ny, nmo, 1, tzinfo=BEIJING_TZ)
                matched_text, granularity = m_ym.group(0), "month"
        elif m_abs:
            try:
                y, mo, d = int(m_abs.group(1)), int(m_abs.group(2)), int(m_abs.group(3))
                window_start = datetime(y, mo, d, tzinfo=BEIJING_TZ)
                window_end = window_start + timedelta(days=1)
                matched_text, granularity = m_abs.group(0), "day"
            except ValueError:
                pass
        elif (abs_list := extract_content_time_windows(sanitized, now=ref)):
            first_w = abs_list[0]
            window_start, window_end = first_w.start, first_w.end
            matched_text, granularity = first_w.matched_text, first_w.granularity
        elif m_roll:
            n = _parse_zh_number(m_roll.group("num"))
            unit = m_roll.group("unit")
            if n and n > 0:
                days = n if unit in ("天", "日") else (n * 7 if unit in ("周", "星期") else n * 30)
                window_end = today_start + timedelta(days=1)
                window_start = window_end - timedelta(days=days)
                matched_text, granularity = m_roll.group(0), "rolling"
        elif "昨天" in sanitized or "昨日" in sanitized:
            window_start = today_start - timedelta(days=1)
            window_end = today_start
            matched_text, granularity = "昨天" if "昨天" in sanitized else "昨日", "day"
        elif "前天" in sanitized:
            window_start = today_start - timedelta(days=2)
            window_end = today_start - timedelta(days=1)
            matched_text, granularity = "前天", "day"
        elif "上周" in sanitized or "上星期" in sanitized:
            monday = today_start - timedelta(days=ref.weekday())
            window_start = monday - timedelta(days=7)
            window_end = monday
            matched_text, granularity = "上周" if "上周" in sanitized else "上星期", "week"
        elif "上个月" in sanitized or "上月" in sanitized:
            py, pmo = _add_months(ref.year, ref.month, -1)
            window_start = datetime(py, pmo, 1, tzinfo=BEIJING_TZ)
            window_end = datetime(ref.year, ref.month, 1, tzinfo=BEIJING_TZ)
            matched_text, granularity = "上个月" if "上个月" in sanitized else "上月", "month"
        elif "去年" in sanitized:
            window_start = datetime(ref.year - 1, 1, 1, tzinfo=BEIJING_TZ)
            window_end = datetime(ref.year, 1, 1, tzinfo=BEIJING_TZ)
            matched_text, granularity = "去年", "year"

    semantic_text = sanitized
    time_stripped = False
    if matched_text:
        semantic_text, time_stripped = _strip_time_phrase(sanitized, matched_text)

    has_window = window_start is not None and window_end is not None
    return {
        "sanitized": sanitized,
        "semantic_text": semantic_text,
        "is_attribute_query": is_attr,
        "time_stripped": time_stripped,
        "is_generic_time_query": bool(has_window and not time_stripped),
        "tokens": tokenize_zh_search(semantic_text),
        "time_window": (
            {
                "start": window_start.isoformat(),
                "end": window_end.isoformat(),
                "matched_text": matched_text,
                "granularity": granularity,
            }
            if has_window
            else None
        ),
    }


def tokenize_zh_search(text: str) -> list[str]:
    """Zero-RAM Chinese + English tokenizer (stopword-filtered CJK 2-grams, preserving negations)."""
    if not text:
        return []
    normalized = unicodedata.normalize("NFKC", str(text)).lower()
    cleaned = _ZH_SPLIT_PARTICLE_RE.sub(" ", normalized)
    tokens: list[str] = []
    for seg in _SEGMENT_RE.findall(cleaned):
        if seg[0].isascii():
            if seg in _EN_STOPWORDS:
                continue
            if len(seg) >= 2 or seg.isdigit():
                tokens.append(seg)
            continue
        seg_len = len(seg)
        if seg_len == 1:
            if seg not in _ZH_STOP_CHARS or seg in _ZH_NEGATION_CHARS:
                tokens.append(seg)
            continue
        emitted = 0
        for i in range(seg_len - 1):
            bg = seg[i : i + 2]
            if bg in _ZH_STOP_BIGRAMS:
                continue
            if (
                bg[0] in _ZH_STOP_CHARS
                and bg[1] in _ZH_STOP_CHARS
                and bg[0] not in _ZH_NEGATION_CHARS
                and bg[1] not in _ZH_NEGATION_CHARS
            ):
                continue
            tokens.append(bg)
            emitted += 1
        if emitted == 0:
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
    """Lucene Okapi BM25 over an authorized candidate pool (zero external deps)."""
    n = len(doc_token_lists)
    if n == 0 or not query_tokens:
        return [0.0] * n
    freqs = [Counter(doc) for doc in doc_token_lists]
    df: Counter[str] = Counter()
    for freq in freqs:
        df.update(freq.keys())
    avgdl = sum(len(doc) for doc in doc_token_lists) / max(1, n)
    if avgdl <= 0.0:
        return [0.0] * n
    q_unique = list(dict.fromkeys(query_tokens))
    scores: list[float] = []
    for doc, freq in zip(doc_token_lists, freqs):
        dl = len(doc)
        if dl == 0:
            scores.append(0.0)
            continue
        denom_norm = k1 * (1.0 - b + b * dl / avgdl)
        total = 0.0
        for term in q_unique:
            tf = freq.get(term, 0)
            if tf <= 0:
                continue
            idf = math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
            total += idf * (tf * (k1 + 1.0)) / (tf + denom_norm)
        scores.append(total)
    return scores


def recall_topic(query: str) -> str:
    """Trim surrounding punctuation without stripping meaningful words."""
    return sanitize_query(query).strip(_QUERY_PUNCTUATION)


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


def _has_factual_contrast(text_a: str, text_b: str) -> bool:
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


def _is_forgettable_personal(item: Mapping[str, Any]) -> bool:
    """True for personal chat/inferred memories that should retain distinct mem_ids during forget turns."""
    domain = str(item.get("domain") or "")
    if domain in ("shared_fact", "shared_ltm", "shared", "personal_preference"):
        return False
    return bool(
        domain in ("", "default", "personal", "personal_chat", "personal_inferred")
        or item.get("can_draft")
        or item.get("can_forget")
        or str(item.get("source") or "") == "personal_chat"
        or str(item.get("field_name") or item.get("field") or "") in ("chat", "inferred")
        or str(item.get("memory_type") or "") == "chat"
        or str(item.get("track") or "") in ("chat", "inferred")
    )


def deduplicate_near_duplicates(
    ranked: list[dict[str, Any]],
    *,
    overlap_threshold: float = 0.85,
    preserve_chat_refs: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Deduplicate near-identical records strictly within each `(domain, is_chat)` bucket.

    When `preserve_chat_refs=True` (forget/cleanup turns), never collapse two distinct
    forgettable personal memories (`mem_id` differs) into one so no target ref is missed.
    """
    kept: list[dict[str, Any]] = []
    buckets: dict[tuple[str, bool], list[tuple[str, set[str], str, dict[str, Any]]]] = {}
    dropped = 0
    for item in ranked:
        domain = str(item.get("domain") or "default")
        is_chat_bucket = (
            str(item.get("field_name") or item.get("field") or "") == "chat"
            or str(item.get("memory_type") or "") == "chat"
            or str(item.get("track") or "") == "chat"
            or domain == "personal_chat"
        )
        bucket_key = (domain, is_chat_bucket)
        content = str(item.get("content") or "")
        terms = set(tokenize_zh_search(content))
        mem_id = str(item.get("mem_id") or item.get("id") or "")
        is_dup = False
        for prev_content, prev_terms, prev_id, prev_item in buckets.setdefault(bucket_key, []):
            if (
                preserve_chat_refs
                and _is_forgettable_personal(item)
                and _is_forgettable_personal(prev_item)
                and (not mem_id or not prev_id or mem_id != prev_id)
            ):
                continue
            if content.strip().casefold() == prev_content.strip().casefold():
                is_dup = True
                break
            if not _has_factual_contrast(content, prev_content) and terms and prev_terms:
                cov = len(terms & prev_terms) / min(len(terms), len(prev_terms))
                if cov >= overlap_threshold:
                    is_dup = True
                    break
        if is_dup:
            dropped += 1
        else:
            buckets[bucket_key].append((content, terms, mem_id, item))
            kept.append(item)
    return kept, dropped


def deduplicate_same_domain(
    ranked: list[dict[str, Any]],
    *,
    overlap_threshold: float = 0.85,
    preserve_chat_refs: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Backwards-compatible alias for `deduplicate_near_duplicates`."""
    return deduplicate_near_duplicates(
        ranked,
        overlap_threshold=overlap_threshold,
        preserve_chat_refs=preserve_chat_refs,
    )


def apply_rerank_with_alias_protection(
    ranked: list[dict[str, Any]],
    rerank_scores: Mapping[str, float],
    *,
    alias_hit_ids: set[str] | None = None,
    min_score: float = 0.15,
    min_score_ratio: float = 0.40,
    ratio_protect_score: float = 0.28,
) -> list[dict[str, Any]]:
    """Apply cross-encoder rerank scores while preserving alias hits and high-confidence secondary hits.

    Items with score >= `ratio_protect_score` (default 0.28) are protected from being pruned by
    `min_score_ratio * top_score` when `top_score` is near 1.0 (e.g. 0.95).
    """
    scored: list[dict[str, Any]] = []
    for item in ranked:
        key = str(item.get("id") or "")
        r_val = rerank_scores.get(key)
        if isinstance(r_val, (int, float)) and math.isfinite(float(r_val)):
            updated = dict(item)
            updated["rerank_score"] = round(float(r_val), 4)
            updated["score"] = round(float(r_val), 4)
            scored.append(updated)
    if not scored:
        return ranked
    scored.sort(key=lambda row: (-row["score"], row["id"]))
    top_score = scored[0]["score"]
    ratio_cut = top_score * min_score_ratio
    protect_floor = max(0.0, float(ratio_protect_score))
    protected = alias_hit_ids or set()
    kept: list[dict[str, Any]] = []
    for row in scored:
        sc = row["score"]
        if sc < min_score:
            continue
        if (
            min_score_ratio > 0.0
            and top_score > 0.0
            and sc < ratio_cut
            and row["id"] not in protected
            and (protect_floor <= 0.0 or sc < protect_floor)
        ):
            continue
        kept.append(row)
    return kept


def rank_hybrid_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    aliases: tuple[str, ...] = (),
    embedding_model: str = "",
    top_k: int = 8,
    fusion_mode: str = "score_max",
    rerank_scores: Mapping[str, float] | None = None,
    min_rerank_score: float = 0.15,
    min_rerank_ratio: float = 0.40,
    ratio_protect_score: float = 0.28,
    dedup_same_domain: bool = False,
    preserve_chat_refs: bool = False,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Rank candidates via lexical/BM25 + alias + semantic + time-window fallback + optional cloud rerank."""
    mode = fusion_mode if fusion_mode in _VALID_FUSION_MODES else "score_max"
    primary, expanded_aliases = recall_aliases(recall_topic(query), aliases)
    search_terms = [primary, *expanded_aliases] if primary else list(expanded_aliases)
    if not search_terms:
        return []

    parsed = parse_query_window(primary, now=now)
    window = parsed["time_window"]
    win_obj: TimeWindow | None = None
    if window is not None:
        win_start = _parse_iso_dt(window["start"])
        win_end = _parse_iso_dt(window["end"])
        if win_start is not None and win_end is not None:
            win_obj = TimeWindow(
                win_start.astimezone(BEIJING_TZ),
                win_end.astimezone(BEIJING_TZ),
                matched_text=str(window.get("matched_text") or ""),
                granularity=str(window.get("granularity") or "day"),
            )
    time_stripped = bool(parsed.get("time_stripped", False))
    is_generic_time_query = bool(win_obj is not None and not time_stripped)
    semantic_topic = str(parsed.get("semantic_text") or primary)

    threshold = semantic_threshold(embedding_model)
    valid_rows: list[tuple[str, dict[str, Any], str]] = []
    for idx, row in enumerate(candidates):
        if not isinstance(row, dict):
            continue
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        valid_rows.append((str(row.get("id") or row.get("mem_id") or f"item-{idx + 1}"), row, content))
    if not valid_rows:
        return []

    has_any_vector = any(isinstance(row.get("semantic_score"), (int, float)) for _, row, _ in valid_rows)

    # Zero-RAM Okapi BM25 across the authorized candidate pool
    doc_tokens = [tokenize_zh_search(content) for _, _, content in valid_rows]
    bm25_terms = [semantic_topic, *expanded_aliases] if semantic_topic else search_terms
    all_q_tokens = [] if is_generic_time_query else tokenize_zh_search(" ".join(bm25_terms))
    raw_bm25 = bm25_scores(all_q_tokens, doc_tokens)
    max_bm25 = max(raw_bm25) if raw_bm25 else 0.0

    lexical_scores: dict[str, float] = {}
    semantic_scores: dict[str, float] = {}
    time_match_meta: dict[str, tuple[bool, float, float]] = {}  # (matched, boost, standalone)
    alias_hit_ids: set[str] = set()
    row_by_key: dict[str, dict[str, Any]] = {}

    for (key, row, content), bm25_raw in zip(valid_rows, raw_bm25):
        row_by_key[key] = row
        best_lex = 0.0
        if not is_generic_time_query:
            for t_idx, term in enumerate(search_terms):
                ov = lexical_overlap(term, content)
                sc = lexical_relevance(term, content, ov, has_vector=has_any_vector)
                if sc > best_lex:
                    best_lex = sc
                if t_idx > 0 and sc > 0.0:
                    alias_hit_ids.add(key)
            if semantic_topic and semantic_topic != primary:
                ov_s = lexical_overlap(semantic_topic, content)
                sc_s = lexical_relevance(semantic_topic, content, ov_s, has_vector=has_any_vector)
                if sc_s > best_lex:
                    best_lex = sc_s

        if best_lex > 0.0:
            bm25_norm = (bm25_raw / max_bm25) if max_bm25 > 0.0 else 0.0
            lexical_scores[key] = min(1.0, max(best_lex, 0.25 + 0.55 * bm25_norm))

        sem_val = row.get("semantic_score")
        if isinstance(sem_val, (int, float)) and float(sem_val) >= threshold:
            semantic_scores[key] = float(sem_val)

        if win_obj is not None:
            explicit_event_dt = _parse_iso_dt(row.get("event_at"))
            updated_dt = _parse_iso_dt(row.get("updated_at"))
            ref_dt = updated_dt or now
            content_windows = extract_content_time_windows(content, now=now, reference_time=ref_dt)
            event_matches = bool(explicit_event_dt and win_obj.contains(explicit_event_dt))
            content_matches = any(win_obj.overlaps(cw) for cw in content_windows)
            fallback_updated_matches = bool(
                explicit_event_dt is None and not content_windows and updated_dt and win_obj.contains(updated_dt)
            )
            if event_matches or content_matches or fallback_updated_matches:
                t_boost = 0.08 if event_matches else 0.06
                t_standalone = 0.0
                if not time_stripped:
                    t_standalone = 0.35 if event_matches else 0.32
                elif event_matches and best_lex > 0.0:
                    t_standalone = 0.32
                time_match_meta[key] = (True, t_boost, t_standalone)

    bonus = agreement_bonus(lexical_scores, semantic_scores)
    time_standalone_ids = {k for k, (_, _, standalone) in time_match_meta.items() if standalone > 0.0}
    admitted = lexical_scores.keys() | semantic_scores.keys() | time_standalone_ids

    # Precompute channel ranks when weighted_rrf is requested
    lex_rank_map = {
        k: idx for idx, k in enumerate(sorted(lexical_scores, key=lexical_scores.__getitem__, reverse=True), 1)
    }
    sem_rank_map = {
        k: idx for idx, k in enumerate(sorted(semantic_scores, key=semantic_scores.__getitem__, reverse=True), 1)
    }

    ranked: list[dict[str, Any]] = []
    for key in admitted:
        lex = lexical_scores.get(key, 0.0)
        sem = semantic_scores.get(key, 0.0)
        b = bonus.get(key, 0.0)
        has_content_hit = key in lexical_scores or key in semantic_scores
        t_matched, t_boost, t_standalone = time_match_meta.get(key, (False, 0.0, 0.0))

        if has_content_hit:
            if mode == "weighted_rrf":
                rrf = (
                    (0.55 / (60 + sem_rank_map[key]) if key in sem_rank_map else 0.0)
                    + (0.45 / (60 + lex_rank_map[key]) if key in lex_rank_map else 0.0)
                )
                total = max(lex, sem) * 0.5 + rrf * 30.0
            else:
                total = max(lex, sem) + b
            if t_matched:
                total += t_boost
            matched_by = (
                "both"
                if key in lexical_scores and key in semantic_scores
                else ("lexical" if key in lexical_scores else "semantic")
            )
        else:
            total = t_standalone
            matched_by = "time"

        row = row_by_key[key]
        entry: dict[str, Any] = {
            "id": key,
            "content": row.get("content"),
            "score": round(total, 4),
            "lexical_score": round(lex, 4),
            "semantic_score": round(sem, 4),
            "matched_by": matched_by,
            "alias_hit": key in alias_hit_ids,
        }
        if row.get("mem_id"):
            entry["mem_id"] = str(row["mem_id"])
        if row.get("domain"):
            entry["domain"] = str(row["domain"])
        for meta_key in ("field_name", "field", "memory_type", "source", "track"):
            if row.get(meta_key):
                entry[meta_key] = str(row[meta_key])
        for flag_key in ("can_draft", "can_forget"):
            if row.get(flag_key) is not None:
                entry[flag_key] = bool(row[flag_key])
        if t_matched:
            entry["time_window_match"] = True
        ranked.append(entry)

    ranked.sort(key=lambda item: (-item["score"], item["id"]))
    if rerank_scores:
        ranked = apply_rerank_with_alias_protection(
            ranked,
            rerank_scores,
            alias_hit_ids=alias_hit_ids,
            min_score=min_rerank_score,
            min_score_ratio=min_rerank_ratio,
            ratio_protect_score=ratio_protect_score,
        )
    if dedup_same_domain:
        ranked, _ = deduplicate_near_duplicates(ranked, preserve_chat_refs=preserve_chat_refs)
    return ranked[: max(1, min(50, top_k))]


def is_pathological_diagnosis_label(text: str) -> bool:
    """Return True when candidate memory text contains clinical/pathological diagnosis labels."""
    return isinstance(text, str) and bool(_PATHOLOGICAL_LABEL_RE.search(text))


def is_third_party_habit(content: str) -> bool:
    """Block extracted habits whose subject is a third party rather than the user."""
    text = (content or "").strip()
    if not text or _USER_EXPERIENCER_RE.search(text):
        return False
    return bool(_THIRD_PARTY_HABIT_RE.search(text))


def _extract_scopes(text: str) -> dict[str, set[str]]:
    scopes: dict[str, set[str]] = {}
    for dim, bucket, pat in _SCOPE_PATTERNS:
        if pat.search(text):
            scopes.setdefault(dim, set()).add(bucket)
    return scopes


class ConflictAssessment:
    """Result of conservative 4-class conflict classification (safe under bare exec_module)."""

    __slots__ = (
        "allow_candidate",
        "conflict_kind",
        "conflict_reason",
        "recommended_action",
        "user_authored_caution",
    )

    def __init__(
        self,
        *,
        allow_candidate: bool,
        conflict_kind: str,
        conflict_reason: str,
        recommended_action: str,
        user_authored_caution: bool = False,
    ) -> None:
        self.allow_candidate = allow_candidate
        self.conflict_kind = conflict_kind
        self.conflict_reason = conflict_reason
        self.recommended_action = recommended_action
        self.user_authored_caution = user_authored_caution


def classify_conflict(
    candidate_content: str,
    previous_content: str,
    *,
    candidate_time: Any = None,
    previous_time: Any = None,
    user_authored: bool = False,
) -> ConflictAssessment:
    """Conservative 4-class conflict classification (never auto-commits overwrites)."""
    cand_dt = _parse_iso_dt(candidate_time)
    prev_dt = _parse_iso_dt(previous_time)
    if cand_dt is not None and prev_dt is not None and cand_dt < prev_dt:
        return ConflictAssessment(
            allow_candidate=False,
            conflict_kind="temporal_correction",
            conflict_reason="新候选的证据时间早于已有记忆，已阻止旧证据覆盖新记忆。",
            recommended_action="block_stale",
            user_authored_caution=user_authored,
        )

    explicit_change = bool(_EXPLICIT_CHANGE_RE.search(candidate_content))

    c_scopes = _extract_scopes(candidate_content)
    p_scopes = _extract_scopes(previous_content)
    if not explicit_change:
        for dim in set(c_scopes) & set(p_scopes):
            if c_scopes[dim].isdisjoint(p_scopes[dim]):
                return ConflictAssessment(
                    allow_candidate=True,
                    conflict_kind="both_valid_different_scope",
                    conflict_reason="两条记忆适用场景不同（如工作日与周末、白天与夜间），建议交由用户确认是否同时保留。",
                    recommended_action="review_keep_both",
                    user_authored_caution=user_authored,
                )

    if explicit_change:
        return ConflictAssessment(
            allow_candidate=True,
            conflict_kind="temporal_correction",
            conflict_reason="检测到明确偏好变更或习惯调整表达，建议交由用户确认是否替换旧记忆。",
            recommended_action="review_replace",
            user_authored_caution=user_authored,
        )

    polarity_flip = bool(_NEGATION_RE.search(candidate_content)) != bool(_NEGATION_RE.search(previous_content))
    qty_change = set(_CLOCK_OR_QTY_RE.findall(candidate_content)) != set(_CLOCK_OR_QTY_RE.findall(previous_content))
    if polarity_flip or qty_change:
        return ConflictAssessment(
            allow_candidate=True,
            conflict_kind="factual_conflict",
            conflict_reason="新旧表述在正反倾向或关键数值上存在冲突，请由用户确认取舍。",
            recommended_action="review_replace",
            user_authored_caution=user_authored,
        )

    return ConflictAssessment(
        allow_candidate=True,
        conflict_kind="complementary",
        conflict_reason="两条记录偏向补充细化而非直接互斥，建议由用户决定是否同时保留。",
        recommended_action="review_keep_both",
        user_authored_caution=user_authored,
    )


def normalize_dedup_key(text: str) -> str:
    """Normalize surrounding whitespace and trailing Chinese period while preserving numbers/negation."""
    return unicodedata.normalize("NFC", text or "").strip().removesuffix("。").strip().lower()


def verify_memory_candidates(
    candidates: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    existing_memories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify extracted memory candidates against verbatim quotes, third-party guard, and 4-class conflicts."""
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
        if is_third_party_habit(content):
            rejected.append({"index": idx, "content": content, "reason": "检测到他人个人习惯而非用户本人偏好，已拦截。"})
            continue
        if is_pathological_diagnosis_label(content):
            rejected.append({"index": idx, "content": content, "reason": "检测到临床病理诊断或受保护属性标签，已单条拦截。"})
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
            if prev.get("read_only") is True:
                # Read-only chat memories participate in `redundant` dedup ONLY and must
                # never be targeted for conflicting replacement.
                record["decision"] = "new"
            else:
                assessment = classify_conflict(
                    content,
                    str(prev.get("content") or ""),
                    candidate_time=item.get("event_at") or item.get("observed_at"),
                    previous_time=prev.get("event_at") or prev.get("updated_at"),
                    user_authored=bool(prev.get("user_authored", False)),
                )
                if not assessment.allow_candidate:
                    rejected.append({"index": idx, "content": content, "reason": assessment.conflict_reason})
                    continue
                record["related_memory"] = related
                record["related_memory_version"] = prev.get("version", 1)
                record["previous_content"] = prev.get("content")
                record["conflict_kind"] = assessment.conflict_kind
                record["conflict_reason"] = assessment.conflict_reason
                record["recommended_action"] = assessment.recommended_action
                if assessment.user_authored_caution:
                    record["user_authored_caution"] = USER_AUTHORED_CAUTION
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
    """openJiuwen Tool for Chinese time-window parsing, BM25+semantic+rerank fusion, and conflict-safe verification."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="hybrid_recall_memory",
                name="hybrid_recall_memory",
                description=(
                    "解析中文时间窗并识别属性问法，按 BM25 词法、同义词、语义向量和跨编码器精排做混合排序"
                    "（保留别名命中、支持同域去重与无向量兜底），逐字核验长期记忆原文证据与 4 类保守冲突，"
                    "拦截他人习惯并生成不含内部 ID 的脱敏来源摘要。"
                ),
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "parse_query",
                                "extract_time_windows",
                                "expand_aliases",
                                "rank_candidates",
                                "verify_memory_candidates",
                                "format_public_sources",
                            ],
                            "description": (
                                "要执行的动作：parse_query(解析中文时间窗与属性问法门控)、"
                                "extract_time_windows(提取正文中的全部日期时间窗，支持 reference_time 锚定)、"
                                "expand_aliases(拆解同义词与语义开关判断)、"
                                "rank_candidates(BM25+同义词+语义+精排混合排序与同域去重)、"
                                "verify_memory_candidates(逐字证据、他人习惯/病理诊断单条拦截与只读/4 类保守冲突核验)、"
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
                            "description": "verify_memory_candidates 时传入已有长期记忆，用于判断重复与 4 类冲突。",
                        },
                        "embedding_model": {
                            "type": "string",
                            "description": "可选向量模型名，用于匹配余弦阈值。",
                        },
                        "fusion_mode": {
                            "type": "string",
                            "enum": ["score_max", "weighted_rrf"],
                            "description": "多路融合策略：score_max（默认）或 weighted_rrf。",
                        },
                        "rerank_scores": {
                            "type": "object",
                            "description": "可选的跨编码器精排分数映射 {record_id: score}。",
                        },
                        "dedup_same_domain": {
                            "type": "boolean",
                            "description": "是否按 domain 桶执行近重复折叠（绝不跨个人域/共享域合并）。",
                        },
                        "preserve_chat_refs": {
                            "type": "boolean",
                            "description": "遗忘/清理检索场景设为 true，保留全部独立个人 mem_id 避免遗漏待忘条目。",
                        },
                        "ratio_protect_score": {
                            "type": "number",
                            "description": "精排比例保护阈值（默认 0.28），高于该分数的次高相关记忆不被 0.95 首条按比例误杀。",
                        },
                        "content": {
                            "type": "string",
                            "description": "extract_time_windows 时传入待提取日期的记忆正文。",
                        },
                        "reference_time": {
                            "type": "string",
                            "description": "extract_time_windows 时可选锚定时间（如记忆的 updated_at ISO 字符串）。",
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
                "error": "请指定 action（parse_query / expand_aliases / rank_candidates / verify_memory_candidates / format_public_sources）。",
            }
        try:
            if action == "parse_query":
                query = str(inputs.get("query") or "")
                now_dt = _parse_iso_dt(inputs.get("now"))
                return {"success": True, **parse_query_window(query, now=now_dt)}

            if action == "extract_time_windows":
                content = str(inputs.get("content") or inputs.get("query") or "")
                now_dt = _parse_iso_dt(inputs.get("now"))
                ref_dt = _parse_iso_dt(inputs.get("reference_time"))
                windows = extract_content_time_windows(content, now=now_dt, reference_time=ref_dt)
                return {
                    "success": True,
                    "windows": [w.to_dict() for w in windows],
                    "count": len(windows),
                }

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
                raw_rerank = inputs.get("rerank_scores")
                rerank_map = raw_rerank if isinstance(raw_rerank, dict) else None
                mode = str(inputs.get("fusion_mode") or "score_max")
                preserve_refs = bool(inputs.get("preserve_chat_refs", False))
                raw_protect = inputs.get("ratio_protect_score", 0.28)
                protect_score = float(raw_protect) if isinstance(raw_protect, (int, float)) else 0.28
                ranked = rank_hybrid_candidates(
                    query,
                    rows,
                    aliases=alias_tuple,
                    embedding_model=str(inputs.get("embedding_model") or ""),
                    top_k=int(inputs.get("top_k", 8)),
                    fusion_mode=mode,
                    rerank_scores=rerank_map,
                    ratio_protect_score=protect_score,
                    dedup_same_domain=bool(inputs.get("dedup_same_domain", False)),
                    preserve_chat_refs=preserve_refs,
                    now=_parse_iso_dt(inputs.get("now")),
                )
                return {
                    "success": True,
                    "ranked": ranked,
                    "count": len(ranked),
                    "recall_trace": {
                        "fusion_mode": mode if mode in _VALID_FUSION_MODES else "score_max",
                        "candidate_count": len(rows),
                        "returned_count": len(ranked),
                        "rerank_applied": bool(rerank_map),
                        "alias_hits": sum(1 for r in ranked if r.get("alias_hit")),
                        "time_window_matches": sum(1 for r in ranked if r.get("time_window_match")),
                        "preserve_chat_refs": preserve_refs,
                    },
                }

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
