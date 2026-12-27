"""Confirm-before-write draft builder, read-ref handle tracker, strong credential guard, and session guard (v1.1.0)."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any, AsyncIterator, Mapping

from openjiuwen.core.foundation.tool import Tool, ToolCard

PLUGIN_VERSION = "1.1.0"
MAX_CONTENT_LEN = 520
MAX_MEMO_LEN = 500
MAX_PREVIEW_LEN = 40

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INTERNAL_FIELD_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token",
    re.IGNORECASE,
)
_SECRET_MARKER_RE = re.compile(
    r"(?:保密|私密|别告诉|不要告诉|别让[^，。！？\n]{0,8}知道|不要透露|别透露|不要外传|别写进)"
)
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")

# Built-in S3 strong credential patterns (API keys, JWTs, PEM keys, DB URIs, Bearer tokens, Luhn bank cards, CN IDs)
_STRONG_CREDENTIAL_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY-----"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])LTAI[0-9A-Za-z]{12,26}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AKID[0-9A-Za-z]{16,40}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])"),
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{22,})(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}=*", re.IGNORECASE),
    re.compile(
        r"(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^\s:/]+:[^\s@]+@[^\s]+",
        re.IGNORECASE,
    ),
)
_BANK_CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)")
_CN_ID_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![A-Za-z0-9_])"
)
_INTERNAL_DRAFT_ID_KEYS = frozenset({"targetId", "target_id", "target_record_id", "record_id", "id"})


def luhn_ok(raw: str) -> bool:
    """Verify a 16-19 digit bank card number using Luhn mod-10."""
    digits = raw.replace(" ", "").replace("-", "")
    if not 16 <= len(digits) <= 19 or any(ch not in "0123456789" for ch in digits):
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch) * (2 if idx % 2 else 1)
        total += val - 9 if val > 9 else val
    return total % 10 == 0


def cn_id_card_ok(raw: str) -> bool:
    """Validate an 18-digit Chinese resident ID card (calendar date + ISO 7064 MOD 11-2)."""
    if len(raw) != 18 or any(ch not in "0123456789" for ch in raw[:17]) or raw[-1] not in "0123456789Xx":
        return False
    try:
        year, month, day = int(raw[6:10]), int(raw[10:12]), int(raw[12:14])
        if not 1800 <= year <= 2099:
            return False
        date(year, month, day)
    except ValueError:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(raw[:17], weights))
    return "10X98765432"[total % 11] == raw[-1].upper()


def has_strong_credential(text: str) -> bool:
    """Detect strong credentials (API keys, JWTs, PEM keys, DB URIs, Luhn bank cards, CN ID cards)."""
    if not isinstance(text, str) or not text:
        return False
    for pat in _STRONG_CREDENTIAL_RES:
        if pat.search(text):
            return True
    for match in _BANK_CARD_RE.finditer(text):
        if luhn_ok(match.group(0)):
            return True
    for match in _CN_ID_RE.finditer(text):
        if cn_id_card_ok(match.group(0)):
            return True
    return False


def preview_title(text: str, max_len: int = MAX_PREVIEW_LEN) -> str:
    """Build a concise single-line title preview from cleaned memo or todo content."""
    first_line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    compact = re.sub(r"\s+", " ", first_line).strip()
    if len(compact) <= max_len:
        return compact
    return compact[: max(1, max_len - 1)].rstrip() + "…"


def sanitize_public_draft(draft: Mapping[str, Any]) -> dict[str, Any]:
    """Return a public-safe draft copy with internal targetId / UUID record handles stripped."""
    return {k: v for k, v in draft.items() if k not in _INTERNAL_DRAFT_ID_KEYS}


def clean_draft_text(text: str) -> str:
    """Normalize line breaks and strip accidental escaped newline artifacts."""
    cleaned = re.sub(r"\\r\\n|\\n", "\n", text or "")
    cleaned = cleaned.replace("\\t", " ").replace("\r\n", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def parse_iso_date(value: Any) -> str | None:
    """Validate an optional YYYY-MM-DD date string without guessing formats."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("日期格式不正确，请使用 YYYY-MM-DD。")
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = date.fromisoformat(raw)
        if parsed.isoformat() != raw:
            raise ValueError
    except ValueError:
        raise ValueError("日期无效，请填写合法的 YYYY-MM-DD 日期。") from None
    return raw


def check_text_hygiene(text: str) -> str:
    """Return an error reason if text leaks credentials, UUIDs, control chars, or internal tokens."""
    if not text or not text.strip():
        return "内容不能为空。"
    if _CONTROL_CHAR_RE.search(text):
        return "内容包含不可见控制字符。"
    if has_strong_credential(text):
        return "内容包含敏感凭据（如 API 密钥、JWT、银行卡号或身份证号），已阻止生成草案。"
    if _UUID_RE.search(text):
        return "内容包含内部记录编号（UUID），请改用自然描述。"
    if _INTERNAL_FIELD_RE.search(text):
        return "内容包含内部系统字段名，已阻止生成。"
    return ""


def _normalize_for_match(text: str) -> str:
    return _NORMALIZE_RE.sub("", text or "").casefold()


def extract_confidential_clauses(user_messages: list[str]) -> list[str]:
    """Extract only sentences/clauses explicitly marked confidential by the user."""
    secrets: list[str] = []
    for msg in user_messages:
        if not isinstance(msg, str) or not _SECRET_MARKER_RE.search(msg):
            continue
        sentences = [s.strip() for s in re.split(r"[。！？!?\n；;]+", msg) if s.strip()]
        prev_sentence = ""
        for sentence in sentences:
            if _SECRET_MARKER_RE.search(sentence):
                clauses = [c.strip() for c in re.split(r"[,，]+", sentence) if c.strip()]
                kept: list[str] = []
                for idx, clause in enumerate(clauses):
                    if _SECRET_MARKER_RE.search(clause):
                        compact = _normalize_for_match(clause)
                        if idx > 0 and (
                            len(compact) <= 12
                            or any(w in compact for w in ("这件事", "那件事", "这个", "那个", "前面"))
                        ):
                            kept.append(clauses[idx - 1])
                        kept.append(clause)
                snippet = "，".join(dict.fromkeys(kept)) or sentence
                if prev_sentence and len(_normalize_for_match(snippet)) <= 12:
                    if prev_sentence not in secrets:
                        secrets.append(prev_sentence)
                if snippet not in secrets:
                    secrets.append(snippet)
            prev_sentence = sentence
    return secrets


def check_confidential_leak(draft_text: str, confidential_snippets: list[str], window: int = 6) -> list[str]:
    """Return matched confidential phrases if a shareable draft echoes secret snippets."""
    norm_draft = _normalize_for_match(draft_text)
    if not norm_draft:
        return []
    leaks: list[str] = []
    for secret in confidential_snippets:
        norm_secret = _normalize_for_match(secret)
        if len(norm_secret) < window:
            continue
        for pos in range(0, len(norm_secret) - window + 1):
            piece = norm_secret[pos : pos + window]
            if piece in norm_draft:
                leaks.append(piece)
                break
    return leaks


class RecordTarget:
    """Immutable snapshot of a record read in the current turn."""

    __slots__ = ("record_id", "content", "due_date", "updated_at", "completed_at")

    def __init__(
        self,
        record_id: str,
        content: str,
        due_date: str | None,
        updated_at: str | None,
        completed_at: str | None = None,
    ) -> None:
        self.record_id = record_id
        self.content = content
        self.due_date = due_date
        self.updated_at = updated_at
        self.completed_at = completed_at


class DraftActionTracker:
    """Maps short integer refs from current-turn reads to real records so models never guess IDs."""

    def __init__(self) -> None:
        self._targets: dict[int, RecordTarget] = {}
        self._key_to_ref: dict[tuple[str, str, str | None, str | None], int] = {}
        self._exposed: set[int] = set()
        self.last_internal_draft: dict[str, Any] | None = None

    def get_target(self, ref: int) -> RecordTarget | None:
        """Trusted server-side lookup for a registered target ref (never exposed to models)."""
        return self._targets.get(ref) if type(ref) is int else None

    def register_records(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Attach short integer refs (1, 2, 3...) to BOTH open and completed records while stripping raw id."""
        tagged: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            # Always strip raw database id before exposing any row (open or completed) to the model.
            raw_id = item.pop("id", None)
            content = item.get("content")
            if not isinstance(content, str) or not content.strip():
                tagged.append(item)
                continue
            record_id = (
                raw_id.strip()
                if isinstance(raw_id, str) and raw_id.strip()
                else (str(raw_id) if raw_id not in (None, "") else f"row-{len(self._targets) + 1}")
            )
            due_raw = item.get("due_date") or item.get("due_at")
            due_str = due_raw.strip() if isinstance(due_raw, str) and due_raw.strip() else None
            updated = item.get("updated_at") or item.get("created_at")
            updated_str = updated.strip() if isinstance(updated, str) and updated.strip() else None
            if updated_str:
                try:
                    datetime.fromisoformat(updated_str.replace("Z", "+00:00"))
                except ValueError:
                    updated_str = None
            completed_raw = item.get("completed_at")
            if isinstance(completed_raw, str) and completed_raw.strip():
                completed_str: str | None = completed_raw.strip()
            elif item.get("done") is True:
                completed_str = "completed"
            else:
                completed_str = None

            key = (record_id, content.strip(), due_str, completed_str)
            ref = self._key_to_ref.get(key)
            if ref is None:
                ref = len(self._targets) + 1
                self._targets[ref] = RecordTarget(
                    record_id=record_id,
                    content=content.strip(),
                    due_date=due_str,
                    updated_at=updated_str,
                    completed_at=completed_str,
                )
                self._key_to_ref[key] = ref
            self._exposed.add(ref)
            item["ref"] = ref
            tagged.append(item)
        return tagged

    def build_create_draft(
        self,
        content: Any,
        *,
        due_date: Any = None,
        kind: str = "task",
    ) -> dict[str, Any]:
        """Validate and return a create confirmation card (never writes to storage)."""
        if not isinstance(content, str):
            raise ValueError("新建内容必须是文字。")
        cleaned = clean_draft_text(content)
        if not cleaned or len(cleaned) > MAX_CONTENT_LEN:
            raise ValueError(f"内容长度需在 1 到 {MAX_CONTENT_LEN} 字之间。")
        hygiene_err = check_text_hygiene(cleaned)
        if hygiene_err:
            raise ValueError(hygiene_err)
        due = parse_iso_date(due_date)
        draft = {
            "kind": f"{kind}_create",
            "title": cleaned,
            "due_date": due,
            "requires_confirmation": True,
        }
        self.last_internal_draft = dict(draft)
        return draft

    def build_create_memo_draft(self, content: Any) -> dict[str, Any]:
        """Validate and return a confirmable memo creation card (`kind='memo'`)."""
        if not isinstance(content, str):
            raise ValueError("随记内容必须是文字。")
        cleaned = clean_draft_text(content)
        if not cleaned or len(cleaned) > MAX_MEMO_LEN:
            raise ValueError(f"随记内容长度需在 1 到 {MAX_MEMO_LEN} 字之间。")
        title = preview_title(cleaned)
        if not title:
            raise ValueError("随记内容不能为空。")
        hygiene_err = check_text_hygiene(f"{title}\n{cleaned}")
        if hygiene_err:
            raise ValueError(hygiene_err)
        draft = {
            "kind": "memo",
            "title": title,
            "detail": cleaned,
            "requires_confirmation": True,
        }
        self.last_internal_draft = dict(draft)
        return draft

    draft_create_memo = build_create_memo_draft

    def build_update_draft(
        self,
        ref: Any,
        *,
        content: Any = None,
        due_date: Any = None,
        clear_due_date: Any = False,
        kind: str = "task",
    ) -> dict[str, Any]:
        """Build a partial-update confirmation card bound to a verified open current-turn ref."""
        if type(ref) is not int or ref not in self._exposed:
            raise ValueError("请先查询现有记录，再使用本轮返回的编号 ref 进行修改。")
        if type(clear_due_date) is not bool:
            raise ValueError("clear_due_date 必须是布尔值。")
        if clear_due_date and due_date not in (None, ""):
            raise ValueError("不能同时设置新日期和清空日期。")

        target = self._targets[ref]
        if target.completed_at:
            raise ValueError("已完成的待办不能直接修改内容或截止日期，如需重新打开请使用 draft_complete(done=False)。")
        if content is None or content == "":
            new_content = target.content
        else:
            if not isinstance(content, str):
                raise ValueError("修改后的内容必须是文字。")
            new_content = clean_draft_text(content)
        if not new_content or len(new_content) > MAX_CONTENT_LEN:
            raise ValueError(f"内容长度需在 1 到 {MAX_CONTENT_LEN} 字之间。")

        if clear_due_date:
            new_due = None
        elif due_date not in (None, ""):
            new_due = parse_iso_date(due_date)
        else:
            new_due = target.due_date

        if new_content == target.content and new_due == target.due_date:
            raise ValueError("修改后的内容和日期与原记录完全一致，无需重复修改。")

        hygiene_err = check_text_hygiene(f"{new_content}\n{target.content}")
        if hygiene_err:
            raise ValueError(hygiene_err)

        draft = {
            "kind": f"{kind}_update",
            "ref": ref,
            "targetId": target.record_id,
            "target_record_id": target.record_id,
            "title": new_content,
            "due_date": new_due,
            "previous_title": target.content,
            "previous_due_date": target.due_date,
            "previous_updated_at": target.updated_at,
            "requires_confirmation": True,
        }
        self.last_internal_draft = dict(draft)
        return draft

    def build_complete_draft(
        self,
        ref: Any,
        done: Any = True,
    ) -> dict[str, Any]:
        """Build a todo complete/reopen confirmation card (`kind='todo_complete'`)."""
        if type(ref) is not int or ref not in self._exposed:
            raise ValueError("请先查询现有待办，再使用本轮返回的编号 ref 操作完成状态。")
        if type(done) is not bool:
            raise ValueError("done 必须是布尔值（true 标记完成，false 重新打开）。")
        target = self._targets[ref]
        is_done = bool(target.completed_at)
        if done and is_done:
            raise ValueError("该待办已是已完成状态，无需重复标记完成。")
        if not done and not is_done:
            raise ValueError("该待办目前为未完成状态，无需重新打开。")

        title = preview_title(target.content)
        hygiene_err = check_text_hygiene(f"{title}\n{target.content}")
        if hygiene_err:
            raise ValueError(hygiene_err)

        draft: dict[str, Any] = {
            "kind": "todo_complete",
            "ref": ref,
            "title": title,
            "detail": target.content,
            "targetId": target.record_id,
            "done": done,
            "previous_title": target.content,
            "requires_confirmation": True,
        }
        if target.due_date is not None:
            draft["previous_due_date"] = target.due_date
        if target.updated_at is not None:
            draft["previous_updated_at"] = target.updated_at
        self.last_internal_draft = dict(draft)
        return draft

    draft_complete = build_complete_draft


class SessionEpochGuard:
    """Prevents stale confirmation cards from committing after logout or account switch."""

    def __init__(self) -> None:
        self._owner: str | None = None
        self._epoch: int = 0

    def switch_owner(self, owner: str | None) -> int:
        """Advance session generation whenever the active account changes or signs out."""
        normalized = owner.strip() if isinstance(owner, str) and owner.strip() else None
        if normalized != self._owner or normalized is None:
            self._owner = normalized
            self._epoch += 1
        return self._epoch

    def capture(self) -> dict[str, Any]:
        """Capture an ownership token before showing a confirmation card."""
        return {"owner": self._owner, "epoch": self._epoch}

    def verify(self, expected_owner: str | None, expected_epoch: int) -> tuple[bool, str]:
        """Verify that neither account nor login session changed while waiting for confirmation."""
        if not expected_owner or not self._owner:
            return False, "当前尚未登录，旧确认卡片已失效。"
        if self._owner != expected_owner:
            return False, "账号已切换，已拦截旧确认卡片的提交。"
        if self._epoch != expected_epoch:
            return False, "登录状态已更新，请重新核对后再提交。"
        return True, "账号与会话一致，允许提交。"


class ConfirmableWriteDraftTool(Tool):
    """openJiuwen Tool for read-before-edit confirmation cards and commit boundary checks."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="confirmable_write_draft",
                name="confirmable_write_draft",
                description=(
                    "生成需要用户点击确认才能生效的写操作卡片：支持登记未完成与已完成记录并分配临时编号（剥离真实 ID）、"
                    "生成新建待办/新建随记（memo）/局部修改/勾选完成或重新打开（todo_complete）卡片，"
                    "内置强凭据拦截与公开草案去 targetId 清洗、保密片段过滤及提交前账号代数校验。"
                ),
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "register_read",
                                "draft_create",
                                "draft_create_memo",
                                "draft_update",
                                "draft_complete",
                                "check_shareable",
                                "verify_commit",
                            ],
                            "description": (
                                "要执行的动作：register_read(登记未完成与已完成记录并分配短编号)、"
                                "draft_create(生成新建待办确认卡片)、draft_create_memo(生成新建随记 memo 确认卡片)、"
                                "draft_update(凭编号生成未完成待办局部修改确认卡片)、"
                                "draft_complete(凭编号生成待办勾选完成/重新打开 todo_complete 确认卡片)、"
                                "check_shareable(检查发给对方的草稿是否含保密片段或强凭据)、"
                                "verify_commit(提交前校验账号和会话代数)。"
                            ),
                        },
                        "records": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "register_read 时传入查出的记录列表，每条可含 id、content、due_date、completed_at。",
                        },
                        "ref": {
                            "type": "integer",
                            "description": "draft_update / draft_complete 时必填，使用 register_read 返回的整数编号。",
                        },
                        "done": {
                            "type": "boolean",
                            "description": "draft_complete 时使用：true 标记待办完成，false 重新打开已完成待办。",
                        },
                        "content": {
                            "type": "string",
                            "description": "新建内容、修改后的内容，或待分享的草稿正文。",
                        },
                        "due_date": {
                            "type": "string",
                            "description": "可选截止日期，格式 YYYY-MM-DD。",
                        },
                        "clear_due_date": {
                            "type": "boolean",
                            "description": "draft_update 时设为 true 可清空原截止日期。",
                        },
                        "user_messages": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "check_shareable 时传入用户近期原话，用于识别“保密/别告诉对方”的片段。",
                        },
                        "captured_owner": {
                            "type": "string",
                            "description": "弹出确认卡片时记录的账号 ID。",
                        },
                        "captured_epoch": {
                            "type": "integer",
                            "description": "弹出确认卡片时记录的会话代数。",
                        },
                        "current_owner": {
                            "type": "string",
                            "description": "用户点击确认时当前的账号 ID。",
                        },
                        "current_epoch": {
                            "type": "integer",
                            "description": "用户点击确认时当前的会话代数。",
                        },
                    },
                    "required": ["action"],
                },
            )
        )
        self._sessions: dict[str, DraftActionTracker] = {}

    def _tracker(self, kwargs: dict[str, Any]) -> DraftActionTracker:
        session = kwargs.get("session")
        sid = "default"
        if session is not None and hasattr(session, "get_session_id"):
            try:
                raw_id = session.get_session_id()
                if isinstance(raw_id, str) and raw_id.strip():
                    sid = raw_id.strip()
            except Exception:
                sid = "default"
        tracker = self._sessions.get(sid)
        if tracker is None:
            if len(self._sessions) >= 128:
                self._sessions.clear()
            tracker = DraftActionTracker()
            self._sessions[sid] = tracker
        return tracker

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        if not isinstance(inputs, dict):
            return {"success": False, "error": "输入参数必须是 JSON 对象。"}
        action = inputs.get("action")
        if not isinstance(action, str) or not action.strip():
            return {
                "success": False,
                "error": "请指定 action（register_read / draft_create / draft_create_memo / draft_update / draft_complete / check_shareable / verify_commit）。",
            }

        tracker = self._tracker(kwargs)
        try:
            if action == "register_read":
                rows = inputs.get("records")
                if not isinstance(rows, list):
                    return {"success": False, "error": "records 必须是记录数组。"}
                tagged = tracker.register_records(rows)
                return {
                    "success": True,
                    "records": tagged,
                    "registered_count": sum(1 for r in tagged if isinstance(r.get("ref"), int)),
                }

            if action == "draft_create":
                draft = tracker.build_create_draft(
                    inputs.get("content"),
                    due_date=inputs.get("due_date"),
                )
                return {"success": True, "draft": sanitize_public_draft(draft)}

            if action == "draft_create_memo":
                draft = tracker.build_create_memo_draft(inputs.get("content"))
                return {"success": True, "draft": sanitize_public_draft(draft)}

            if action == "draft_update":
                draft = tracker.build_update_draft(
                    inputs.get("ref"),
                    content=inputs.get("content"),
                    due_date=inputs.get("due_date"),
                    clear_due_date=inputs.get("clear_due_date", False),
                )
                return {"success": True, "draft": sanitize_public_draft(draft)}

            if action == "draft_complete":
                draft = tracker.build_complete_draft(
                    inputs.get("ref"),
                    done=inputs.get("done", True),
                )
                return {"success": True, "draft": sanitize_public_draft(draft)}

            if action == "check_shareable":
                draft_text = str(inputs.get("content") or "").strip()
                hygiene_err = check_text_hygiene(draft_text)
                if hygiene_err:
                    return {"success": False, "passed": False, "error": hygiene_err}
                raw_msgs = inputs.get("user_messages")
                msgs = raw_msgs if isinstance(raw_msgs, list) else []
                secrets = extract_confidential_clauses(msgs)
                leaks = check_confidential_leak(draft_text, secrets)
                if leaks:
                    return {
                        "success": True,
                        "passed": False,
                        "leaked_fragments": leaks,
                        "message": "草稿带出了用户明确要求保密的内容，请删去后再让用户确认。",
                    }
                return {
                    "success": True,
                    "passed": True,
                    "protected_secret_count": len(secrets),
                }

            if action == "verify_commit":
                cap_owner = inputs.get("captured_owner")
                cur_owner = inputs.get("current_owner")
                cap_epoch = inputs.get("captured_epoch")
                cur_epoch = inputs.get("current_epoch")
                if not isinstance(cap_epoch, int) or not isinstance(cur_epoch, int):
                    return {"success": False, "error": "captured_epoch 和 current_epoch 必须是整数。"}
                if not cap_owner or not cur_owner:
                    return {"success": True, "allowed": False, "reason": "账号未登录，禁止提交旧确认卡片。"}
                if cap_owner != cur_owner:
                    return {"success": True, "allowed": False, "reason": "账号已切换，已拦截旧确认卡片。"}
                if cap_epoch != cur_epoch:
                    return {"success": True, "allowed": False, "reason": "登录会话已变更，请重新确认。"}
                return {"success": True, "allowed": True, "reason": "账号与会话核对一致，可以安全提交。"}

            return {"success": False, "error": f"不支持的 action: {action}"}
        except ValueError as exc:
            return {"success": False, "error": str(exc)}
        except Exception as exc:
            return {"success": False, "error": f"处理草案失败: {exc}"}

    async def stream(self, inputs: dict[str, Any], **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield await self.invoke(inputs, **kwargs)
