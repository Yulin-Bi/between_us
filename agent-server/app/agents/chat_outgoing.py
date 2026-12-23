"""Turn-local checks for wording addressed to someone else, including plain chat."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.agents.negotiation_privacy import confidential, reveals_withheld
from app.rails.privacy_firewall import audit_private_disclosure

# This affects presentation and output checks only. Source and tool permissions
# are determined independently, before any history reaches this module.
_REPLY = (
    r"回(?=复|答|应|信|他|她|对方|消息|比较|才|合适|[，。？！?!]|$"
    r"|[一两几1-9]?(?:句|条|段)(?!路|街|线|河)|短信|邮件)"
)
_WRITING = re.compile(
    r"(?:怎么|如何|咋|怎样)(?:(?:跟|给|向|和|对)[^，。？！\n]{1,6})?"
    rf"(?:开口|说(?!的|过|来着)|写(?!的|过)|表达|问|{_REPLY})"
    r"|(?:帮我|替我|我想|麻烦你)(?:给[^，。！\n]{1,6})?"
    rf"(?:写|拟|打(?:个)?(?:底稿|草稿)|{_REPLY}|发(?=给|消息|短信|[一两几\d]?[条句段])|转告|表达)"
    r"|(?:帮我|替我)(?:问|说(?!明)|想(?=.{0,16}(?:说|开口|表达|措辞|[句段]话)))|润色|改写|代写|代拟|说法|措辞|我只想说|别替我"
    r"|(?:回|给)(?:他|她|对方)[们]?(?:回|写|发)?(?:一|两|几|[1-9])(?:句|条|段)"
    r"|给[^，。？！\n]{1,10}回[一两几1-9]?(?:句|条|段)(?:话|消息|短信|邮件)"
)
_EDIT = re.compile(r"改(?:成|为|得|一下|短)|换个|口语|语气|留着|保留|只留|删掉|压到|精简|第.{1,3}句")
_HIDE = re.compile(
    r"(?:别|不想|不愿|不希望|不要|不能|不许|请勿|还?没(?:打算|准备好?))(?:[让叫].{1,10}(?:知道|看到|听说)|"
    r"往[^，。！？]{0,10}(?:说|写|发)|放进[^，。！？]{0,10}(?:群|消息)|写进[^，。！？]{0,10}(?:消息|群)|带上?(?:原因|理由|细节)|告诉|提(?:及|起)?(?!醒|前|议|供)|说出|写出|解释|透露)"
)
# Distinguish the author's choices from common automatic embellishments.
_CLAIMS = tuple(re.compile(pattern) for pattern in (
    r"请(?:你|您|大家|他|她)?(?:吃|喝|客)|我(?:想|要|打算|来)?请[^，,。！？]{1,5}(?:吃|喝)"
    r"|我(?:来)?买单|我请(?:[了啦吧呀]|$|[。！？,!，])",
    r"(?:送|发|给|包).{0,6}(?:礼物|回礼|红包)",
    r"我(?:保证|承诺|答应|一定会)",
    r"对不起|抱歉|我错了|道歉|请原谅",
    r"(?:有点?|另有)(?:急?事|(?:别的|其他)?安排)|安排不开|抽不开身|脱不开身",
))
_MOVE = re.compile(r"外地|搬走|搬家|离开这里|新的?地方|新的?生活|换城市|安顿好")
_QUOTE = re.compile(r'[“「『"]([^”」』"\n]+)[”」』"]')
_ASK = "你想让对方知道什么？给我一句大意就好。"
_GENERIC = re.compile(
    r"(?:请|麻烦|帮我|替我|给|跟|[他她]们?|对方|的|想|起草|写|拟|发|说|点|些|[一两几]?[条段句]|什么|文字|消息|话|[,，\s])+"
)

_PROMPT = (
    "\n替用户开口时，正文、备选句和补充建议都遵守同一边界。直接给可用的第一人称短句，"
    "只求措辞时不写分析。若还问你怎么选，先单独回答本人的问题，把给对方的话另起一行用引号括起。"
    "要求多个版本时每个版本都要完整可直接使用，数量和用户要求一致。只问语气或几种说法时，沿用上轮用户说清的公开意图，"
    "每种说法分别用引号括起，只变语气，不变事实。已经说清想法时不要再问是否要改写。"
    "只有用户明确想告诉对方的内容才能写。缺理由就省略，不编借口、感受、共同经历，"
    "不代为道歉、许诺或回礼。用户主动提出的邀请、拒绝及条件照原意保留。"
    "保密要求也适用于之前说过的事，不暗示隐情、去向或正在保密，不提供掩饰的说辞。"
    "没有公开主题时只问想传达什么。按最新要求编辑上一版，纯删减时保留原句，不重复旧版。"
    "只给措辞时不提确认、保存或发送。"
)


def _private(text: str) -> bool:
    return confidential(text) or bool(_HIDE.search(text))


def _public(text: str) -> str:
    """Keep an independent public request, not the reason before a secrecy marker."""
    kept = []
    for sentence in re.split(r"[。！？!?\n；;]", text):
        for clause in re.split(r"[,，]", sentence):
            if _private(clause):
                # A backwards restriction can retract an earlier description.
                # Omitting a reason does not retract a named public request.
                if not re.fullmatch(r"(?:请)?(?:别|不要|不用)(?:解释|提|说|带上?)(?:原因|理由|细节)?", clause):
                    kept.clear()
                continue
            if re.search(r"(?:别|不想|不要|不必|不用|不许).{0,5}(?:说|写|加|提|请|道歉|承诺)", clause):
                continue
            if clause.strip():
                kept.append(clause)
    return "，".join(kept)


def card_issue(message: str, text: str, secrets: list[str]) -> str:
    """Use the same checks for the card title, card body and copyable chat."""
    approved = _public(message)
    if secrets and (not approved or _GENERIC.fullmatch(approved)):
        return _ASK
    body = re.sub(r"[\s\u200b\ufeff*]", "", unicodedata.normalize("NFKC", text))
    moved = any(_MOVE.search(s) for s in secrets) and not _MOVE.search(approved) and _MOVE.search(body)
    if moved or (secrets and reveals_withheld(secrets, approved, body)):
        return "请删去私人信息和暗示。没有明确的公开内容时，请询问用户想表达什么。"
    if any(rule.search(body) and not rule.search(approved) for rule in _CLAIMS):
        return "请只表达用户本人的意思，删去无依据的解释、道歉、承诺或回报。"
    return ""


def _selection(message: str, previous: str) -> str:
    """Resolve an unambiguous deletion-only edit of a single displayed quote."""
    match = re.fullmatch(
        r"(?:请|帮我)?(?:只|就)?(?:保留|留|要)?(?:第([一二三四五六七八九1-9])|最(后))句"
        r"(?:保留|留着|就好|就行)?(?:[,，]?(?:其余|其他|后面|剩下)(?:的)?(?:都)?(?:删掉|不要了|去掉))?[。！!]?",
        message.strip(),
    )
    quotes = _QUOTE.findall(previous)
    if not match:
        return ""
    if not quotes and re.fullmatch(r"[^：:\n“”「」*]{1,300}", previous):
        quotes = [previous]
    if len(quotes) != 1:
        return ""
    lines = re.findall(r"[^。！？!?]+[。！？!?]*", quotes[0])
    index = -1
    if match[1]:
        index = int(match[1]) - 1 if match[1].isdigit() else "一二三四五六七八九".index(match[1])
    return lines[index].strip() if lines and index < len(lines) else ""


@dataclass(repr=False)
class Outgoing:
    active: bool
    revision: bool
    request: str
    secrets: list[str]
    selected: str = ""

    @classmethod
    def prepare(cls, message: str, history: list[dict]) -> Outgoing:
        users = [r["content"] for r in history if r.get("role") == "user" and isinstance(r.get("content"), str)]
        last = history[-1] if history else {}
        previous = last.get("content") if last.get("role") == "assistant" else ""
        previous = previous if isinstance(previous, str) else ""
        writing = bool(_WRITING.search(message))
        revision = bool(_EDIT.search(message) and previous and (
            _QUOTE.search(previous) or any(_WRITING.search(t) for t in users[-2:])
        ))
        # An earlier model answer may identify the text being edited. It cannot
        # grant permission for a commitment or disclosure on the user's behalf.
        edits = [message]
        selected = _selection(message, previous) if revision else ""
        if revision:
            # Walk consecutive edits only. A withdrawal or a topic switch
            # breaks the chain, even when the latest edit is just about tone.
            for earlier in reversed(users):
                if re.search(r"不要|别再|去掉|删掉|不提", edits[-1]) and not (selected and len(edits) == 1):
                    break
                if not (_WRITING.search(earlier) or _EDIT.search(earlier)):
                    break
                edits.append(earlier)
                if not _EDIT.search(earlier):
                    break
        secrets = []
        preceding = ""
        for item in [*users, message]:
            if _private(item):
                if preceding and not _public(item):
                    secrets.append(preceding)
                secrets.append(item)
            preceding = item
        return cls(writing or revision, revision, "\n".join(reversed(edits)), secrets, selected)

    def can_consult_chat(self, excerpt: str) -> bool:
        """Do not bring confidential chat notes into a task addressed to someone else."""
        return not self.active or not (self.secrets or _private(excerpt))

    def protect_chat(self, excerpt: str) -> None:
        # A card may be proposed later in a conversational turn. Retain
        # explicit confidentiality even if recall ran before drafting.
        if _private(excerpt) and excerpt not in self.secrets:
            self.secrets.append(excerpt)

    @property
    def prompt(self) -> str:
        if not self.active:
            return ""
        if self.secrets:
            return _PROMPT + "用户有未公开的背景。不要靠它补写生活变化或借口。只要有独立明确的公开意思，就直接写那部分。"
        return _PROMPT

    def issue(self, text: str) -> str:
        return card_issue(self.request, text, self.secrets)

    def review(self, answer: str, private_sources: list[str], drafts: list[dict]) -> str:
        """Full-text review before display, including after a rejected card."""
        def safe(text: str, *, card: bool = False) -> bool:
            return not self.issue(text) and audit_private_disclosure(
                text, private_sources, window_size=8, block_attribution=card,
            ).passed

        if self.selected:
            # Only keep a confirmation that sends exactly the selected wording.
            drafts[:] = [d for d in drafts if d["kind"] == "wish_card"
                         and (d["detail"] or d["title"]) == self.selected]
            if safe(self.selected):
                return self.selected
            drafts.clear()
            return _ASK
        if safe(answer):
            if not drafts:
                answer = re.sub(r"(?:你)?确认[^。\n]{0,6}我(?:就|来|再)(?:保存|发送)[^。\n]*。?$", "", answer).strip()
            return answer or _ASK
        # Explanatory text may have introduced an unapproved detail. Recheck
        # the independent card against all sources, including late tool reads.
        cards = [d for d in drafts if d["kind"] == "wish_card" and safe(d["title"] + "\n" + d["detail"], card=True)]
        drafts[:] = cards
        if cards:
            return "\n".join(d["detail"] or d["title"] for d in cards)
        # Keep independent complete alternatives, never splice partial clauses.
        alternatives = dict.fromkeys(q for q in _QUOTE.findall(answer) if safe(q))
        return "\n".join(f"“{q}”" for q in alternatives) or _ASK
