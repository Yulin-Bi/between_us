"""Recognize direct read requests in this turn. Never parse history or tool output."""

import re
import unicodedata

MEMOS = "read_my_memos"
RECALL = "recall_my_memories"
_READS = {MEMOS, RECALL, "read_my_emotions", "read_shared_agreements"}

_QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|\x60[^\x60]*\x60')
_SOURCE = re.compile(r"备忘(?:录)?|待办(?:事项)?|(?:长期|个人|历史)?记忆(?!力)|回忆工具")
_ACTION = r"(?:查|检查|搜|检索|找找|找一下|读取|翻|回忆|调取|看(?:看|一下|下))"
_REQUEST = re.compile(
    r"^(?:(?:麻烦|请|帮我|帮忙|替我|给我|你能不能|能不能|可不可以|可以|能否|能|你|"
    r"我想让你|我想|我要|现在|这次|本次|这回|先|只|再|也|并|然后|顺便|重新|直接|务必|去|用|使用|调用|从|在|把)){0,8}"
    rf"(?:{_ACTION}|(?:我的|个人|长期|最近|最新|备忘|记忆|工具).{{0,12}}?{_ACTION})"
)
_DENY = re.compile(r"(?:别|不要|不用|不必|无需|禁止|不允许|不准|不想|不需要|没让|没有让|不)"
                   rf"(?:你|再|去|帮我|调用|用|直接|主动|随便|自己|任何){{0,4}}"
                   rf"(?:{_ACTION}|调用|调工具|(?:使?用)(?:任何|我的|个人|长期|相关)*(?:工具|记录|备忘|记忆))")
_NAMED_TOOL = re.compile(r"^(?:请|麻烦|帮我|你)*(?:使用|调用|用)(?:一下|下)?(?:你的|个人|长期)*(?:备忘录?|记忆|回忆)工具")
_LIST = re.compile(r"^(?:请|告诉我|我的|最新|最近|个人|长期)*(?:备忘录?|记忆|待办)(?:里|中|里面)?(?:有什么|有哪些|都有什么|都有哪些)$")
_OTHER = re.compile(r"(?:对方|别人|他人|伴侣|他|她|朋友|其他人|其他账号|另一个账号)(?:的)?(?:个人|私人|最新|长期|最近)*(?:备忘|记忆|待办)")
_META = re.compile(r"翻译|怎么(?:实现|调用|使用|写|查)|如何|是什么意思|举例|假设|如果|提醒我|教我|这句话|改写|复述|功能|权限|写入|新建|删除|修改|会不会|能不能用")
_ALSO = re.compile(r"(?:和|及|与|以及|还有|、|再查|并查|同时查)(?:我的|个人|最近|最新|长期)*$")


def plan_reads(message: str) -> tuple[list[str], set[str]]:
    """Return required reads in order and tools excluded by explicit refusals.

    A noun alone is not a command. Leave indirect or ambiguous requests to
    the normal agent. Quoted examples must not drive this turn's tool choice.
    """
    text = _QUOTED.sub("…", unicodedata.normalize("NFKC", message))
    required: list[str] = []
    blocked: set[str] = set()
    example = re.search(r"(?:翻译|改写|复述)(?:一下|下面|这句话|以下|这段话)*[:,]", text)
    for part in re.split(r"[,。!?\n;]|(?:但(?:是)?|而是|只要)(?=请|别|不|只|查|检索)|(?=只查)", text):
        clause = "".join(part.split())
        if not clause:
            continue
        refusal = _DENY.search(clause)
        sources = list(_SOURCE.finditer(clause))
        if not sources:
            if refusal and ("回忆" in clause or "私人历史" in clause):
                blocked.add(RECALL)
            elif refusal:
                blocked.update(_READS)
            continue
        if _OTHER.search(clause):
            blocked.update((MEMOS, RECALL))
            continue
        direct = _REQUEST.match(clause) or _NAMED_TOOL.match(clause) or _LIST.match(clause)
        if not refusal and (example or _META.search(clause) or not direct):
            continue
        for match in sources:
            name = MEMOS if match.group().startswith(("备忘", "待办")) else RECALL
            if refusal:
                blocked.add(name)
            elif match is not sources[0] and not _ALSO.search(clause[max(0, match.start() - 20):match.start()]):
                # A topic mentioned inside a memo is not a second read request.
                continue
            elif name not in required:
                required.append(name)
        if not refusal and "只查" in clause:
            blocked.update(_READS.difference(required))
    return [name for name in required if name not in blocked], blocked
