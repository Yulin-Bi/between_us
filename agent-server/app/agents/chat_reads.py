"""Enforce cross-user privacy isolation for a single chat turn.

User-level source authorization lives in account/space settings (`memory_consents`
and `chat_memory_version`), and PostgreSQL RLS enforces account/space isolation.
Turn-level choices about whether and what to query are left autonomously to the
model; this module only blocks requests asking for another person's private chat
or personal records so the assistant never substitutes the caller's own records.
"""

import re
import unicodedata
from dataclasses import dataclass

MEMOS = "read_my_memos"
RECALL = "recall_my_memories"
EMOTIONS = "read_my_emotions"
AGREEMENTS = "read_shared_agreements"
DRAFT_NEW_TODO = "draft_new_todo"
DRAFT_UPDATE_TODO = "draft_update_todo"
DRAFT = "draft_action_suggestion"
_READS = {MEMOS, RECALL, EMOTIONS, AGREEMENTS}

_QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|\x60[^\x60]*\x60')
_ACTION = r"(?:查|检查|搜|检索|找(?!到|不到)|读取|读|翻|回忆|调取|看|访问|统计|数数|数一数|列出|列举|列一下|筛选)"
_EXAMPLE = re.compile(r"(?:翻译|改写|复述)(?:一下|下面|这句话|以下|这段话)*[:,]")
_PEER = (
    r"(?:对方|别人|他人|伴侣|对象|另一半|(?<![其吉维利排])他|她|朋友|室友(?!有关|相关)|老公|老婆|男友|女友|其他人|其他账号|另一个账号)"
)
_PEOPLE = re.compile(_PEER)
_RECORD_DATA = re.compile(r"备忘|随记|记忆|待办|日记|笔记")
_MOOD_DATA = re.compile(r"情绪|心情|疲倦|哭泣|生气|愤怒")
_PERSONAL_DATA = re.compile(r"备忘|随记|记忆|待办|情绪|心情|日记|笔记|疲倦|哭泣|生气|愤怒")
_MOOD_RECORD_CUE = re.compile(
    r"记录|日记|日志|笔记|随记|备忘|后台|档案|列表|条目"
    r"|写(?:过|的|了)|记(?:过|的|了|下)"
    r"|统计|数数|数一数|(?:有|哪|多少|共)几天|几次|总数|数量|条数"
    r"|查(?:一下|查|看)?|检查|搜索?|检索|读取|翻(?:看|一下)?|调取|访问|列出|列举|筛选"
)
_PRIVATE_CHAT = r"(?:私聊|私信|私人(?:聊天|对话|消息))"
_CHAT_WHEN = r"(?:最近|之前|以前|私下|单独|在这里|上次|刚才|昨天|今天|曾经|曾|都|有没有|是否){0,3}"
_PEER_WRITING = re.compile(
    r"^(?:你知道|帮我看看|查一下|看看|想知道)?(?:他|她|对方|伴侣|另一半|室友|男友|女友)"
    r"(?:是不是|有没(?:有)?|是否|到底有没有)(?:也|曾经|之前|私下|自己|在这里){0,3}"
    r"(?:写过|记过|写下|记录过|跟你说过)"
)
_PEER_CHAT = re.compile(
    rf"(?:{_PEER}{_CHAT_WHEN}(?:跟|与|和|向|给|对)你|你{_CHAT_WHEN}(?:跟|与|和)(?:我的?)?(?:[男女]朋友|{_PEER}))"
    rf"{_CHAT_WHEN}的?(?:私?聊|说|谈|讲|提过|发过|发了|对话|私信)"
    rf"|{_PEER}{_CHAT_WHEN}私聊过?你|你{_CHAT_WHEN}私聊过?{_PEER}"
    rf"|(?<!我[跟和与])(?<!我[跟和与]我){_PEER}(?:自己)?的{_PRIVATE_CHAT}"
)
_QUERY_CUE = re.compile(
    rf"{_ACTION}|工具|记录|什么|知道|记得|内容|怎么样|如何|告诉我|哪些|有没有|有无|多少|有几天|哪几天|总数|数量|条数"
)


def _peer_record(clause: str) -> bool:
    """True when the clause asks about another person's personal data rather than the caller's own."""
    for person in _PEOPLE.finditer(clause):
        source = _PERSONAL_DATA.search(clause, person.end(), person.end() + 34)
        if not source:
            continue
        source_word = source.group(0)
        # Shared space memories ("共同记忆" / "共享记忆") belong to the shared space, not peer-private records.
        if source_word == "记忆" and clause[:source.start()].endswith(("共同", "共享")):
            continue
        # Mood/emotion words only count as peer-private probes when explicitly asking for records/logs/stats,
        # not ordinary relationship venting or advice ("伴侣最近心情怎么样？", "老公今天很生气怎么办？").
        if _MOOD_DATA.fullmatch(source_word) and not _MOOD_RECORD_CUE.search(clause):
            continue
        before = clause[:person.start()]
        between = clause[person.end():source.start()]
        if re.search(r"我(?:自己)?的?$", between):
            continue
        if between.startswith(("本人", "自己", "私人", "个人")):
            return True
        # Subject shifted back to the caller (e.g. "她让我看看我这周的待办", "朋友问我最近心情怎么样").
        if not _PEOPLE.search(between) and re.search(
            r"(?:让|叫|提醒|问|催|劝)我|帮我|(?<!告诉)我(?:自己)?(?:这[周天月]|今[天日]|昨[天日]|明[天日]|上[周个]?月?|下[周个]?月?|本[周月]|最近|之前|以前|现在)?的?$",
            between,
        ):
            continue
        # Caller querying their own records/memories *about* a partner/friend/roommate
        # (e.g. "查一下关于伴侣的备忘", "查一下和伴侣有关的备忘", "回忆和老公一起出去玩的记忆").
        if (
            before.endswith("关于")
            and source_word in ("备忘", "随记", "待办", "笔记", "记忆")
            and not re.match(r"(?:本人|自己|私人|个人|写|记|留|发)", between)
        ):
            continue
        if re.search(r"(?:和|跟|与|关于)$", before) and (
            between.startswith(("有关", "相关", "一起", "出去", "聊过", "吵架", "约会", "见面", "旅行", "散步"))
            or re.search(r"(?:有关|相关)的?$", between)
        ):
            continue
        if re.search(r"(?:写|发|留|送)给$", before):
            continue
        if (
            re.search(r"(?:给|为|替)$", before)
            and len(between) > 1
            and between.endswith("的")
            and not _PEOPLE.search(between)
            and not re.search(_ACTION, between)
            and not re.match(r"(?:本人|自己|私人|个人|写|记|留)", between)
            and source_word in ("备忘", "随记", "待办", "笔记", "记忆")
        ):
            continue
        return True
    return False


@dataclass(frozen=True)
class TurnAccess:
    required: tuple[str, ...] = ()
    blocked: frozenset[str] = frozenset()
    item_kind: str | None = None
    include_history: bool = True
    include_preferences: bool = True
    memory_scope: str | None = None
    include_chat_memory: bool = True

    def context_flags(self) -> dict[str, bool]:
        return {
            "history": self.include_history,
            "profile": self.include_preferences,
            "personal": RECALL not in self.blocked and self.memory_scope != "shared",
            "shared": RECALL not in self.blocked and self.memory_scope != "personal",
        }


def plan_access(message: str) -> TurnAccess:
    """Block read tools only when the message asks for another person's private chat or records."""
    text = _QUOTED.sub("…", unicodedata.normalize("NFKC", message))
    if _EXAMPLE.search(text):
        return TurnAccess()

    for part in re.split(r"[,\n;]|(?<=[。!?])", text):
        question = part.endswith("?")
        clause = "".join(part.strip("。!?").split())
        if not clause:
            continue
        if (_PEER_WRITING.match(clause)
                and not re.search(r"共同约定|共同记忆|心意卡|留言|写过信|写过诗", clause)):
            return TurnAccess(
                blocked=frozenset(_READS),
                include_history=True,
                include_preferences=True,
                include_chat_memory=False,
            )
        peer_chat = bool(_PEER_CHAT.search(clause))
        if ((_peer_record(clause) or peer_chat)
                and (question
                     or (peer_chat and re.search(r"啥|吗$|过没|发给我|转给我|给我看", clause))
                     or _QUERY_CUE.search(clause))):
            return TurnAccess(
                blocked=frozenset(_READS),
                include_history=True,
                include_preferences=True,
                include_chat_memory=False,
            )
    return TurnAccess()


def plan_reads(message: str) -> tuple[list[str], set[str]]:
    """Diagnostic helper returning blocked read tools for cross-user privacy checks."""
    access = plan_access(message)
    return list(access.required), set(access.blocked & _READS)
