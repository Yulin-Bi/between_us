"""One turn's private chat memory proposal. Nothing is written by a tool callback.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/construction/prompts.yaml (prompts.forget.{actions,targets})
- jiuwen_memory/control/ingest_job.py (DialogueForgetSelector snapshot discipline)
"""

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

MAX_FORGET_BATCH = 6
MAX_MEMORY_ACTIONS_PER_TURN = 3
VALID_MEMORY_HORIZONS = frozenset({"long_term", "recent"})


def eligible_chat_row(row: dict, user: str, space: str | None) -> bool:
    """True for the caller's own current-space chat memory (updatable and forgettable)."""
    return (
        row.get("field") == "chat" and row.get("scope_type") == "personal"
        and row.get("owner_id") == user and row.get("relationship_id") == space
        and isinstance(row.get("id"), str) and bool(row["id"])
        and type(row.get("version")) is int and row["version"] > 0
    )


def eligible_chat_read_row(row: dict, user: str, space: str | None) -> bool:
    """True for readable chat memories: current-space OR the caller's solo companion space (2A)."""
    if (
        row.get("field") != "chat"
        or row.get("scope_type") != "personal"
        or row.get("owner_id") != user
        or not isinstance(row.get("id"), str)
        or not row["id"]
        or type(row.get("version")) is not int
        or row["version"] <= 0
    ):
        return False
    return row.get("relationship_id") == space or row.get("companion_global") is True


def eligible_forget_row(row: dict, user: str, space: str | None) -> bool:
    """True for any in-scope confirmed personal memory owned by the caller (`chat` or `inferred`).

    Strictly excludes `shared` / `shared_fact` records, questionnaire profile entries,
    another user's memories, and another two-person space's scoped records.
    """
    if (
        row.get("scope_type") != "personal"
        or row.get("owner_id") != user
        or not isinstance(row.get("id"), str)
        or not row["id"]
        or type(row.get("version")) is not int
        or row["version"] <= 0
    ):
        return False
    field_name = row.get("field")
    if field_name == "chat":
        return row.get("relationship_id") == space or row.get("companion_global") is True
    if field_name == "inferred":
        return row.get("relationship_id") in (None, space)
    return False


MEMORY_POLICY = (
    "聊天长期记忆默认静默，每轮最多执行 3 次独立的写入或停用操作（例如同轮先停用旧记忆再新增新记忆，或分别记录不同条目）。"
    "新增（remember）与改写（update_memory）仅限本人在当前空间的聊天记忆（can_update=true）；"
    "稳定偏好、长期习惯或持久事实使用 horizon=\"long_term\"（默认），近期阶段性安排或短期状态（如“这周在准备答辩”“最近在忌口养胃”）使用 horizon=\"recent\"（21 天近期缓冲，不撑胖长期画像）；"
    "严禁保存任何凭据（密码、密钥、Token、银行卡号、身份证号等），不保存临时闲聊、他人的个人习惯或未核实的旧项。"
    "保存或更新时，请结合当前对话上下文提炼成一句完整、独立、带主语的简明陈述（2–200 字，换个新会话也能直接看懂；若本轮只有简短回答，请补全前文主语，不要只存残缺短语）。"
    "停用/遗忘（forget_memory）可作用于本人全部在范围的个人记忆（含聊天记忆与离线个人画像，即 can_forget=true），绝不操作共同事实（shared_fact）或他人记录。"
    "当用户明确要求忘掉、删除或不再记住某事时，先区分真实遗忘意图与引用、假设或提问，并先调用 recall_my_memories 核查："
    "查到单条则传 ref，若同主题存在复述或关联的多条本人记忆则传 refs（最多 6 条）一并彻底停用；"
    "未查到对应记录则如实说明库中无该记录，不得只口头答应。"
    "更新既有聊天记忆前同样须先通过 recall_my_memories 查得对应 ref。"
)
NO_WRITES = "本轮不能写入长期记忆（可能因你在「我的 → 个人记忆 → 个人画像」关闭了聊天长期记忆、消息含敏感凭据，或本轮明确要求不记录），仍可依据可见对话回答。"

# Hard consent & credential boundaries (never topic or phrasing policing).
_REFUSE = re.compile(
    r"(?:(?<!特)(?<!分)别(?!人)|不要|无需|不必|不用|禁止|不许|不同意|不想|不希望|不准|请勿|不能)"
    r"(?:[^，,。！？!?；;\n]{0,16}?|\s{1,4})"
    r"(?:(?<!忘)(?<!日)记(?!得|账|仇|恨|挂|念)|保存|存(?!在|钱|粮|款|折|单)|写入|写进|留底|留下(?!遗憾|来|印象|阴影|疤)|留存|档案|画像)"
    r"|(?:记住|记下|记录|保存|留存|写入)(?:这段话|这件事|这条|下来|起来|它|就|还是|都|也|[，, ]){0,5}(?:不用|算了|免了|不必|没必要)"
    r"|(?:只|仅)(?:限|在|限于)(?:这|本)(?:次|轮|段)|就这次聊|只聊聊"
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


def _has_memory_refusal(message: str) -> bool:
    """True when the user refuses memory persistence in any non-credential-policy clause."""
    normalized = unicodedata.normalize("NFKC", message)
    pieces: list[str] = []
    pos = 0
    for match in _CLAUSE_SEP_RE.finditer(normalized):
        seg = normalized[pos:match.start()]
        if _BARE_CREDENTIAL_TOPIC_RE.search(seg):
            pieces.append("。")
        else:
            pieces.append(seg)
            pieces.append(match.group(0))
        pos = match.end()
    if pos < len(normalized):
        tail = normalized[pos:]
        if not _BARE_CREDENTIAL_TOPIC_RE.search(tail):
            pieces.append(tail)
    cleaned = re.sub(r"[ \t\r]+", " ", _plain("".join(pieces)))
    return bool(_REFUSE.search(cleaned))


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


def _analyze_credential_clauses(
    message: str,
) -> tuple[bool, tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Return `(credential_only, tainted_clauses, rule_ids, categories)` for a user turn message."""
    normalized = unicodedata.normalize("NFKC", message)
    scan = scan_credentials(normalized)
    if scan.fail_closed:
        return True, (normalized,), scan.rule_ids, scan.categories

    clauses = _split_clauses_with_spans(normalized)
    tainted: list[str] = []
    untainted_substantive: list[str] = []
    bare_topic_hit = False
    for start, end, seg in clauses:
        overlaps_detection = any(d.start < end and d.end > start for d in scan.detections)
        if overlaps_detection:
            tainted.append(seg)
            continue
        if _BARE_CREDENTIAL_TOPIC_RE.search(seg):
            tainted.append(seg)
            bare_topic_hit = True
            continue
        stripped = seg.strip()
        if _SAVE_BOILERPLATE_RE.match(stripped) or len(stripped) < 4:
            continue
        untainted_substantive.append(stripped)

    rule_ids = scan.rule_ids
    categories = scan.categories
    if bare_topic_hit:
        rule_ids = tuple(sorted({*rule_ids, "bare_credential_topic"}))
        categories = tuple(sorted({*categories, "credential.topic"}))

    if not scan.has_credential and not tainted:
        return False, (), (), ()
    if not untainted_substantive:
        return True, tuple(tainted) or (normalized,), rule_ids, categories
    return False, tuple(tainted), rule_ids, categories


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


def _normalize_forget_refs(ref: Any, refs: Any) -> list[int] | None:
    """Parse single `ref` and/or batch `refs` (1..MAX_FORGET_BATCH positive ints, no bools)."""
    raw_items: list[Any] = []
    if refs is not None:
        if not isinstance(refs, (list, tuple)) or not refs:
            return None
        raw_items.extend(refs)
    if ref is not None:
        if type(ref) is not int:
            return None
        if ref < 0:
            return None
        if ref > 0:
            raw_items.append(ref)
        elif refs is None:
            return None
    if not raw_items:
        return None
    deduped: list[int] = []
    seen: set[int] = set()
    for item in raw_items:
        if type(item) is not int or item <= 0:
            return None
        if item not in seen:
            seen.add(item)
            deduped.append(item)
    if not 1 <= len(deduped) <= MAX_FORGET_BATCH:
        return None
    return deduped


@dataclass(repr=False)
class MemoryTurn:
    message: str
    grant: int | None
    available: frozenset[str]
    targets: dict[str, tuple[int, int]] = field(default_factory=dict)
    visible: dict[int, tuple[str, int]] = field(default_factory=dict)
    pending_actions: list[dict[str, Any]] = field(default_factory=list)
    blocked_attempt: bool = False
    has_older: bool = False
    rows: dict[str, dict] = field(default_factory=dict)
    updatable: set[str] = field(default_factory=set)
    credential_rule_ids: tuple[str, ...] = ()
    credential_categories: tuple[str, ...] = ()
    _user: str = ""
    _space: str | None = None
    _chat_enabled: bool = False

    @property
    def pending(self) -> dict[str, Any] | list[dict[str, Any]] | None:
        """Backwards-compatible view: None (0 ops), single dict (1 op), or list[dict] (2–3 ops)."""
        if not self.pending_actions:
            return None
        if len(self.pending_actions) == 1:
            return self.pending_actions[0]
        return list(self.pending_actions)

    @pending.setter
    def pending(self, value: dict[str, Any] | list[dict[str, Any]] | None) -> None:
        if value is None:
            self.pending_actions = []
        elif isinstance(value, list):
            self.pending_actions = list(value)
        else:
            self.pending_actions = [value]

    def _pending_target_ids(self) -> set[str]:
        targeted: set[str] = set()
        for act in self.pending_actions:
            op = act.get("op")
            if op in ("update", "forget"):
                target = act.get("target")
                if isinstance(target, str) and target:
                    targeted.add(target)
            elif op == "forget_batch":
                for entry in act.get("targets") or ():
                    if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
                        targeted.add(entry["id"])
        return targeted

    def _pending_written_contents(self) -> set[str]:
        written: set[str] = set()
        for act in self.pending_actions:
            if act.get("op") in ("remember", "update"):
                content = act.get("content")
                if isinstance(content, str) and content.strip():
                    written.add(content.strip().casefold())
        return written

    def _register_row(self, row: dict, *, can_update: bool) -> None:
        key = row["id"]
        if key not in self.targets:
            self.targets[key] = len(self.targets) + 1, row["version"]
        self.rows.setdefault(key, row)
        if can_update:
            self.updatable.add(key)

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
        chat_enabled = (
            type(grant) is int
            and grant >= 1
            and access.include_chat_memory
            and access.context_flags()["personal"]
        )
        turn = cls(
            message,
            grant if chat_enabled else None,
            frozenset(),
            _user=user,
            _space=space,
            _chat_enabled=chat_enabled,
        )
        if not access.context_flags()["personal"]:
            return turn
        chat_count = 0
        inferred_count = 0
        for item in memories:
            if chat_enabled and eligible_chat_row(item, user, space):
                turn._register_row(item, can_update=True)
                chat_count += 1
            elif chat_enabled and eligible_chat_read_row(item, user, space):
                turn._register_row(item, can_update=False)
                chat_count += 1
            elif eligible_forget_row(item, user, space) and item.get("field") == "inferred":
                turn._register_row(item, can_update=False)
                inferred_count += 1
        turn.has_older = (chat_count >= 32) or (inferred_count >= 32)
        if disabled or not access.include_history:
            return turn
        if _has_memory_refusal(message):
            # Refusing to save new info must not block explicitly forgetting any personal memory.
            if turn.targets:
                turn.available = frozenset({"forget_memory"})
            return turn
        credential_only, _, rule_ids, categories = _analyze_credential_clauses(message)
        if credential_only:
            turn.credential_rule_ids = rule_ids
            turn.credential_categories = categories
            # B2 fix: credential-only turns block remember/update_memory, never forget_memory.
            if turn.targets:
                turn.available = frozenset({"forget_memory"})
            return turn
        if chat_enabled:
            turn.available = frozenset({"remember", "update_memory", "forget_memory"})
        elif turn.targets:
            # Even when chat-memory saving is disabled, users may still forget offline portraits.
            turn.available = frozenset({"forget_memory"})
        return turn

    def register_recalled(self, memory: Any, user: str, space: str | None) -> None:
        """Register an older in-scope personal memory fetched via vector expansion so it gets a ref."""
        if not self.available:
            return
        mem_id = getattr(memory, "mem_id", None)
        version = getattr(memory, "ledger_version", None)
        if not isinstance(mem_id, str) or not mem_id or mem_id in self.targets:
            return
        if type(version) is not int or version <= 0:
            return
        row = {
            "id": mem_id,
            "version": version,
            "owner_id": getattr(memory, "owner_id", None),
            "relationship_id": getattr(memory, "relationship_id", None),
            "companion_global": bool(getattr(memory, "companion_global", False)),
            "scope_type": getattr(memory, "scope_type", None),
            "field": getattr(memory, "field_name", None),
            "content": getattr(memory, "content", ""),
        }
        if self._chat_enabled and eligible_chat_row(row, user, space):
            self._register_row(row, can_update=True)
        elif self._chat_enabled and eligible_chat_read_row(row, user, space):
            self._register_row(row, can_update=False)
        elif eligible_forget_row(row, user, space) and row.get("field") == "inferred":
            self._register_row(row, can_update=False)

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
            if not isinstance(row, dict) or not eligible_forget_row(row, user, space):
                raise RuntimeError("Invalid private chat memory scope")
            is_chat_editable = self._chat_enabled and eligible_chat_row(row, user, space)
            is_chat_readable = self._chat_enabled and eligible_chat_read_row(row, user, space)
            if row.get("field") == "chat" and not is_chat_readable:
                raise RuntimeError("Invalid private chat memory scope")
            self._register_row(row, can_update=is_chat_editable)
        return rows

    def describe(self, key: str, row: dict) -> dict:
        """Annotate authorized personal memories with objective metadata and operable ref."""
        if key in self.targets:
            is_chat = key in self.updatable
            if is_chat:
                row = {**row, "domain": "personal_chat", "source": "personal_chat"}
            else:
                row = {**row}
            if self.available:
                row["ref"] = self.targets[key][0]
                row["can_update"] = is_chat and ("update_memory" in self.available)
                row["can_forget"] = "forget_memory" in self.available
        return row

    def expose(self, key: str) -> None:
        # Only offer references that survived the shared tool token budget.
        if key in self.targets and self.available:
            ref, version = self.targets[key]
            self.visible[ref] = key, version

    def proposal_key(
        self,
        name: str,
        ref: int = 0,
        content: str = "",
        subject: str = "",
        refs: list[int] | tuple[int, ...] | None = None,
        horizon: str | None = None,
    ) -> tuple:
        if name == "forget_memory" and refs is not None:
            norm_refs = (
                tuple(r for r in refs if type(r) is int)
                if isinstance(refs, (list, tuple))
                else ()
            )
            vis_flags = tuple(r in self.visible for r in norm_refs)
            return name, ref, norm_refs, vis_flags
        if name == "remember" and horizon is not None:
            norm_horizon = horizon.strip() if isinstance(horizon, str) else ""
            return name, ref, content.strip(), ref in self.visible, subject.strip(), norm_horizon
        return name, ref, content.strip(), ref in self.visible, subject.strip()

    def propose(
        self,
        name: str,
        content: str = "",
        ref: int = 0,
        subject: str = "",
        refs: list[int] | None = None,
        horizon: str | None = None,
    ) -> dict[str, Any]:
        if name not in self.available or len(self.pending_actions) >= MAX_MEMORY_ACTIONS_PER_TURN:
            return {"accepted": False, "error": "本轮不能执行额外的记忆写入操作。"}

        if name == "forget_memory":
            if horizon is not None:
                return {"accepted": False, "error": "forget_memory 不支持 horizon 参数。"}
            forget_refs = _normalize_forget_refs(ref, refs)
            if forget_refs is None:
                return {
                    "accepted": False,
                    "error": f"请提供 1–{MAX_FORGET_BATCH} 个本轮已查到的有效整数 ref（或 refs 列表）。",
                }
            resolved: list[tuple[str, int]] = []
            for r in forget_refs:
                if r not in self.visible:
                    return {
                        "accepted": False,
                        "error": "未找到本轮已查到的可操作 ref，请先通过 recall_my_memories 检索目标记录。",
                    }
                key, version = self.visible[r]
                target_row = self.rows.get(key)
                if target_row is None or not eligible_forget_row(target_row, self._user, self._space):
                    return {
                        "accepted": False,
                        "error": "只能停用本人在当前范围内可遗忘的个人记忆，不能操作共同事实或他人记录。",
                    }
                if target_row.get("field") == "chat" and not self._chat_enabled:
                    return {
                        "accepted": False,
                        "error": "当前未开启聊天长期记忆，无法停用聊天记忆。",
                    }
                resolved.append((key, version))
            already_targeted = self._pending_target_ids()
            if any(key in already_targeted for key, _ in resolved):
                return {"accepted": False, "error": "该条记忆已在本轮操作队列中，无需重复操作。"}
            if len(resolved) == 1:
                key, version = resolved[0]
                action: dict[str, Any] = {"op": "forget", "target": key, "version": version}
            else:
                action = {
                    "op": "forget_batch",
                    "targets": [{"id": key, "version": version} for key, version in resolved],
                }
            if self.grant is not None:
                action["grantVersion"] = self.grant
            self.pending_actions.append(action)
            self.blocked_attempt = False
            scope_label = (
                "personal_chat"
                if all(key in self.updatable for key, _ in resolved)
                else "personal"
            )
            return {
                "accepted": True,
                "operation": action["op"],
                "scope": scope_label,
                "count": len(resolved),
            }

        op = {"remember": "remember", "update_memory": "update"}[name]
        norm_horizon: str | None = None
        if horizon is not None:
            if op != "remember":
                return {"accepted": False, "error": "仅 remember 支持 horizon 参数。"}
            if not isinstance(horizon, str) or horizon.strip() not in VALID_MEMORY_HORIZONS:
                return {"accepted": False, "error": "horizon 仅支持 long_term 或 recent。"}
            norm_horizon = horizon.strip()
        action = {"op": op, "grantVersion": self.grant}
        text = _clean_memory_content(content)
        if not text or _leaks_turn_credential(self.message, text):
            self.blocked_attempt = True
            if isinstance(content, str):
                scan = scan_credentials(content)
                if scan.has_credential:
                    self.credential_rule_ids = tuple(sorted({*self.credential_rule_ids, *scan.rule_ids}))
                    self.credential_categories = tuple(sorted({*self.credential_categories, *scan.categories}))
            return {
                "accepted": False,
                "error": "content 须为 2–200 字完整清晰的个人记忆陈述，不含凭据、控制字符或内部编号。",
            }
        if _touches_confidential(self.message, text) and not _private(text):
            self.blocked_attempt = True
            return {"accepted": False, "error": "本轮消息包含保密要求，请在 content 中一并保留保密说明。"}
        if op == "remember" and text.strip().casefold() in self._pending_written_contents():
            return {"accepted": False, "error": "相同内容已在本轮记忆写入队列中，无需重复保存。"}
        action["content"] = text
        # SQL defaults omitted horizon to 'long_term'; only emit explicit 'recent' so
        # long_term payloads stay wire-identical to legacy remember actions.
        if op == "remember" and norm_horizon == "recent":
            action["horizon"] = "recent"

        if op == "update":
            if type(ref) is not int or ref not in self.visible:
                return {"accepted": False, "error": "未找到本轮已查到的可操作 ref，请先通过 recall_my_memories 检索目标记录。"}
            key, version = self.visible[ref]
            target = self.rows.get(key, {})
            if key not in self.updatable:
                if target.get("field") == "chat" and target.get("companion_global") is True:
                    return {
                        "accepted": False,
                        "error": "该条为来自个人陪伴空间的跨空间聊天记忆（can_update=false），不能在当前空间直接改写；如需在当前空间记录变化请调用 remember，或调用 forget_memory 停用旧记忆。",
                    }
                return {
                    "accepted": False,
                    "error": "该条为离线个人画像（can_update=false），不能在聊天中改写；如需停用请调用 forget_memory。",
                }
            if key in self._pending_target_ids():
                return {"accepted": False, "error": "该条记忆已在本轮操作队列中，无需重复操作。"}
            if topic := _valid_subject(subject, target, action["content"]):
                action["subject"] = topic
            action.update(target=key, version=version)

        self.pending_actions.append(action)
        self.blocked_attempt = False
        reply: dict[str, Any] = {"accepted": True, "operation": op, "scope": "personal_chat"}
        if op == "remember" and norm_horizon is not None:
            reply["horizon"] = norm_horizon
        return reply
