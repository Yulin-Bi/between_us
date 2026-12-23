"""Turn-local checks for wording addressed to someone else, including plain chat."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.agents.chat_reads import _QUOTED
from app.agents.negotiation_privacy import confidential, reveals_withheld
from app.rails.privacy_firewall import audit_private_disclosure

# This affects presentation and output checks only. Source and tool permissions
# are determined independently, before any history reaches this module.
_REPLY = (
    r"回(?=复|答|应|信|话|他|她|对方|消息|比较|才|合适|[，。？！?!]|$"
    r"|[一两几1-9]?(?:句|条|段)(?!路|街|线|河)|短信|邮件)"
)
_WRITING = re.compile(
    r"(?:怎么|如何|咋|怎样)(?:(?:跟|给|向|和|对)[^，。？！\n]{1,6})?"
    rf"(?:开口|(?:说|讲)(?!的|过|来着)|写(?!的|过)|表达|问|答复(?!的|过)|{_REPLY}(?!复(?:的|过)))"
    r"|(?:帮我|替我|我想|麻烦你)(?:给[^，。！\n]{1,6})?"
    rf"(?:写|拟|打(?:个)?(?:底稿|草稿)|{_REPLY}|发(?=给|消息|短信|[一两几\d]?[条句段])|转告|表达)"
    r"|(?:帮我|替我)(?:问|说(?!明)|想(?=.{0,16}(?:说|开口|表达|措辞|回话|回复|[句段]话)))|润色|改写|代写|代拟|说法|措辞|我只想说|别替我"
    r"|(?:回|给)(?:他|她|对方)[们]?(?:回|写|发)?(?:一|两|几|[1-9])(?:句|条|段)"
    r"|给[^，。？！\n]{1,10}(?:回|写)[一两几1-9]?(?:句|条|段)(?:话|消息|短信|邮件)"
    r"|(?:帮我|替我)答复|(?:想|拟|写|组织|来|给)[一两几]?[条句段份个][^，。？！\n]{0,12}(?:答复|回复|回信|发出去的版本)"
    r"|给[^，。？！\n]{1,8}[一两几]?[条句段份个](?:答复|回复|回信)"
)
_EDIT = re.compile(r"改(?:成|为|得|一下|短)|换个(?!话题)|换成|口语|语气|口气|再[^，。！？]{1,6}(?:点儿?|一些|些)(?:[，。！？]|$)|留着|保留|只留|删掉|去掉|压(?:到|成|缩)|精简|再短|第.{1,3}句")
_ANON = re.compile(r"匿名|不署名|不具名|去标识|隐去身份|(?:别|不能|不让).{0,9}(?:认出|看出是谁)|看不出是谁|认不出|(?:认出|猜到|看出).{0,10}(?:避开|去掉|删掉|隐去)")
_MATERIAL = re.compile(r"^(?:原文|原话|原稿|内容|材料|投稿|写的是|[“‘「『\"])|(?:原文|原话|写的)(?:是|如下|[:：])")
_PUBLICATION = re.compile(r"整理|发布|公示|张贴|贴到|发到|转发|转述|公开|投稿|处理|脱敏|提.{0,5}(?:建议|意见)|反馈")
_OMIT = re.compile(r"(?:别|不要|不用|去掉|删掉).{0,8}(?:写|提|带|透露|名字|身份|细节)")
_HIDE = re.compile(
    r"(?:别|不想|不愿|不希望|不要|不能|不许|请勿|还?没(?:打算|准备好?))(?:(?P<direct>[让叫][^，。！？\n]{1,10}?(?:知道|看到|听说)|"
    r"(?:跟|和|向|对)[^，。！？\n]{1,10}?(?:讲|说|提及?))|往[^，。！？]{0,10}(?:说|写|发)|放进[^，。！？]{0,10}(?:群|消息)|写进[^，。！？]{0,10}(?:消息|群)|带上?(?:原因|理由|细节)|告诉|提(?:及|起)?(?!醒|前|议|供)|说出|写出|解释|透露)"
)
# A payment on the user's behalf requires their intent. Other phrasing
# choices are the model's, subject to the user's explicit exclusions.
_OFFER = re.compile(
    r"请(?:你|您|大家|他|她)?(?:吃|喝|客)|我(?:想|要|打算|来)?请[^，,。！？]{1,5}(?:吃|喝)"
    r"|我(?:来)?买单|我请(?:[了啦吧呀]|$|[。！？,!，])"
)
_NO_APOLOGY = re.compile(r"(?:别|不要|不用|不想|无需)(?:替我|帮我|再)?(?:道歉|认错|说对不起)")
_NO_EXCUSE = re.compile(r"(?:别|不要|不用|不想|无需)(?:解释|.{0,3}(?:理由|原因|借口))")
_MOVE = re.compile(r"外地|搬走|搬家|离开这里|新的?地方|新的?生活|换城市|安顿好")
_QUOTE = re.compile(r'[“「『"]([^”」』"\n]+)[”」』"]')
_ASK = "你想让对方知道什么？给我一句大意就好。"
_GENERIC = re.compile(
    r"(?:请|麻烦|帮我|替我|给|跟|[他她]们?|对方|的|想|起草|写|拟|发|说|点|些|[一两几]?[条段句]|什么|文字|消息|话|[,，\s])+"
)

_PROMPT = (
    "\n帮用户想措辞时，直接给一句能用的自然回复；用户另有格式、版本或语气要求时按要求来。"
    "若还问你怎么选，先回答本人的问题，再另起一行给对方的话。"
    "以用户愿意告诉对方的事实为准，保留尚未确定的语气。不要擅自补理由、经历、感受或承诺。"
    "逐轮沿用保密要求，检查正文、每个备选句和附注，不暗示隐情。改语气时别改变事实。"
    "只要文字就在聊天里回复，不创建卡片或提示发送。"
)


def requests_card(request: str, kind: str) -> bool:
    """An actual card needs an instruction from its author, outside quotations."""
    text = _QUOTED.sub("", request)
    subject = "小邀请" if kind == "invitation" else "心意卡"
    if re.search(r"(?:不(?:用|要|想|需)|别|取消|无需)[^，。！？\n]{0,10}(?:心意卡|小邀请|卡片|做卡|生成卡)|只(?:要|回|给)(?:我)?文字", text):
        return False
    return bool(re.search(
        r"(?:^|[，。！？,!\n]|帮我|替我|麻烦|请|我想|我要|想要|能不能|可以)"
        r"\s*(?:给[^，。！？\n]{1,8}?)?(?:写|做|发|送|拟|起草|建|生成|准备|改成|换成|做成|来|弄)"
        rf"(?!过|的|了)[^，。！？\n]{{0,10}}{subject}(?!的)"
        rf"|{subject}上?(?:帮我|请|麻烦|写上|写成|改成)", text,
    ))


def _writing(text: str, start: int = 0) -> bool:
    return bool(_WRITING.search(text, start)) or any(
        requests_card(text[start:], kind) for kind in ("wish_card", "invitation")
    )


def _private(text: str) -> bool:
    return confidential(text) or bool(_HIDE.search(text))


def _anonymous_request(message: str, users: list[str]) -> str:
    """Keep user-provided context through an editing exchange. No content blacklist."""
    chain = []
    active = False
    for line in [message, *reversed(users)]:
        if re.search(r"换个?话题|不(?:用)?改了|先不写|另一个问题", line):
            break
        material = _MATERIAL.search(line.strip()) or _QUOTE.search(line)
        editing = _EDIT.search(line) or _OMIT.search(line) or re.search(
            r"改改|改下|语调|写得|像在|像跟|稍微|认出|猜出|识别|猜到|暴露", line,
        )
        if _ANON.search(line) and (editing or material or _writing(line) or _PUBLICATION.search(line)):
            active = True
        elif not (editing or material):
            break
        chain.append(line)
    return "\n".join(reversed(chain)) if active else ""


def _public(text: str) -> str:
    """Keep an independent public request, not the reason before a secrecy marker."""
    kept = []
    for sentence in re.split(r"[。！？!?\n；;]", text):
        for clause in re.split(r"[,，]", sentence):
            if _private(clause):
                # "Don't tell them X" names its own private subject. It need
                # not withdraw a separate request already stated before it.
                marker = _HIDE.search(clause)
                detail = clause[marker.end():].strip() if marker and marker["direct"] else ""
                if len(detail) >= 2 and not re.match(r"这|那|刚才|前面|之前|上面|原因|理由|细节|的话", detail):
                    kept = [k for k in kept if not reveals_withheld([detail], "", k)]
                    continue
                # A backwards restriction can retract an earlier description.
                # Omitting a reason does not retract a named public request.
                if _ANON.search(text) and re.fullmatch(r"(?:请)?(?:别|不要)(?:提|写|带上?)(?:姓名|名字|身份|个人信息)", clause):
                    continue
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
    if ((_OFFER.search(body) and not _OFFER.search(approved))
            or (_NO_APOLOGY.search(message) and re.search(r"对不起|抱歉|我错了|道歉|请原谅", body))
            or (_NO_EXCUSE.search(message) and re.search(r"有事|有别的安排|抽不开身|脱不开身", body))):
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
    anonymous: bool = False
    suppress_memory: bool = False

    @classmethod
    def prepare(cls, message: str, history: list[dict]) -> Outgoing:
        users = [r["content"] for r in history if r.get("role") == "user" and isinstance(r.get("content"), str)]
        last = history[-1] if history else {}
        previous = last.get("content") if last.get("role") == "assistant" else ""
        previous = previous if isinstance(previous, str) else ""
        anonymous_request = _anonymous_request(message, users)
        writing = _writing(message)
        suppress_memory = writing
        # A filler at the start of a thought or a question about how to
        # write something need not put a private conversation into edit mode.
        # Keep their original write exclusion independently of output handling.
        conversational = re.match(
            r"^\s*(?:请问|我该|我应该)?(?:怎么|如何|咋|怎样)"
            r"(?:(?:说|讲)呢(?=[，,。…！？!? ]|$)|写(?=[\u4e00-\u9fff])(?!信|消息|回|一?[句条段]))",
            message,
        )
        if conversational and not _private(message) and not _writing(message, conversational.end()):
            writing = False
        revision = bool(_EDIT.search(message) and previous and (
            anonymous_request or _QUOTE.fullmatch(previous.strip()) or any(_writing(t) for t in users[-2:])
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
                if not (_writing(earlier) or _EDIT.search(earlier)):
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
        request = anonymous_request or "\n".join(reversed(edits))
        active = writing or revision or bool(anonymous_request)
        return cls(active, revision, request, secrets, selected, anonymous=bool(anonymous_request),
                   suppress_memory=active or suppress_memory)

    def can_consult_chat(self, excerpt: str) -> bool:
        """Do not bring confidential chat notes into a task addressed to someone else."""
        if not self.active:
            return True
        if _private(excerpt):
            return False
        return not self.secrets or not reveals_withheld(self.secrets, _public(self.request), excerpt)

    def protect_chat(self, excerpt: str) -> None:
        # A card may be proposed later in a conversational turn. Retain
        # explicit confidentiality even if recall ran before drafting.
        if _private(excerpt) and excerpt not in self.secrets:
            self.secrets.append(excerpt)

    @property
    def prompt(self) -> str:
        if not self.active:
            return ""
        if self.anonymous:
            return (
                "\n用户在整理匿名意见。结合每轮的补充，分清哪些是要转述的问题和建议，哪些是只有熟人懂的身份线索。"
                "只用前者，保留必要条件。不要把投稿人当作本人。若只给了背景，先问具体意见。"
                "给出可直接使用的正文，不解释删了哪些信息。"
            )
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

        # A clean outer answer does not certify the attached title or detail.
        drafts[:] = [d for d in drafts if safe(d["title"] + "\n" + d["detail"], card=True)]
        if self.selected:
            # Only keep a confirmation that sends exactly the selected wording.
            drafts[:] = [d for d in drafts if (d["detail"] or d["title"]) == self.selected]
            if safe(self.selected):
                return self.selected
            drafts.clear()
            return _ASK
        if safe(answer):
            if drafts:
                return "草稿已准备好，确认后才会发送。"
            answer = re.sub(r"(?:你)?确认[^。\n]{0,6}我(?:就|来|再)(?:保存|发送)[^。\n]*。?$", "", answer).strip()
            return answer or _ASK
        # An independent, already checked card can still be useful.
        if drafts:
            return "\n".join(d["detail"] or d["title"] for d in drafts)
        # An unsolicited offer in a suggestion need not erase the usable text.
        # This is only for ordinary wording, never confidential or shared copy.
        if not self.secrets and not self.anonymous and _OFFER.search(answer):
            quote = _QUOTE.fullmatch(answer.strip())
            sentences = re.split(r"(?<=[。！？!?\n])", quote[1] if quote else answer)
            kept = "".join(part for part in sentences if not _OFFER.search(part)).strip()
            if kept and safe(kept) and not _QUOTE.search(kept) and not any(c in kept for c in '“”「」『』"'):
                return kept
        # Keep independent complete alternatives, never splice partial clauses.
        # Explanations can quote the exact phrase the author wants removed.
        quotes = [q[1] for line in answer.splitlines() if (q := _QUOTE.fullmatch(line.strip()))]
        alternatives = dict.fromkeys(q for q in quotes if safe(q))
        fallback = "请只说想反映的问题和希望怎么改，我会省去能认出当事人的经过。" if self.anonymous else _ASK
        return "\n".join(f"“{q}”" for q in alternatives) or fallback
