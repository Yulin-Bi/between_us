"""Qualify chat quotes at read time. A deadline changes applicability, never permission."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta

from app.agents.chat_context import _COMMON_PAIRS, _terms
from app.agents.chat_filters import _STAMP, _arabic, _dates, _period, _shift
from app.agents.chat_outgoing import _private
from app.agents.chat_search import BEIJING
from app.memory.dual_domain import RecalledMemory, _ledger_time

_UNDECIDED = re.compile(r"还没(?:决定|确定)|还不确定|尚未(?:决定|确定)")
_ONCE = re.compile(r"例外|(?:仅|就|只)(?:限|有)?这(?:一)?(?:次|回|天)")
_TEMP = re.compile(r"临时|暂时(?!别|不要|保密|不想让)|暂且")
_RECURRENCE = re.compile(r"(?:每次|每逢|如果|只要)[^，,。！!？?]{0,16}临时")
_ROUTINE = re.compile(r"平常|平时|通常|一般|一向|习惯|固定|每(?:次|天|晚|周|月|年)|总是|一直|经常")
_SHORT = re.compile(r"(?:今明[两2]天|今[天晚]|明[天晚]|(?:本|这|下)(?:周|星期|个月|月)|这[一两二三四五六七八九十几\d]+天)(?!起|开始|以后)")
_ASK = re.compile(r"(?:^|[，,。！!；;：:\n]|请|帮我|替我|给我|你)(?:记住|记下|记着|记牢|记一下|保存)")
_RESTORE = re.compile(r"(?:恢复|改回|回到|照|按)(?:了|到)?(?:原来|之前|以前|往常|正常|原先|原定|常态|原样|老样子)|已(?:经)?(?:取消|结束|恢复)")
_CONDITION = re.compile(r"期间|为止|直至|直到|(?:结束|完成|恢复|回来|回去|到期|复工|出院|离开|回家|回国|到岗)(?:之|以)?前|之前[，,。]|这阵子|这段时间")
_LIMIT = re.compile(r"截至|截止|到期|只到|仅到|(?:到|至)(?:月底|月末|周末|年底)")
_NUMBER = r"[\d零〇一二两三四五六七八九十]{1,4}"
_DURATION = re.compile(
    rf"(?:接下来|未来|为期|这|(?:今天|明天|后天)(?:起|开始)[^每。！？;\n]{{0,12}}?)的?"
    rf"({_NUMBER})(天|个?星期|周|个月)"
)
_DIGITS = re.compile(rf"{_NUMBER}(?=年|月|个|天|日|号|周|星期)")
_RANGE = re.compile(r"[到至~—-]")
_SNIP = "请连同适用时间、条件或恢复安排一起摘取完整原话。"
_BRIEF = "短期例外或未定想法不覆盖常态。另有明确常态时可只摘取那段完整原话。"


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _DIGITS.sub(_arabic, text)
    return re.sub(r"(?:起|开始)(?=[至到])", "", text)


# A time of discovery is distinct from the period in which a fact applies.
_DISCOVERY = re.compile(r"(?:今天|这周|本周)(?:刚|才|终于|刚才|刚刚)*(?:核实|确认|发现|查明|知道|得知|弄清|核对|搞清|想起)")
_UNTIL = re.compile(r"(?:截至|截止到?|直到|到|至)(?P<date>(?:\d{4}年)?\d{1,2}月\d{1,2}[日号])(?P<exclusive>之前|以前|前)?")


def _short(text: str) -> bool:
    text = _DISCOVERY.sub("", text)
    return any(_SHORT.search(part) and not re.search(r"从今|今后|以后|长期|不再|开始", part)
               for part in re.split(r"[。；;！!？?\n]", text))


def _calendar(text: str) -> bool:
    dates = list(_STAMP.finditer(text))
    return bool(_UNTIL.search(text) or _LIMIT.search(text) or _DURATION.search(text) or (
        len(dates) == 2 and _RANGE.fullmatch(text[dates[0].end():dates[1].start()])
    ) or (dates and (
        text[:dates[0].start()].endswith(("到", "至"))
        or re.match(r"(?:之前|以前|为止|[至到~-]\d{1,2}[号日])", text[dates[0].end():])
    )))


def _possible_event_time(text: str) -> str:
    """A single current period can date an event. It proves no lasting change."""
    if (_calendar(text) or _CONDITION.search(text) or _ONCE.search(text)
            or _TEMP.search(text) or _UNDECIDED.search(text)):
        return ""
    matches = list(_SHORT.finditer(text))
    if len(matches) != 1:
        return ""
    when = matches[0]
    if not when[0].startswith(("今天", "今晚", "这", "本")):
        return ""
    if re.search(r"[只仅限到至]\s*$", text[:when.start()]):
        return ""
    dates = list(_STAMP.finditer(text))
    if when[0] == "今晚" and not dates:
        return when[0]
    if len(dates) == 1 and dates[0].start() == when.start():
        return dates[0][0]
    return ""


def validate_timing(message: str, quote: str, op: str, *, event_time: str = "") -> str:
    """An exception may coexist with the usual arrangement, never overwrite it."""
    if op == "forget":
        return ""
    before, _, after = message.partition(quote)
    if _UNDECIDED.search(quote) or _ONCE.search(quote):
        return _BRIEF
    if before or after:
        rest = _plain(before + "。" + after)
        # A condition in an adjacent sentence can be just as material as an
        # inline qualifier. Keep separately stated regular habits extractable.
        if _calendar(rest) or _CONDITION.search(rest) or _RESTORE.search(after):
            return _SNIP
    text = _plain(quote)
    # The model may identify a reporting time on a complete, additive quote.
    # Never strip that date, override a limit or pass the interpretation to SQL.
    if event_time:
        if (op != "remember" or message.strip() != quote or not isinstance(event_time, str)
                or event_time not in quote or _possible_event_time(text) != event_time):
            return "event_time 仅用于另记完整原话中的单个发生时点，不能替换旧项或省略期限。"
        return ""
    recurring = _RECURRENCE.search(text) and _ROUTINE.search(text)
    bounded = _calendar(text) or _CONDITION.search(text)
    if _TEMP.search(text) and not recurring and not bounded and not (
        _ASK.search(message) and re.search(r"(?:这|本|下)(?:个?月|周|星期)", text)
    ):
        return _BRIEF
    if _short(text) and not _UNTIL.search(text):
        if not _ASK.search(message) and (not bounded or re.search(r"这\d+天|今明2天", text)):
            if when := _possible_event_time(_plain(message)):
                return (f"若「{when}」仅说明已定变化发生的时间，可用 remember(whole=true, event_time='{when}') "
                        "另记整段。若只在这段时间适用或尚未定下，不要这样保存。")
            return _BRIEF
        bounded = True
    if bounded and op in {"update", "update_memory"}:
        return "限时或有结束条件的安排不能替换原常态。需要跨会话参考时，可另记完整条件。"
    return ""


def _bounds(text: str, anchor: date) -> tuple[date | None, date | None]:
    if "今明2天" in text:
        return anchor, anchor + timedelta(days=1)
    end_at = _UNTIL.search(text)
    if end_at:
        # An introductory date can precede the actual deadline. Never treat it
        # as the end of a multi-clause arrangement.
        dates = list(_STAMP.finditer(text[:end_at.start()]))
        start = None
        if dates and text[dates[-1].end():end_at.start()] in {"", "起", "开始"}:
            start, _ = _period(dates[-1][0], anchor)
        raw = end_at["date"]
        end = _period(raw, start or anchor)[1]
        if "年" not in raw and end < (start or anchor) and (start or anchor).month == 12 and end.month == 1:
            if not start and not re.search(r"将|接下来|未来|只到|仅到|一直到", text[:end_at.start("date")]):
                return None, None
            end = end.replace(year=end.year + 1)
        end -= timedelta(days=int(bool(end_at["exclusive"])))
        if start and end < start:
            return None, None
        return start, end
    when = _STAMP.search(text)
    span = _DURATION.search(text)
    if span and span[1].isdigit() and (n := int(span[1])):
        start = anchor
        if when:
            if when.start() > span.start() or not text[when.end():].startswith(("起", "开始")):
                return None, None
            start, _ = _period(when[0], anchor)
        if span[2] == "个月":
            following = _shift(start, n)
            return start, following - timedelta(days=int(following.day == start.day))
        return start, start + timedelta(days=n * (1 if span[2] == "天" else 7) - 1)
    if when is None:
        if limit := re.search(r"(?:到|至)(月底|月末|周末|年底)", text):
            field = {"周末": "本周", "年底": "今年"}.get(limit[1], "本月")
            return None, _period(field, anchor)[1]
        return None, None
    if text[when.end():].startswith(("起", "开始", "以后", "以来", "初", "中旬", "上旬", "下旬")):
        return None, None
    # Without a year, a January deadline stated in December may refer either
    # to the past or the coming year. Resolve only a clearly prospective limit.
    if anchor.month == 12 and re.match(r"0?1月", when[0]):
        if not re.search(r"将|接下来|未来|只到|仅到|一直到", text[:when.start()]):
            return None, None
        anchor = anchor.replace(year=anchor.year + 1)
    fields = _dates(text, anchor)
    if "end_date" not in fields:
        return None, None
    end = date.fromisoformat(fields["end_date"])
    if "start_date" not in fields or text[:when.start()].endswith(("到", "至")):
        return None, end
    return date.fromisoformat(fields["start_date"]), end


def validity_hint(content: str, updated_at: datetime | None, today: date) -> str:
    """Annotate a recalled chat excerpt, including historical or future periods."""
    text = _plain(content)
    timed = _calendar(text)
    if _RECURRENCE.search(text) and _ROUTINE.search(text) and not timed:
        return ""
    conditional = _CONDITION.search(text)
    if _RESTORE.search(text) and not timed and not conditional:
        return "提到恢复或取消。核对对象和生效时间，生效后按常态，尚未生效不能提前切换。"
    if not (timed or conditional or _short(text) or _TEMP.search(text) or _ONCE.search(text)):
        return ""
    # Only resolve relative periods from this excerpt's own timestamp.
    stamp = _ledger_time(updated_at)
    # Re-evaluate verbatim evidence on every read. The model's tool argument
    # is never evidence of a continuing state or permission to extend a plan.
    when = _possible_event_time(text)
    if stamp is not None and (timed or not conditional):
        try:
            start, end = _bounds(text, stamp.astimezone(BEIJING).date())
        except (ValueError, OverflowError):
            start, end = None, None
        if end:
            period = (f"{start} 至 " if start else "截至 ") + end.isoformat()
            if when:
                timing = "这段时间已过。" if today > end else ""
                return (f"「{when}」指 {period}。{timing}区分发生时间和适用期限。"
                        "限时安排到期失效。若是已发生的变更，核对后续状态，不能仅凭日期判断失效或长期适用。")
            if today > end:
                return f"{period}。已过期，仅供核对历史，不能当作现在的安排。"
            if start and today < start:
                return f"{period}。尚未开始，不能提前替换常态。"
            return f"{period}。按用户所问日期及条件判断，期满后仍按常态。"
    if conditional:
        return "附条件安排。核对同一对象的后续原话和本轮进展。条件结束后恢复常态，已说明结束就不必再问。状况不明先确认。"
    if when:
        return "区分发生时间和适用期限。仅限该时段的安排到期失效，期限不明确时不能推断现在仍适用。"
    return "仅限原话中的时段。期限不明确，不能推断现在仍然适用。"


def timing_leads(message: str, candidates: list[dict], hits: list[RecalledMemory], today: date) -> list[RecalledMemory]:
    """Supplement an authorized lookup with read-only evidence about the same circumstances.

    The caller supplies only eligible chat rows from this turn, after checking
    owner, space, grant, read scope and outgoing-message privacy.
    """
    asked = _terms(message[:600]) - _COMMON_PAIRS
    if not asked:
        return []
    scopes = {(row.get("owner_id"), row.get("relationship_id")) for row in candidates}
    if len(scopes) != 1 or not next(iter(scopes))[0]:
        return []
    ids = {row.get("id") for row in candidates}
    found = {hit.mem_id for hit in hits if hit.score >= 0.25}
    primary = set()
    for hit in hits:
        if hit.mem_id in ids and hit.score >= 0.25 and not hit.evidence_limit:
            primary.update(_terms(hit.content) - _COMMON_PAIRS)
    leads = []
    for row in candidates:
        text = row.get("content")
        if (not row.get("id") or row["id"] in found or row.get("field") != "chat"
                or row.get("scope_type") != "personal" or not isinstance(text, str)):
            continue
        terms = _terms(text) - _COMMON_PAIRS
        shared = terms & asked
        if len(shared) < 2 or (len(shared) < 3 and not terms & primary) or _private(text):
            continue
        stamp = _ledger_time(row.get("updated_at"))
        if not validity_hint(text, stamp, today):
            continue
        found.add(row["id"])
        leads.append((len(shared), RecalledMemory(
            mem_id=row["id"], domain="personal_inferred", content=text, score=0.25,
            updated_at=stamp, evidence_limit="时间条件的关联线索。核对是否是同一对象和安排，不可用于修改或删除。",
        )))
    return [item for _, item in sorted(leads, key=lambda pair: pair[0], reverse=True)[:2]]
