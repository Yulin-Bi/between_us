"""Resolve explicit user filters only. The chat lease and TurnAccess still govern every read."""

import calendar
import re
import unicodedata
from datetime import date, timedelta

from app.agents.chat_reads import (
    AGREEMENTS, EMOTIONS, MEMOS, _CHANGE, _COUNT, _DAYS, _MOOD, _QUERY, _QUOTED, _REQUEST, _SOURCE, _read_refusal, plan_access,
)


def wants_next_page(message: str) -> bool:
    """Accept only a standalone request to continue an authorized search."""
    text = re.sub(r"[\s，。？、！,.!?]+", "", message)
    return bool(re.fullmatch(
        r"(?:请|麻烦|帮我|能不能|可以|再|继续|接着|接下来|看看?|查查?|翻到|翻|显示|给我|列出){0,6}"
        r"(?:下(?:一|1)?页|继续翻页|往前查查?|(?:查|看)更早的记录)"
        r"(?:还有吗|还有没有|吗|呢|吧|谢谢){0,2}", text,
    ))


_DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")
_NUMBERS = re.compile(r"[一二两三四五六七八九零〇十]{1,4}(?=年|月|个|天|日|号|周|页|条|项)")
_YEAR = r"(?:\d{4}年|去年|今年|本年|明年)"
_STAMP = re.compile(
    r"(?<!\d)\d{4}[-/.]\d{1,2}(?:[-/.]\d{1,2})?(?!\d)"
    r"|(?:最近|近|过去)\d{1,3}(?:个?月|周|天|日)"
    r"|(?<!\d)\d{1,3}(?:个月|周|天)前"
    r"|(?:上上|上|下|本|这)(?:个?月)(?:\d{1,2}[日号])?"
    r"|(?:上上|上|下|本|这)(?:周|个?星期)[一二三四五六日天]?"
    rf"|{_YEAR}?\d{{1,2}}月(?:\d{{1,2}}[日号])?"
    rf"|{_YEAR}|前天|昨天|昨日|今天|今日|明天|后天"
)
_DAY = timedelta(days=1)


def _arabic(m: re.Match) -> str:
    digits = m[0].translate(_DIGITS)
    if "十" in digits:
        head, tail = digits.split("十", 1)
        if "十" in tail:
            return m[0]
        return (head or "1") + (tail or "0")
    return digits


_LIST_SIZE = re.compile(
    r"(?<![\d一二两三四五六七八九十])(\d{1,2}|[一二两三四五六七八九十]{1,3})"
    r"(?:条|项|件(?=事|[呢吗啊？?，。]|$)|个(?=安排|约定|计划|任务|记录)|道|组|篇|段|次)"
)


def requested_list_size(message: str) -> int | None:
    """Soft presentation hint only. Do not modify RPC filters or page size."""
    text = _QUOTED.sub("…", unicodedata.normalize("NFKC", message))
    matches = list(_LIST_SIZE.finditer(text))
    if len(matches) != 1 or not re.search(r"最近|最新|更早|往前|列出|只看|只说|前面|最早", text):
        return None
    number = re.sub(r"[一二两三四五六七八九十]{1,3}", _arabic, matches[0][1])
    return int(number) if number.isdecimal() and 1 <= int(number) <= 99 else None


def _shift(d: date, months: int) -> date:
    year_diff, index = divmod(d.month - 1 + months, 12)
    year, month = d.year + year_diff, index + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _period(token: str, today: date) -> tuple[date, date]:
    if token in {"前天", "昨天", "昨日", "今天", "今日", "明天", "后天"}:
        offset = {"前天": -2, "昨天": -1, "昨日": -1, "明天": 1, "后天": 2}.get(token, 0)
        d = today + offset * _DAY
        return d, d
    if token.startswith(("最近", "近", "过去")):
        n = int(re.search(r"\d+", token)[0])
        if n < 1:
            raise ValueError
        start = _shift(today, -n) if token.endswith("月") else today - _DAY * n * (7 if token.endswith("周") else 1)
        return start + _DAY, today
    if token.endswith("天前"):
        d = today - timedelta(days=int(token[:-2]))
        return d, d
    if "周" in token or "星期" in token or re.fullmatch(r"(?:上上|上|下|本|这)个?月.*|[0-9]+个月前", token):
        offset = -int(re.search(r"\d+", token)[0]) if token.endswith("前") else (
            -2 if token.startswith("上上") else {"上": -1, "下": 1}.get(token[0], 0)
        )
        if "周" in token or "星期" in token:
            monday = today + timedelta(weeks=offset, days=-today.weekday())
            if token[-1] in "一二三四五六日天":
                d = monday + min("一二三四五六日天".index(token[-1]), 6) * _DAY
                return d, d
            return monday, monday + 6 * _DAY
        first = _shift(today.replace(day=1), offset)
        if day := re.search(r"(\d+)[日号]", token):
            d = first.replace(day=int(day[1]))
            return d, d
        return first, _shift(first, 1) - _DAY

    year = today.year + {"去年": -1, "明年": 1}.get(token[:2], 0)
    if raw_year := re.match(r"\d{4}", token):
        year = int(raw_year[0])
    if token.endswith("年"):
        return date(year, 1, 1), date(year, 12, 31)
    parts = re.findall(r"\d+", token[4:] if raw_year else token)
    first = date(year, int(parts[0]), 1)
    if len(parts) > 1:
        d = first.replace(day=int(parts[1]))
        return d, d
    return first, _shift(first, 1) - _DAY


def _dates(text: str, today: date) -> dict:
    stamps = list(_STAMP.finditer(text))
    if not stamps:
        return {}
    try:
        first = stamps[0]
        start, end = _period(first[0], today)
        if len(stamps) > 1:
            # A comparison or two separate questions cannot be reduced to a single range.
            if len(stamps) != 2 or text[first.end():stamps[1].start()] not in {"至", "到", "~", "-", "—"}:
                return {}
            tail = stamps[1][0]
            if month := re.match(r"(\d+)月", tail):
                # Carry an explicit year over a shorthand second date.
                year = start.year + int(start.month == 12 and int(month[1]) == 1)
                tail = f"{year}年{tail}"
            _, end = _period(tail, today)
        elif day := re.match(r"(?:至|到|~|-|—)(\d{1,2})[日号]", text[first.end():]):
            end = start.replace(day=int(day[1]))
        elif text[:first.start()].endswith(("截至", "截止到")):
            return {"end_date": end.isoformat()}
        elif text[first.end():].startswith(("之前", "以前")):
            return {"end_date": (start - _DAY).isoformat()}
        elif text[first.end():].startswith(("之后", "以后")):
            return {"start_date": (end + _DAY).isoformat()}
        elif text[first.end():].startswith(("以来", "至今", "到现在")):
            end = today
        if start > end:
            raise ValueError
        return {"start_date": start.isoformat(), "end_date": end.isoformat()}
    except (ValueError, OverflowError):
        raise ValueError("INVALID_SEARCH_DATE") from None


_COMPARISON = re.compile(r"分别|各有|各自|对比|比较")
_RECORD_SCOPE = re.compile(
    r"查|搜|检索|调取|统计|列出|记录|资料|笔记|日记|数据|档案|历史|原文|聊天|对话|消息"
    r"|(?:说|记|写|提)(?:过|了|下)|时段|范围|限定|限于|(?:只|仅)(?:限|按|用|从|据|根据|参考|考虑|针对)"
)


def comparison_periods(message: str, today: date) -> set[tuple[str, str]]:
    """Require complete named periods for record comparisons only."""
    text = _NUMBERS.sub(_arabic, _QUOTED.sub("…", unicodedata.normalize("NFKC", message)))
    stamps = list(_STAMP.finditer(text))
    if len(stamps) < 2 or not _COMPARISON.search(text):
        return set()
    # Two objects can be dated independently of when either was recorded.
    # Keep explicit reads, counts and user limits even without a named source.
    if not (_SOURCE.search(text) or _COUNT.search(text) or _DAYS.search(text) or _RECORD_SCOPE.search(text)
            or any(_REQUEST.match(part.strip()) for part in re.split(r"[,。!?;\n]", _COMPARISON.sub(",", text)))):
        return set()
    if any(text[a.end():b.start()].strip() in {"至", "到", "~", "-", "—"} for a, b in zip(stamps, stamps[1:])):
        return set()
    return {(start.isoformat(), end.isoformat()) for start, end in (_period(m[0], today) for m in stamps)}


def _status(text: str) -> str | None:
    if re.search(r"逾期|过期|超期|超(?:过|出)了?截止|过了截止|已经?过了?期", text):
        return "overdue"
    if re.search(r"未完成|没(?:有)?(?:做完|完成|办完)|待完成|未办|没做|没办|未做|(?:需要|应当|应该|必须|应|需)完成", text):
        return "open"
    if re.search(r"已完成|完成了|完成的|完成过|做完|办完|已办|完成(?:多少|几|数量|总数)", text):
        return "done"
    return None


def _keyword(text: str, quotes: list[str]) -> str | None:
    if len(quotes) == 1 and re.search(
        r"(?:含|提到|带有|关键词|关键字|关于|查|搜|检索|找|里|中|写到|题为|看|出现|标题|有|写着)[^,。]{0,22}…", text,
    ):
        return quotes[0].strip() or None
    term = re.search(
        r"(?:关于|包含|含有|带有|提到了?|涉及|关键词|关键字)(?:为|是|叫|:)?"
        r"([^,。?!;…]{1,64}?)(?:的(?:个人|小|共同|共享)?(?:备忘|随记|待办|情绪|心情|约定|记录|第|总|数量|共)"
        r"|的是哪几条|有多少|有哪些|有几条|[,。?!;]|$)",
        text,
    )
    return re.sub(r"(?:这)?(?:二|两|三|四)个?字$", "", term[1]).strip() if term else None


def infer_filters(message: str, tool: str, today: date) -> dict:
    """Return only unambiguous constraints. All dates include both endpoints in Beijing time."""
    access = plan_access(message)
    if tool not in (MEMOS, EMOTIONS, AGREEMENTS) or tool in access.blocked:
        return {}
    quoted = []

    def protect(match: re.Match) -> str:
        quoted.append(match[0][1:-1])
        return f"\x00{len(quoted) - 1}\x00"

    # Literal keywords cannot instruct the assistant or introduce a date or a different tool.
    text = unicodedata.normalize("NFKC", _QUOTED.sub(protect, message.replace("\x00", ""))).replace("...", "…")
    text = re.sub(r"\s", "", text.replace("\n", ","))
    # A replacement deadline or title describes the new value, not a filter
    # on the old item. Keep any date or literal that identifies the original.
    editing = tool == MEMOS and access.todo_operation == "update"
    if editing and (change := _CHANGE.search(text)):
        text = text[:change.end()]
    elif tool == MEMOS and access.todo_operation == "create":
        # The new task's deadline isn't a time range for an independent read.
        text = ",".join(part for part in re.split(r"[,。!?;]", text)
                        if _REQUEST.match(part) or _QUERY.search(part) or _COUNT.search(part) or _DAYS.search(part))
    # Shared count requests must survive splitting independent date ranges.
    separate_counts = re.search(r"(?:分别|各)(?:统计|有多少|有几|多少条|几条|多少个|几个|的数量)", text)
    count_group = re.match(r"(?:麻烦|请|帮我|只|仅|再|先)*统计[^,。!?\n;]+$", text.rstrip("。!?"))
    # Keep a shared prefix ("上月待办和约定") on both sources, but separate
    # independently qualified clauses ("上月待办和本月约定").
    text = re.sub(
        rf"(?:以及|还有|和|及|与|、)(?=(?:我们?的?)?(?:{_STAMP.pattern}|包含|关于|含有|带有|逾期|未完成|已完成))",
        ",", text,
    )
    if len(quoted) > 1:
        text = re.sub(rf"(?:以及|还有|和|及|与|、)(?=(?:我们?的?)?(?:{_SOURCE.pattern}))", ",", text)
    parts = []
    found = False
    kinds = set()
    scope = set()
    for part in re.split(r"[,。!?\n;]", text):
        mentions = list(_SOURCE.finditer(part))
        if _read_refusal(part, mentions):
            continue
        sources = {m.lastgroup for m in mentions}
        items = sources & {"todo", "memo"}
        if items:
            sources.add(MEMOS)
        if not sources and _MOOD.search(part) and (_DAYS.search(part) or _COUNT.search(part)):
            sources.add(EMOTIONS)
        if sources:
            scope = sources
        if scope and tool not in scope:
            continue
        if tool in sources:
            found = True
            kinds.update(items)
        parts.append(part)
    if not found:
        return {}
    quotes = []

    def restore(match: re.Match) -> str:
        # A second query may name a different keyword or mood. Resolve only
        # literals still present after scoping, never copy another tool's text.
        quotes.append(quoted[int(match[1])])
        return "…"

    text = re.sub(r"\x00(\d+)\x00", restore, ",".join(parts))
    result = {}
    if (tool == EMOTIONS and len(quotes) == 1 and _MOOD.fullmatch(quotes[0])
            and not re.search(r"含|提到|带有|关键词|关键字|关于", text)):
        text = text.replace("…", quotes[0])
    q = _keyword(text, quotes)
    if q:
        result["q"] = q
        text = text.replace(q, "…")
    text = _NUMBERS.sub(_arabic, text)
    result.update(_dates(text, today))
    if _DAYS.search(text):
        result["mode"] = "days"
    elif re.search(r"哪几(?:条|项|个|笔)", text):
        result["mode"] = "list"
    elif _COUNT.search(text) or ((separate_counts or count_group or "统计" in text)
                                 and not re.search(r"列表|列出|明细", text)):
        result["mode"] = "count"
    elif re.search(r"哪些|列出|列一下|列举|列表|明细|每页|第\d+页", text):
        result["mode"] = "list"
    if page := re.search(r"第(\d{1,9})页", text):
        result["page"] = int(page[1])
    if limit := re.search(r"(?:每页|最多|最近|最新|前|只看|只要|显示|列出|查看)(?:的)?(\d{1,9})(?:条|项|个(?!月))", text):
        result["limit"] = int(limit[1])
    if tool == EMOTIONS:
        labels = set(_MOOD.findall(text))
        if len(labels) == 1:
            result["mood"] = labels.pop()
        elif not labels and re.search(r"(?:心情|情绪)(?:不太好|不好|很差|低落)|负面情绪", text):
            result["mood"] = "distress"
    if tool == AGREEMENTS or (tool == MEMOS and kinds == {"todo"}):
        status = _status(text) or ("open" if editing else None)
        if status:
            result["status"] = status
        if tool == MEMOS and ("start_date" in result or "end_date" in result):
            if re.search(r"创建|新建|新增|添加|记录于", text):
                result["date_field"] = "created"
            elif editing or re.search(r"截止(?!到)|到期|(?:应当|应该|必须|需要|需|应)完成|要做的?待办|要办的?待办|(?:今天|明天|后天)还?有(?:什么|哪些)待办", text):
                result["date_field"] = "due"
                if not status and re.search(r"还有|要做的?待办|要办的?待办", text):
                    result["status"] = "open"
            elif status == "done":
                result["date_field"] = "completed"
    if result and tool == MEMOS and len(kinds) == 1:
        result["kind"] = kinds.pop()
    return result
