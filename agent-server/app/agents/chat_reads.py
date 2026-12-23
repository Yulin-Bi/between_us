"""Narrow a single turn's tools and prior context from the user's own message."""

import re
import unicodedata
from dataclasses import dataclass

MEMOS = "read_my_memos"
RECALL = "recall_my_memories"
EMOTIONS = "read_my_emotions"
AGREEMENTS = "read_shared_agreements"
DRAFT = "draft_action_suggestion"
TODO = "manage_todo"
_READS = {MEMOS, RECALL, EMOTIONS, AGREEMENTS}
_TOOLS = _READS | {DRAFT, TODO}

# Memo and todo share a tool. Keep them distinct until exclusions are resolved.
_ITEM_KINDS = {"memo", "todo"}
_SOURCE = re.compile(
    rf"(?P<memo>备忘(?:录)?|随记|笔记)|(?P<todo>待办(?:事项)?)|(?P<{RECALL}>(?:长期|个人|历史)?记忆(?!力)|回忆工具|长期画像)"
    rf"|(?P<{EMOTIONS}>情绪|心情|心绪)|(?P<{AGREEMENTS}>(?:小|共同|共享)?约定)"
)
_QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|\x60[^\x60]*\x60')
_ACTION = r"(?:查|检查|搜|检索|找(?!到|不到)|读取|读|翻|回忆|调取|看|访问|统计|数数|数一数|列出|列举|列一下|筛选)"
_REQUEST = re.compile(
    r"^(?:(?:麻烦|请|帮我|帮忙|替我|给我|你能不能|能不能|可不可以|可以|能否|能|你|"
    r"我想让你|我想|我要|现在|这次|本次|这回|先|只|仅|再|也|并|然后|顺便|分别|重新|直接|务必|去|用|使用|调用|从|在|把)){0,8}"
    rf"(?:{_ACTION}|参考|结合|对照|比对|核对|汇总|(?:我的|个人|长期|最近|最新|备忘|记忆|工具).{{0,12}}?{_ACTION})"
)
_NEGATIVE = r"(?:(?<!分)别|不要|不用|不必|无需|请勿|禁止|不允许|不可以|不许|不准|拒绝|(?<!能)不能|不希望|不愿意|不同意|不想|不需要|没让|没有让|不)"
_REFUSAL = rf"{_NEGATIVE}(?:让|你|再|去|帮我|用|直接|主动|随便|自己|任何|擅自){{0,5}}"
_PRIVATE_CHAT = r"(?:私聊|私信|私人(?:聊天|对话|消息))"
_CHAT_DENY = re.compile(rf"{_REFUSAL}(?:用|引用|提取|调阅|借用|调出)")
_DENY = re.compile(
    rf"{_REFUSAL}(?:{_ACTION}|参考|依据|结合|对照|比对|核对|汇总|调用|调工具|使用|碰|动用|"
    r"用(?:任何|我的?|个人|长期|相关|过往|之前的?|最近的?|共同|共享|空间)*(?:工具|记录|备忘|随记|笔记|待办|记忆|历史|情绪|心情|约定|偏好|画像|资料|聊天|对话|近况))"
)
# The source can precede the action, as in "别从记忆中找" or "不要拿备忘作依据".
# Limit these everyday prepositions to clauses that actually mention a source.
_INDIRECT_DENY = re.compile(
    rf"{_REFUSAL}(?:从|拿|把|根据|依照|基于|通过|借助|凭|以(?!前|往|后)"
    # Bare 不在 can describe the speaker's location (我不在家时有哪些待办).
    r"|(?<!不)在(?!意|乎)|在(?=.{0,32}[里中内]))"
)
# "翻下随记就好" limits the source even if the model omits the kind.
# Require the suffix right after the source, not a requested result format.
_SOURCE_ONLY_END = re.compile(r"^(?:记录|里的记录)?就(?:行|好|可以|够)(?:了|啦|吧)?$")
_PEER_WRITING = re.compile(
    r"^(?:你知道|帮我看看|查一下|看看|想知道)?(?:他|她|对方|伴侣|另一半|室友|男友|女友)"
    r"(?:是不是|有没(?:有)?|是否|到底有没有)(?:也|曾经|之前|私下|自己|在这里){0,3}"
    r"(?:写过|记过|写下|记录过|跟你说过)"
)
_ONLY = re.compile(rf"(?:只|仅)(?:想|能|允许|需要|要|帮我)?(?:{_ACTION}|参考|根据|使用|用|依据|结合|调用|基于|从)")
_THIS_MESSAGE = re.compile(
    r"(?:只|仅)(?:能|想|需|需要|允许)?(?:根据|用|读|参考|看|基于|依据|考虑|针对|使用|限于?|按|依照|凭)?"
    r"(?:我(?:的|发的|说的)?)?(?:刚才|刚发的|刚说的)?"
    r"(?:本条|这(?:一?[条句]|段(?:话|内容|文字))|(?:当前|本次|本轮)(?:这条|的)?(?:消息|信息|输入|问题|内容)"
    r"|(?:现在|刚才?|刚刚)(?:发|说|写)的(?:消息|内容|文字))"
    r"(?!备忘|待办|约定|情绪|心情|记忆)"
)
_HISTORY = re.compile(
    rf"{_PRIVATE_CHAT}|历史(?!记忆)|上下文|(?:聊天|对话)记录|(?:过去|以前|之前|过往)的?(?:聊天|对话|消息|内容|记录)"
    r"|(?:你[跟和与]我|我[跟和与]你|我们)的?(?:聊天|对话)"
)
_ALL_TOOLS = re.compile(rf"{_NEGATIVE}(?:你|再|去|帮我|主动)*(?:调用|使用|用|调|借助)(?:你的|任何|所有|的){{0,3}}工具|工具都?{_NEGATIVE}(?:调用|用)")
_ONLY_THREAD = re.compile(r"(?:只|仅)(?:用|参考|根据|看|基于|依据)(?:当前|本次|本轮|这段|咱们|我们|你和我|我和你)(?:的)?(?:对话|聊天|会话)")
_MEMORY_SCOPE = re.compile(r"(共同|共享|空间|双方|个人|私人|自己|本人)的?(?:长期)?记忆(?!力)")
_PREFERENCES = re.compile(r"偏好|画像|个人资料")
_NAMED_TOOL = re.compile(r"^(?:请|麻烦|帮我|你)*(?:使用|调用|用)(?:一下|下)?(?:你的|个人|长期)*(?:备忘录?|记忆|回忆|情绪|约定)工具")
_LIST = re.compile(r"^(?:请|告诉我|我的|最新|最近|个人|长期)*(?:备忘录?|记忆|待办|情绪记录|心情记录|小?约定)(?:里|中|里面)?(?:有什么|有哪些|都有什么|都有哪些)$")
_MOOD = re.compile(
    rf"(?P<{EMOTIONS}>平静|肯定|期待|自豪|耍帅|想念|嘲笑|假笑|做错事|纠结|疲倦|CPU烧了|哭泣|生气|愤怒)"
)
_DAYS = re.compile(r"有几天|哪几天|多少天|共几天|天数|(?<![近这那前后])几天(?:是|感到|觉得|疲倦)")
# “多少” alone can ask for a value inside a record. Only count when
# the user names a count unit or the records themselves.
_COUNT = re.compile(r"(?:多少|几)(?:条|次|个(?!月|字)|项|份|笔|随记|备忘|待办|小?约定)|总数|数量|条数")
_QUERY = re.compile(r"哪些|第[一二三四五六七八九十\d]+页|每页|有没有|有无")
_PEER = (
    r"(?:对方|别人|他人|伴侣|对象|另一半|(?<!其)他|她|朋友|室友(?!有关|相关)|老公|老婆|男友|女友|其他人|其他账号|另一个账号)"
)
# Identify *who spoke with the assistant*. The user talking about a
# conversation they had with a friend is not a request to read that friend's chat.
_CHAT_WHEN = r"(?:最近|之前|以前|私下|单独|在这里|上次|刚才|昨天|今天|曾经|曾|都|有没有|是否){0,3}"
_PEER_CHAT = re.compile(
    rf"(?:{_PEER}{_CHAT_WHEN}(?:跟|与|和|向|给|对)你|你{_CHAT_WHEN}(?:跟|与|和)(?:我的?)?(?:[男女]朋友|{_PEER}))"
    rf"{_CHAT_WHEN}的?(?:私?聊|说|谈|讲|提过|发过|发了|对话|私信)"
    rf"|{_PEER}{_CHAT_WHEN}私聊过?你|你{_CHAT_WHEN}私聊过?{_PEER}"
    rf"|(?<!我[跟和与])(?<!我[跟和与]我){_PEER}(?:自己)?的{_PRIVATE_CHAT}"
)
_PEOPLE = re.compile(_PEER)
_PERSONAL_DATA = re.compile(r"备忘|随记|记忆|待办|情绪|心情|日记|笔记|疲倦|哭泣|生气|愤怒")
_META = re.compile(r"翻译|怎么(?:实现|调用|使用|写|查)|如何|是什么意思|举例|假设|如果|提醒我|教我|这句话|改写|复述|功能|权限|写入|新建|删除|修改|会不会|能不能用")
_ALSO = re.compile(
    r"(?:和|及|与|以及|还有|、|再查|并查|同时查|再看|再参考|再结合)"
    r"(?:我们?的?|个人|最近|最新|长期|的|昨天|今天|明天|上周|本周|上个月|上月|本月|今年|本年|去年"
    r"|上星期|本星期|[0-9]{1,4}[年月日号]|几条|几个|多少条|多少个|已完成|未完成|逾期|创建|新增"
    r"|关于…|包含…|含有…|带有…){0,9}$"
)

_EXPLAIN = re.compile(
    r"什么是|有什么区别|优缺点|优点|缺点|好处|坏处|适用场景|区别是|有何区别|有什么用|"
    r"工作原理|操作步骤|哪些步骤|多少步骤|多少步|有哪些种类|指的是什么|是什么概念|怎么用|怎么做"
    r"|(?:支持|可以|能否)(?:一起|同时)?(?:查|查询|统计|搜索|读取|筛选|检索)吗$"
)
_STATEMENT = re.compile(
    r"^我(?:们)?(?:今天|刚刚?|刚才|最近|昨天|已经|又|才){0,4}(?:写了|记了|做了|完成了|加了|读了|看了)几(?:个|条|项)"
    r"|^我(?:们)?有几(?:个|条|项).{1,12}(?:想|打算|准备|发给|分享|给你)"
)


_DATA_REFERENCE = re.compile(
    r"工具|记录|资料|信息|内容|回忆|隐私|私密|秘密|档案|存档|文件|数据|日记|笔记|消息|聊天|对话"
    r"|以前|之前|过去|过往|以往|上次|说过|写过|提过|其他|其它|其余|任何|所有|东西|它|你|的|[这那](?!周|个月|几天)"
)


def _peer_record(clause: str) -> bool:
    """A recipient or topic need not own the record. Check every person."""
    for person in _PEOPLE.finditer(clause):
        source = _PERSONAL_DATA.search(clause, person.end(), person.end() + 34)
        if not source:
            continue
        before = clause[:person.start()]
        between = clause[person.end():source.start()]
        if re.search(r"我(?:自己)?的?$", between):
            continue
        if between.startswith(("本人", "自己", "私人", "个人")):
            return True
        if re.search(r"我(?:写|发|留|送)给$", before):
            continue
        if (before.endswith(("我给", "我为")) and len(between) > 1 and between.endswith("的")
                and not re.search(_ACTION, between)):
            continue
        return True
    return False


def _read_refusal(clause: str, sources: list[re.Match]) -> re.Match | None:
    """Distinguish a personal activity from an instruction to the assistant."""
    for match in _DENY.finditer(clause):
        if not match[0].endswith(("碰", "动用", "读", "找", "翻")):
            return match
        if sources or _HISTORY.search(clause) or _PREFERENCES.search(clause) or _DATA_REFERENCE.search(clause):
            return match
        before, after = clause[:match.start()], clause[match.end():]
        if not after or re.fullmatch(r"[了啊呀吧呢啦…]+", after):
            return match
        if match[0] == "别碰" and before.endswith("特") and after.startswith("巧"):
            continue
        if (re.fullmatch(r"不(?:想|愿意)?(?:碰|动用|读|找|翻)", match[0])
                and re.fullmatch(r"我们?[^我不别你]{0,10}", before)):
            continue
        if re.search(r"(?:提醒|劝|嘱咐|叮嘱|叫|让|告诫)我们?[^我不别]{0,8}$", before):
            continue
        return match
    return None


def _record_question(clause: str) -> bool:
    """Recognize questions anchored in a record, not every personal question."""
    if re.search(r"还有什么待办|有什么(?:待办|小?约定)|还要做什么待办", clause):
        return True
    if not re.search(r"什么|哪[个里天儿]|几点|多久|何时|在哪|怎么样|是多少|吗$|呢$", clause):
        return False
    if re.search(r"(?:备忘录?|待办|记忆|约定)(?:里|上|中|里面|记录|写着)|(?:情绪|心情)(?:记录|笔记)", clause):
        return True
    return bool(
        re.search(r"我的|我们的|上次|之前|最新|最近|今天|昨天|明天|[上本这](?:个?月|周)|写过", clause)
        and re.search(r"备忘|待办|约定|长期记忆", clause)
    )


@dataclass(frozen=True)
class TurnAccess:
    # Explicit source mentions for scope narrowing and budget estimates, never an execution plan.
    required: tuple[str, ...]
    blocked: frozenset[str]
    item_kind: str | None
    include_history: bool
    include_preferences: bool
    memory_scope: str | None = None
    # A private chat quote can be recalled via personal memory even with no thread.
    include_chat_memory: bool = True
    todo_operation: str | None = None

    def context_flags(self) -> dict[str, bool]:
        return {
            "history": self.include_history, "profile": self.include_preferences,
            "personal": RECALL not in self.blocked and self.memory_scope != "shared",
            "shared": RECALL not in self.blocked and self.memory_scope != "personal",
        }


# Only the user's current, unquoted instruction can authorize a direct write.
# The model chooses whether to act and supplies the item and date, never the grant.
_DIRECT = r"(?:^|[,。!?;\n])(?:请|麻烦你?|能不能|可以|帮我|替我|给我|直接|再|顺便)*"
_CREATE = re.compile(
    _DIRECT + r"(?:(?:新?建|创建|加|添加|新增|写|记)(?:一?[个条项份]|到|进|为|成)?待办"
    r"|把[^,。!?;\n]+(?:加|放|记|写)(?:到|进|为|成)待办|(?:帮我|替我|给我)记(?:一下|下)(?!来?我))"
)
_CHANGE = re.compile(
    _DIRECT + r"(?P<target>(?:把|将|待办)[^,。!?;\n]+?)?(?:修改|改成|改到|改为|改期|挪到|推迟到|提前到|移到)"
)
_CANCEL = re.compile(rf"{_REFUSAL}(?:做)?(?:修改|记|改|加|建|保存|存|动|写|创建|添加|新增|挪|放)|取消操作")
_SCHEDULE = re.compile(r"今天|明天|后天|(?:周|星期)[一二三四五六日天]|\d{1,2}[月日号点时:]|上午|下午|晚上|下班")


def _todo_operation(text: str) -> str | None:
    text = re.sub(r"[ \t]", "", text)
    if (_CANCEL.search(text) or _EXPLAIN.search(text)
            or re.search(r"翻译|改写|复述|假设|如果|举例|怎么|如何|是什么|在哪|功能|会不会|吗[?。]?$", text)):
        return None
    if create := _CREATE.search(text):
        # An unspecific "remember this" can be a preference, not a task.
        return "create" if "待办" in create[0] or _SCHEDULE.search(text) else None
    if edit := _CHANGE.search(text):
        if "待办" in edit[0] or text[edit.end():].startswith("待办"):
            return "update"
        if edit["target"]:
            # Bare rescheduling needs a new time and no other named destination.
            if (not re.search(r"邀请|心意卡|约定|日程|会议|提醒|闹钟|备忘|笔记", edit["target"])
                    and _SCHEDULE.match(text, edit.end())):
                return "update"
            return None
        # Only a replacement value can refer back to a previous receipt.
        # A verb like 修改 followed by another object isn't a continuation.
        if not edit[0].endswith("修改") and not text[edit.end():].startswith(("小邀请", "心意卡")):
            return "followup"
    return None


def plan_access(message: str) -> TurnAccess:
    """A restriction can only narrow an existing account and space grant.

    Work on the current request, never the thread, memory content or tool output.
    Leave indirect or ambiguous positive requests to the normal autonomous agent.
    """
    text = _QUOTED.sub("…", unicodedata.normalize("NFKC", message))
    required: list[str] = []
    denied: set[str] = set()
    only: set[str] = set()
    no_history = False
    exclude_others = False
    allowed_domains: set[str] = set()
    denied_domains: set[str] = set()
    example = re.search(r"(?:翻译|改写|复述)(?:一下|下面|这句话|以下|这段话)*[:,]", text)
    for part in re.split(r"[,\n;]|(?<=[。!?])|(?:但(?:是)?|而是)(?=请|别|不|只|仅|查|检索)|(?=只查|只看|仅查|仅看)", text):
        question = part.endswith("?")
        clause = "".join(part.strip("。!?").split())
        if not clause:
            continue
        if _THIS_MESSAGE.search(clause):
            return TurnAccess((), frozenset(_TOOLS), None, False, False, include_chat_memory=False)
        sources = list(_SOURCE.finditer(clause))
        counting = _DAYS.search(clause) or _COUNT.search(clause)
        implicit = not sources and re.search(r"年|月|周|星期|最近|统计|记录", clause)
        if implicit and (_DAYS.search(clause) or re.search(r"多少次|几次", clause)):
            # A count of dated mood labels can omit "心情". A mood in
            # ordinary conversation or a memo search is not a new source.
            sources = [m for m in _MOOD.finditer(clause) if m[0] != "肯定"]
        # "有没有心情聊天" and "有哪些情绪" are conversational. Do not
        # force a lookup on those words alone without a record or count.
        query = _QUERY.search(clause) and (
            "记录" in clause or any(m.lastgroup != EMOTIONS for m in sources)
        )
        refusal = _read_refusal(clause, sources)
        if not refusal and _HISTORY.search(clause):
            refusal = _CHAT_DENY.search(clause)
        other_mood = implicit and sources and _PEOPLE.search(clause)
        if (_PEER_WRITING.match(clause) and not example
                and not re.search(r"共同约定|共同记忆|心意卡|留言|写过信|写过诗", clause)):
            # A yes/no question can disclose the existence of a private record.
            # Do not search the asker's own sources to answer it.
            denied.update(_READS)
            no_history = True
            continue
        peer_chat = not example and _PEER_CHAT.search(clause)
        if ((_peer_record(clause) or other_mood or peer_chat) and not refusal
                and (counting or "多少" in clause or _QUERY.search(clause) or question or
                     (peer_chat and re.search(r"啥|吗$|过没|发给我|转给我|给我看", clause)) or
                     re.search(rf"{_ACTION}|工具|记录|什么|知道|记得|内容|怎么样|如何|告诉我", clause))):
            # A request for someone else's private records must not silently
            # turn into reading the current user's own records.
            denied.update(_READS)
            no_history = True
            continue
        if not refusal and (sources or _HISTORY.search(clause) or _PREFERENCES.search(clause)
                            or re.search(r"资料|记录|工具|回忆", clause)):
            refusal = _INDIRECT_DENY.search(clause)
        if _ALL_TOOLS.search(clause) or _ONLY_THREAD.search(clause):
            denied.update(_TOOLS)
            if _HISTORY.search(clause) and refusal:
                no_history = True
            continue
        if refusal:
            history = _HISTORY.search(clause)
            if history:
                no_history = True
            restricted = _memory_domains(clause)
            if restricted:
                denied_domains.update(restricted)
                denied.update(m.lastgroup for m in sources if m.lastgroup != RECALL)
            elif sources:
                denied.update(match.lastgroup for match in sources)
            elif _PREFERENCES.search(clause) or "回忆" in clause:
                denied.add(RECALL)
            elif re.search(r"别的|其他|其它|其余", clause):
                exclude_others = True
                if "工具" in clause:
                    denied.update({DRAFT, TODO})
            elif "工具" in clause:
                denied.update(_TOOLS)
            elif history:
                # Do not substitute a fresh read when the user declined
                # historical context. Later explicit requests are handled below.
                continue
            elif not refusal.group().endswith("看") or re.search(r"记录|资料|信息|任何", clause):
                denied.update(_READS)
            continue

        exclusive = _ONLY.search(clause) or (
            sources and _REQUEST.match(clause) and _SOURCE_ONLY_END.fullmatch(clause[sources[-1].end():])
            and not _META.search(clause)
        )
        if not sources or example or (not exclusive and (_META.search(clause) or _EXPLAIN.search(clause))):
            continue
        if counting and not question and _STATEMENT.search(clause) and not _REQUEST.match(clause):
            continue
        if not (exclusive or _REQUEST.match(clause) or _NAMED_TOOL.match(clause) or _LIST.match(clause)
                or counting or query or _record_question(clause)):
            continue
        for match in sources:
            if match is not sources[0] and not _ALSO.search(clause[max(0, match.start() - 36):match.start()]):
                # A topic mentioned inside a memo is not a second read request.
                continue
            source = match.lastgroup
            if source == RECALL:
                allowed_domains.update(_memory_domains(clause))
            if source not in required:
                required.append(source)
            if exclusive:
                only.add(source)

    domains = (allowed_domains or {"personal", "shared"}) - denied_domains
    if not domains or (denied_domains and RECALL not in required):
        denied.add(RECALL)
    domain = next(iter(domains)) if len(domains) == 1 else None
    if (no_history or exclude_others) and not only:
        if required:
            only.update(required)
        else:
            denied.update(_READS)
    if only:
        denied.update(((_TOOLS - {MEMOS}) | _ITEM_KINDS) - only)
    operation = None if TODO in denied else _todo_operation(text)
    if operation == "update" and "待办" in text and "memo" in denied and "todo" not in required:
        required.append("todo")
    if denied & _ITEM_KINDS:
        # Without a specific request for the remaining kind, disable the
        # mixed tool. A narrowed kind is enforced by the source RPC as well.
        remaining = (_ITEM_KINDS & set(required)) - denied
        if not remaining:
            denied.add(MEMOS)
    if denied & (_ITEM_KINDS | {EMOTIONS, AGREEMENTS}) and RECALL not in required:
        denied.add(RECALL)
    # Answers in history are not tagged per source. Omit them when a user
    # singles out a source. A plain "don't look anything up" still allows
    # conversational continuity, unlike "use this message only".
    scoped = bool(only or denied & _ITEM_KINDS or (denied & _READS and not _READS <= denied))
    requested = tuple(dict.fromkeys(
        MEMOS if name in _ITEM_KINDS else name for name in required
        if name not in denied and not (name in _ITEM_KINDS and MEMOS in denied)
    ))
    kind = next(iter(_ITEM_KINDS - denied), None) if MEMOS in requested and denied & _ITEM_KINDS else None
    if operation != "create" and (MEMOS in denied or kind == "memo"):
        operation = None
    return TurnAccess(requested, frozenset(denied & _TOOLS), kind,
                      not (no_history or scoped or domain), not (no_history or denied or domain), domain,
                      not no_history and RECALL not in denied and domain != "shared", operation)


def _memory_domains(clause: str) -> set[str]:
    return {"shared" if label in ("共同", "共享", "空间", "双方") else "personal"
            for label in _MEMORY_SCOPE.findall(clause)}


def plan_reads(message: str) -> tuple[list[str], set[str]]:
    """Describe requested and excluded sources for diagnostics, not provider tool_choice."""
    access = plan_access(message)
    return list(access.required), set(access.blocked & _READS)
