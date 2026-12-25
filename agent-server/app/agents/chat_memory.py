"""One turn's private chat memory proposal. Nothing is written by a tool callback."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from app.agents.chat_outgoing import _confidential_fragments, _private
from app.agents.chat_reads import TurnAccess
from app.agents.negotiation_privacy import _DETAILS
from app.memory.relevance import recall_aliases
from app.rails.credential_guard import has_credentials, scan_credentials
from app.rails.privacy_firewall import audit_private_disclosure, normalize_for_leak_check


def eligible_chat_row(row: dict, user: str, space: str | None) -> bool:
    return (
        row.get("field") == "chat" and row.get("scope_type") == "personal"
        and row.get("owner_id") == user and row.get("relationship_id") == space
        and isinstance(row.get("id"), str) and bool(row["id"])
        and type(row.get("version")) is int and row["version"] > 0
    )


MEMORY_POLICY = (
    "聊天长期记忆仅限本人当前空间，默认静默，每轮最多一项。"
    "自主判断是否值得长期记住、更新或停用；只记录关于用户本人的稳定偏好、长期习惯或重要事实，不保存凭据、临时闲聊、他人的个人习惯或未核实的旧项。"
    "保存或更新时，请结合当前对话上下文提炼成一句完整、独立、带主语的简明陈述（2–200 字，换个新会话也能直接看懂；若本轮只有简短回答，请补全前文主语，不要只存残缺短语）。"
    "用户明确要求忘掉、删除或不再记住某事时，不得只口头答应：须先调用 recall_my_memories 核查是否存在对应记忆，查到则调用 forget_memory(ref) 真正停用，未查到则如实说明库中无该记录。"
    "更新既有记忆前同样须先通过 recall_my_memories 查得对应 ref。"
)
NO_WRITES = "本轮不能写入长期记忆（可能因你在「我的 → 个人记忆 → 个人画像」关闭了聊天长期记忆、消息含敏感凭据，或本轮明确要求不记录），仍可依据可见对话回答。"

# Hard consent & credential boundaries (never topic or phrasing policing).
_REFUSE = re.compile(
    r"(?:(?<!特)(?<!分)别(?!人)|不要|无需|不必|不用|禁止|不许|不同意|不想|不希望|不准|请勿|不能)[^。！？!?]{0,24}?"
    r"(?:记(?!得)|存(?!在)|写入|写进|留底|留下|留存|档案|画像)"
    r"|(?:记住|记下|记录|保存|留存|写入)(?:这段话|这件事|这条|下来|起来|它|就|还是|都|也|[，, ]){0,5}(?:不用|算了|免了|不必|没必要)"
    r"|(?:只|仅)(?:限|在|限于)(?:这|本)(?:次|轮|段)|就这次聊|只聊聊|不要留下"
    r"|off the record|(?:do(?:n't| not)|never) (?:save|remember|store|record)", re.I,
)
_CLAUSE_SEP_RE = re.compile(r"[。！？!?；;\n，,]+")
_SAVE_BOILERPLATE_RE = re.compile(
    r"^(?:麻烦(?:你)?|请|帮我|给我)?(?:把(?:这(?:个|条|串|组)?(?:数字|信息|内容|话)?|它))?"
    r"(?:记一下|记住|记下来|记下|保存(?:一下|起来)?|存(?:一下|下来|起来)?|写进(?:长期)?记忆)(?:吧|哦|呀|哈)?$"
)
# Explicit credential-topic mentions without a value (e.g. "请记住我的 API key" / "我今天拿到了密码").
# Excludes compound everyday nouns like "密码箱" / "密码锁" / "密码管理器" and bare discussion words
# like "token" or "secret".
_BARE_CREDENTIAL_TOPIC_RE = re.compile(
    r"(?:密码(?!箱|锁|本|学|管理|器|门|盘)|密钥|口令|验证码|动态码|安全码|私钥|助记词"
    r"|api[_ -]?key|(?<![a-z])(?:passcode|passwd|password|pin\s*码?|otp|cvv|cvc)(?![a-z]))",
    re.I,
)


def _plain(message: str) -> str:
    return unicodedata.normalize("NFKC", message).casefold()


def _split_clauses_with_spans(text: str) -> list[tuple[int, int, str]]:
    clauses: list[tuple[int, int, str]] = []
    pos = 0
    for match in _CLAUSE_SEP_RE.finditer(text):
        seg = text[pos:match.start()]
        if seg.strip():
            clauses.append((pos, match.start(), seg))
        pos = match.end()
    if pos < len(text) and text[pos:].strip():
        clauses.append((pos, len(text), text[pos:]))
    return clauses


def _analyze_credential_clauses(message: str) -> tuple[bool, tuple[str, ...]]:
    """Return `(credential_only, tainted_clauses)` for a user turn message.

    - `credential_only=True`: the entire message is about credentials (plus optional
      boilerplate like "记一下") or credential scanning failed closed -> disable
      `remember` / `update_memory`, while keeping `forget_memory` available.
    - `credential_only=False` with non-empty `tainted_clauses`: mixed sentence containing
      both an unrelated ordinary lifestyle preference and a credential clause -> keep write
      tools open so the unrelated preference can still be saved, while blocking any content
      containing credentials or derived from tainted clauses.
    """
    normalized = unicodedata.normalize("NFKC", message)
    scan = scan_credentials(normalized)
    if scan.fail_closed:
        return True, (normalized,)

    clauses = _split_clauses_with_spans(normalized)
    tainted: list[str] = []
    untainted_substantive: list[str] = []
    for start, end, seg in clauses:
        overlaps_detection = any(d.start < end and d.end > start for d in scan.detections)
        if overlaps_detection or _BARE_CREDENTIAL_TOPIC_RE.search(seg):
            tainted.append(seg)
            continue
        stripped = seg.strip()
        if _SAVE_BOILERPLATE_RE.match(stripped) or len(stripped) < 4:
            continue
        untainted_substantive.append(stripped)

    if not scan.has_credential and not tainted:
        return False, ()
    if not untainted_substantive:
        return True, tuple(tainted) or (normalized,)
    return False, tuple(tainted)


def _leaks_turn_credential(message: str, content: str) -> bool:
    """Block copying a detected S3 credential value out of a mixed user turn without its label."""
    normalized_msg = unicodedata.normalize("NFKC", message)
    scan = scan_credentials(normalized_msg)
    if not scan.has_credential:
        return False
    if scan.fail_closed:
        return True
    normalized_content = unicodedata.normalize("NFKC", content)
    for det in scan.detections:
        if det.end - det.start >= 4:
            frag = normalized_msg[det.start:det.end].strip()
            if len(frag) >= 4 and frag in normalized_content:
                return True
    return False


def _clean_memory_content(content: Any) -> str:
    """Validate distilled personal memory text (2-200 chars, no control chars, secrets, or internal IDs)."""
    if not isinstance(content, str):
        return ""
    text = re.sub(r"[ \t\r\n]+", " ", content).strip()
    if not 2 <= len(text) <= 200 or has_credentials(text):
        return ""
    if not audit_private_disclosure(text, [], block_attribution=False).passed:
        return ""
    return text


def _touches_confidential(message: str, content: str) -> bool:
    """True only when the distilled memory actually derives from a confidential clause."""
    if not _private(message):
        return False
    fragments = _confidential_fragments(message)
    if not fragments:
        return True
    norm_content = normalize_for_leak_check(content)
    secret_blob = "\n".join(fragments)
    if any(p.search(secret_blob) and p.search(content) for p in _DETAILS):
        return True
    for frag in fragments:
        norm_frag = normalize_for_leak_check(frag)
        if not norm_frag:
            continue
        if len(norm_frag) < 4:
            if norm_frag in norm_content:
                return True
            continue
        for idx in range(len(norm_frag) - 3):
            if norm_frag[idx:idx + 4] in norm_content:
                return True
    return False


def _valid_subject(subject: Any, target: dict, quote: str) -> str:
    """Optional subject link validated against migration 176 SQL constraints."""
    if not target.get("origin_thread") or not isinstance(subject, str):
        return ""
    term = subject.strip()
    previous = target.get("content") or ""
    if (not 2 <= len(term) <= 20 or term in quote or term not in previous or term == previous
            or re.search(r"[\x00-\x1f\x7f]", term)):
        return ""
    return term


@dataclass(repr=False)
class MemoryTurn:
    message: str
    grant: int | None
    available: frozenset[str]
    targets: dict[str, tuple[int, int]] = field(default_factory=dict)
    visible: dict[int, tuple[str, int]] = field(default_factory=dict)
    pending: dict[str, Any] | None = None
    blocked_attempt: bool = False
    has_older: bool = False
    rows: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def prepare(
        cls,
        message: str,
        grant: int | None,
        access: TurnAccess,
        user: str,
        space: str | None,
        memories: list[dict],
        *,
        disabled: bool = False,
    ) -> MemoryTurn:
        turn = cls(message, grant, frozenset())
        if (type(grant) is not int or grant < 1 or not access.context_flags()["personal"]
                or not access.include_chat_memory):
            return turn
        for item in memories:
            if eligible_chat_row(item, user, space):
                turn.rows[item["id"]] = item
                turn.targets[item["id"]] = len(turn.targets) + 1, item["version"]
        turn.has_older = len(turn.targets) >= 32
        if disabled or not access.include_history:
            return turn
        text = _plain(message)
        if _REFUSE.search(re.sub(r"\s+", " ", text)):
            # Refusing to save new info must not block explicitly forgetting an existing memory.
            if turn.targets:
                turn.available = frozenset({"forget_memory"})
            return turn
        credential_only, _ = _analyze_credential_clauses(message)
        if credential_only:
            # B2 fix: credential-only turns block remember/update_memory, never forget_memory.
            if turn.targets:
                turn.available = frozenset({"forget_memory"})
            return turn
        turn.available = frozenset({"remember", "update_memory", "forget_memory"})
        return turn

    async def older(
        self,
        db,
        user: str,
        space: str | None,
        request: str,
        token: str,
        term: str,
        aliases: tuple[str, ...] = (),
    ) -> list[dict]:
        if (not self.has_older or not request or not token
                or not isinstance(term, str) or len(term) > 64 or "\x00" in term):
            return []
        primary, inline_aliases = recall_aliases(term)
        if len(primary) < 2:
            return []
        all_terms = (primary, *aliases, *inline_aliases)
        terms = list(dict.fromkeys(
            t.strip() for t in all_terms if isinstance(t, str) and 2 <= len(t.strip()) <= 64 and "\x00" not in t
        ))[:5]
        if not terms:
            return []
        rows = await db.rpc_as_admin("find_chat_memory", {
            "p_owner": user, "p_relationship": space, "p_request": request, "p_token": token, "p_terms": terms,
        })
        if not isinstance(rows, list) or len(rows) > 6:
            raise RuntimeError("Invalid private chat memory response")
        for row in rows:
            if not isinstance(row, dict) or not eligible_chat_row(row, user, space):
                raise RuntimeError("Invalid private chat memory scope")
            self.rows.setdefault(row["id"], row)
            self.targets.setdefault(row["id"], (len(self.targets) + 1, row["version"]))
        return rows

    def describe(self, key: str, row: dict) -> dict:
        """Annotate authorized personal chat memories with objective metadata and editable ref."""
        if key in self.targets:
            row = {**row, "domain": "personal_chat", "source": "personal_chat"}
            if self.available:
                row["ref"] = self.targets[key][0]
        return row

    def expose(self, key: str) -> None:
        # Only offer references that survived the shared tool token budget.
        if key in self.targets and self.available:
            ref, version = self.targets[key]
            self.visible[ref] = key, version

    def proposal_key(self, name: str, ref: int, content: str, subject: str = "") -> tuple:
        return name, ref, content.strip(), ref in self.visible, subject.strip()

    def propose(self, name: str, content: str = "", ref: int = 0, subject: str = "") -> dict[str, Any]:
        if name not in self.available or self.pending is not None:
            return {"accepted": False, "error": "本轮不能执行额外的记忆写入操作。"}
        op = {"remember": "remember", "update_memory": "update", "forget_memory": "forget"}[name]
        action: dict[str, Any] = {"op": op, "grantVersion": self.grant}
        if op != "forget":
            text = _clean_memory_content(content)
            if not text or _leaks_turn_credential(self.message, text):
                self.blocked_attempt = True
                return {
                    "accepted": False,
                    "error": "content 须为 2–200 字完整清晰的个人记忆陈述，不含凭据、控制字符或内部编号。",
                }
            if _touches_confidential(self.message, text) and not _private(text):
                self.blocked_attempt = True
                return {"accepted": False, "error": "本轮消息包含保密要求，请在 content 中一并保留保密说明。"}
            action["content"] = text
        if op != "remember":
            if type(ref) is not int or ref not in self.visible:
                return {"accepted": False, "error": "未找到本轮已查到的可操作 ref，请先通过 recall_my_memories 检索目标记录。"}
            key, version = self.visible[ref]
            target = self.rows.get(key, {})
            if op == "update":
                if topic := _valid_subject(subject, target, action["content"]):
                    action["subject"] = topic
            action.update(target=key, version=version)
        self.pending = action
        self.blocked_attempt = False
        return {"accepted": True, "operation": op, "scope": "personal_chat"}
