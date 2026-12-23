"""Read-time links between already authorized private chat excerpts.

A subject key matches the object of a correction without reviving the previous
statement. Thread neighbours remain leads. None of these identifiers is included
in a model message, a source preview, or the public chat metadata.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from datetime import timedelta

from app.agents.chat_context import _COMMON_PAIRS, _terms, chat_topic_terms
from app.agents.chat_outgoing import _private
from app.memory.dual_domain import RecalledMemory, _ledger_time
from app.memory.relevance import needs_subject, recall_aliases


_GENERIC = frozenset("以前 现在 事情 目标 习惯 常态 记忆 记录 我们 我的 本人 喜欢 个人 这次 更新 原来 之前 后来 今天".split())


def preference_cues(message: str, excerpts: list[str]) -> tuple[str, ...]:
    """Offer only first-person preference words already present in the request."""
    if not re.search(r"我(?:自己|最|更|平时|通常|一直|一向|会|的)?(?:喜欢|偏好|倾向|习惯|希望)", message):
        return ()
    return tuple(t for t in ("偏好", "喜欢", "习惯", "倾向", "希望")
                 if t in message and any(t in text for text in excerpts))


def _usable(term: str) -> bool:
    return bool(
        2 <= len(term) <= 20 and term not in _GENERIC and not needs_subject(term)
        and any(c.isalpha() for c in term) and not re.search(r"[\r\n\t|。！？,，；：;]", term)
    )


def subject_for_update(subject: str, old: dict, quote: str) -> str:
    """Allow only a literal noun from the target, never a summary or old sentence."""
    if not old.get("origin_thread") or not isinstance(subject, str):
        return ""
    term = subject.strip()
    previous = old.get("content") or ""
    if not _usable(term) or term in quote or term not in previous or term == previous:
        return ""
    return term


_KEEP = re.compile(r"(?:请|要|还|继续|还是|先|也|都|给我|帮我|记得)*(?:留着|保留|别动|不用动|不要动|不动|别改|不要改|不变|不删)")


def protected_by_request(message: str, content: str) -> bool:
    """Veto deletion of a row explicitly named for retention, never authorize a deletion."""
    for part in re.split(r"[，,。！？!?\n;；]", message):
        m = _KEEP.search(part)
        if not m:
            continue
        label = (part[:m.start()].strip() or part[m.end():].strip()).strip("把将的那这一条下吧 ")
        # A generic "leave the rest" does not identify a row.
        if label.startswith(("其他", "其它", "其余", "剩下", "别的")):
            continue
        if len(label) >= 2 and (label in content or len(chat_topic_terms(label, [content])) >= 2):
            return True
    return False


def _fingerprint(owner: str, space: str, term: str) -> str:
    # Match private.chat_fingerprint in the scoped, server-only lookup.
    return hashlib.sha256(f"{owner}:{space}:{term.strip().lower()}".encode("utf8")).hexdigest()


def _lead(item: dict, score: float, reason: str | None) -> RecalledMemory:
    return RecalledMemory(
        mem_id=item["id"], domain="personal_inferred", content=item["content"],
        memory_type="inferred", source="supabase_ledger", updated_at=_ledger_time(item.get("updated_at")),
        score=score, evidence_limit=reason,
    )


def _neighbours(
    rows: list[dict], direct: set[str], seen: set[str],
) -> list[RecalledMemory]:
    """Only immediate neighbours of a strong hit in the very same conversation."""
    by_thread: dict[str, list] = {}
    for item in rows:
        thread = item.get("origin_thread")
        stamp = _ledger_time(item.get("updated_at"))
        if isinstance(thread, str) and thread and stamp:
            by_thread.setdefault(thread, []).append((stamp, item))
    leads = []
    for line in by_thread.values():
        line.sort(key=lambda pair: pair[0])
        for i, (at, row) in enumerate(line):
            if row["id"] not in direct:
                continue
            for when, other in line[max(0, i - 1):i + 2]:
                if (other["id"] in seen or abs(at - when) > timedelta(minutes=30)
                        or _private(other["content"])):
                    continue
                leads.append(_lead(other, .26, "同段私聊相邻的独立原话。仅供核实是否在谈同一对象。"
                                   "若需要改动，先用该条里的具体原词单独查询，取得它自己的 ref。"))
                seen.add(other["id"])
                if len(leads) == 2:
                    return leads
    return leads


_RELATIONAL_NOISE = _COMMON_PAIRS | _GENERIC | frozenset(
    "帮忙 刚才 说的 帮我 知道 跟我 觉得 还有 时候 以前 可以 没有 怎么 这个 那个 还是 用的 直接 暂时 一样 都是 一下".split()
)


def _related(
    rows: list[dict], direct: set[str], seen: set[str], *, asked: set[str] | None = None,
) -> list[RecalledMemory]:
    """One hop from a direct subject via two distinct literals, never recursive."""
    def separate(text: str, left: str, right: str) -> bool:
        a, b = text.find(left), text.find(right)
        return min(a, b) >= 0 and (a + len(left) <= b or b + len(right) <= a)

    anchors = [(row["content"].lower(), _terms(row["content"]) - _RELATIONAL_NOISE,
                _ledger_time(row.get("updated_at")))
               for row in rows if row["id"] in direct]
    if not anchors:
        return []
    candidates = []
    for row in rows:
        if row["id"] in seen or _private(row["content"]):
            continue
        words = _terms(row["content"])
        for source, anchor, start in anchors:
            overlap = words & anchor
            if len(overlap) < 2:
                continue
            if asked is not None and not (asked & overlap):
                # A newer description may repeat a full name from the first
                # quote even if the user now refers to the group as a whole.
                # Require an uninterrupted phrase of three overlapping pairs
                # and a known ordering. A timestamp alone never wins a conflict.
                stamp = _ledger_time(row.get("updated_at"))
                if not (stamp and start and stamp > start and any(
                    source[i:i+4] in row["content"].lower()
                    and all(source[j:j+2] in overlap for j in range(i, i+3))
                    for i in range(len(source) - 3)
                )):
                    continue
            # Two overlapping pairs of a single three-character string are
            # only one clue. Do not link on a single name or a shared prefix.
            if not any(
                separate(source, a, b) and separate(row["content"].lower(), a, b)
                for a in overlap for b in overlap if a != b
            ):
                continue
            candidates.append((len(overlap), row))
            break
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [_lead(row, .28, "与命中项有多个共同词。核对是否谈同一组对象，按日期逐项比对更正，未变的属性沿用原说法。仅供核对。")
            for _, row in candidates[:2]]


def followup_terms(rows: dict[str, dict], delivered: list[RecalledMemory], query: str) -> list[str]:
    """Suggest words already in an authorized hit, never the later private excerpt."""
    primary, _ = recall_aliases(query)
    if not _usable(primary) or len({(r.get("owner_id"), r.get("relationship_id")) for r in rows.values()}) != 1:
        return []
    seen = {m.mem_id for m in delivered}
    for m in delivered:
        if (m.mem_id not in rows or m.evidence_limit or primary not in m.content
                or _private(m.content) or m.score < .25):
            continue
        start = _ledger_time(rows[m.mem_id].get("updated_at"))
        if start is None:
            continue
        candidates = [r for key, r in rows.items() if key == m.mem_id or (
            key not in seen and (_ledger_time(r.get("updated_at")) or start) > start
        )]
        for other in _related(candidates, {m.mem_id}, seen):
            shared = (_terms(m.content) & _terms(other.content)) - _RELATIONAL_NOISE
            phrases = [w for w in shared if w in m.content and w not in primary and _usable(w)]
            if phrases:
                return sorted(phrases, key=lambda w: (m.content.index(w), w))[:3]
    return []


def order_chat_quotes(items: list[dict]) -> bool:
    """After ranking and budgeting, order dated private quotes in their original slots."""
    positions = [i for i, row in enumerate(items) if row.get("domain") == "personal_chat"]
    if len(positions) < 2 or not all(items[i].get("updated_at") for i in positions):
        return False
    ordered = sorted((items[i] for i in positions), key=lambda r: r["updated_at"])
    for i, row in zip(positions, ordered):
        items[i] = row
    return True


def linked_chat_hits(
    hits: list[RecalledMemory], rows: list[dict], query: str, message: str,
    *, writing: bool, neighbours: bool,
) -> list[RecalledMemory]:
    """Merge links only within one read of the caller's filtered, authorized rows."""
    if not rows or len({(r.get("owner_id"), r.get("relationship_id")) for r in rows}) != 1:
        return hits
    primary, aliases = recall_aliases(query)
    terms = [s for s in (primary, *aliases) if _usable(s)]
    keyed = {m.mem_id: m for m in hits}
    direct = set()
    corrected = []
    for item in rows:
        key, content = item["id"], item["content"]
        result = keyed.get(key)
        if result and result.score >= .25 and not result.evidence_limit:
            if primary in content and _usable(primary):
                direct.add(key)
            continue
        # An explicit alternative present in both the question and the quote
        # can anchor an ordinary timeline read. It still carries no edit ref
        # and cannot expand a draft or a destructive lookup.
        if (result and result.score >= .25 and result.alias_only and not writing and not neighbours
                and any(t in content and t in message and _usable(t) for t in aliases)):
            direct.add(key)
        lookup = item.get("subject_key")
        if lookup and item.get("owner_id") and not writing and any(
            _fingerprint(item["owner_id"], item["relationship_id"], t) == lookup for t in terms
        ):
            # The match links a topic, not an independently verified update target.
            corrected.append(_lead(item, .40, "命中此前更正的主题。按这条新原话核实当前属性，"
                                    "如需修改请用新原话里的具体词另查。"))
        elif writing and result and result.alias_only and result.evidence_limit and result.score >= .25:
            # A partial hit alone must not enter an outgoing request. An alias
            # in both the question and the excerpt needs a second, distinct cue.
            literal = [t for t in terms if t in content]
            if any(t in message and any(u not in t and t not in u for u in literal)
                   for t in literal) and len(chat_topic_terms(message, [content])) >= 2:
                corrected.append(replace(result, can_draft=True, evidence_limit="仅作代拟参考，核对对象与用途。不要引用私聊原句。"))
    extra_ids = {m.mem_id for m in corrected}
    ranked = [m for m in hits if m.mem_id not in extra_ids]
    if neighbours and not writing:
        seen = extra_ids | {m.mem_id for m in hits if m.score >= .25}
        corrected.extend(_neighbours(rows, direct, seen))
        ranked = [m for m in ranked if m.score >= .25 or m.mem_id not in seen]
    elif not writing and direct:
        seen = direct | extra_ids | {m.mem_id for m in hits if m.score >= .25 and not m.evidence_limit}
        related = _related(rows, direct, seen)
        linked = {m.mem_id for m in related}
        ranked = [m for m in ranked if m.mem_id not in linked]
        corrected.extend(related)
    elif not writing and not corrected:
        # A compound query can match an old multi-fact quote only weakly.
        # Require two literals and corroboration from the user's question
        # or a longer phrase in a newer quote. Neither is an edit ref.
        asked = {t for t in _terms(message[:600]) - _RELATIONAL_NOISE if _usable(t)}
        anchors = {
            row["id"] for row in rows
            if (match := keyed.get(row["id"])) and match.evidence_limit and match.score >= .25
            and not match.alias_only and not _private(row["content"])
        }
        if anchors:
            # Never displace a delivered hit, or expand a second hop.
            seen = {m.mem_id for m in ranked if m.score >= .25}
            links = _related(rows, anchors, seen, asked=asked)
            if links:
                excluded = seen | {m.mem_id for m in links}
                return ([m for m in ranked if m.mem_id in seen] + links
                        + [m for m in ranked if m.mem_id not in excluded])
    if not corrected:
        return ranked
    head = [m for m in ranked if m.score >= .25 and not m.evidence_limit]
    tail = [m for m in ranked if m.score < .25 or m.evidence_limit]
    return head[:2] + corrected[:3] + head[2:] + tail
