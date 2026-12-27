"""Confidentiality checks for shareable chat drafts (wish cards / invitations).

Only protects clauses the user explicitly marked as confidential (e.g. "保密/别告诉对方").
Does not police ordinary tone, wording, or block drafts based on the user's own
non-confidential memos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.agents.negotiation_privacy import _DETAILS, confidential
from app.rails.privacy_firewall import audit_private_disclosure, normalize_for_leak_check

_HIDE = re.compile(
    r"(?:别|不想|不愿|不希望|不要|不能|不许|请勿|还?没(?:打算|准备好?))"
    r"(?:(?:让|叫)[^，。！？\n]{1,10}?(?:知道|看到|听说)|"
    r"(?:跟|和|向|对)[^，。！？\n]{1,10}?(?:讲|说|提及?)|"
    r"往[^，。！？]{0,10}(?:说|写|发)|放进[^，。！？]{0,10}(?:群|消息)|"
    r"写进[^，。！？]{0,10}(?:消息|群)|透露|泄露)"
)
_IDIOM_BIETI_DUO = re.compile(r"别提有?多(?!少|余)")
_CARD_REQUEST = re.compile(r"(?:心意卡|小邀请|卡片|起草|帮我写|帮我拟|发给|告诉(?:他|她|对方))")


def _private(text: str) -> bool:
    """True when text carries an explicit confidentiality/secrecy marker."""
    cleaned = _IDIOM_BIETI_DUO.sub("", text)
    return confidential(cleaned) or bool(_HIDE.search(cleaned))


def _has_unapproved_diary_leak(
    blob: str,
    private_diaries: list[str],
    public_message: str,
    *,
    window_size: int = 8,
) -> bool:
    """Block verbatim emotion-diary excerpts unless explicitly written by the user in public_message."""
    norm_blob = normalize_for_leak_check(blob)
    if not norm_blob:
        return False
    norm_public = normalize_for_leak_check(public_message) if public_message else ""
    for raw_diary in private_diaries:
        if not isinstance(raw_diary, str):
            continue
        norm_src = normalize_for_leak_check(raw_diary)
        if len(norm_src) < window_size:
            if len(norm_src) >= 6 and norm_src in norm_blob and norm_src not in norm_public:
                return True
            continue
        for idx in range(len(norm_src) - window_size + 1):
            gram = norm_src[idx : idx + window_size]
            if gram in norm_blob and gram not in norm_public:
                return True
    return False


def _confidential_fragments(text: str) -> list[str]:
    """Extract only the confidential sentence/clause so public card wording is not self-blocked."""
    fragments: list[str] = []
    sentences = [s.strip() for s in re.split(r"[。！？!?\n；;]+", text) if s.strip()]
    prev_sentence = ""
    for sentence in sentences:
        if _private(sentence):
            clauses = [c.strip() for c in re.split(r"[,，]+", sentence) if c.strip()]
            priv_clauses: list[str] = []
            for idx, clause in enumerate(clauses):
                if _private(clause):
                    # Only pull the preceding clause into secrets when this clause is a short
                    # back-reference ("这件事保密" / "别告诉对方") rather than a self-contained reason.
                    compact_clause = re.sub(r"[\s，。！？!?]+", "", clause)
                    back_ref = (
                        len(compact_clause) <= 12
                        or bool(re.search(r"这件事|那件事|前面|刚才|上面|这个|那个", compact_clause))
                    )
                    if idx > 0 and back_ref and not _CARD_REQUEST.search(clauses[idx - 1]):
                        priv_clauses.append(clauses[idx - 1])
                    priv_clauses.append(clause)
            snippet = "，".join(dict.fromkeys(priv_clauses)) or sentence
            # If the confidential sentence only points backwards ("这件事先保密"), protect the previous sentence too.
            if prev_sentence and len(snippet) <= 16 and not _CARD_REQUEST.search(prev_sentence):
                fragments.append(prev_sentence)
            fragments.append(snippet)
        prev_sentence = sentence
    return fragments


@dataclass(repr=False)
class OutgoingGuard:
    """Tracks explicitly confidential snippets and private emotion diaries so shareable drafts do not leak them."""

    secrets: list[str] = field(default_factory=list)
    private_diaries: list[str] = field(default_factory=list)
    public_message: str = ""

    @classmethod
    def prepare(cls, message: str, history: list[dict]) -> OutgoingGuard:
        secrets: list[str] = []
        users = [
            row["content"] for row in history
            if row.get("role") == "user" and isinstance(row.get("content"), str)
        ]
        for item in [*users, message]:
            if _private(item):
                for frag in _confidential_fragments(item):
                    if frag not in secrets:
                        secrets.append(frag)
        public_parts: list[str] = []
        for sentence in re.split(r"[。！？!?\n；;]+", message):
            s = sentence.strip()
            if not s:
                continue
            if not _private(s):
                public_parts.append(s)
            else:
                sec_joined = "\n".join(_confidential_fragments(s))
                for clause in re.split(r"[,，]+", s):
                    c = clause.strip()
                    if c and not _private(c) and c not in sec_joined:
                        public_parts.append(c)
        return cls(secrets=secrets, public_message="\n".join(public_parts))

    def protect_confidential(self, excerpt: str) -> None:
        """Only protect excerpts that explicitly state a confidentiality boundary."""
        if _private(excerpt):
            for frag in _confidential_fragments(excerpt):
                if frag not in self.secrets:
                    self.secrets.append(frag)

    def protect_diary(self, excerpt: str) -> None:
        """Keep private emotion diary entries read this turn out of shareable card drafts."""
        cleaned = (excerpt or "").strip()
        if cleaned and cleaned not in self.private_diaries:
            self.private_diaries.append(cleaned)

    def check_draft(self, title: str, detail: str, *, kind: str = "wish_card") -> str:
        """Check draft hygiene; enforce confidentiality & diary guards only on shareable cards."""
        blob = f"{title}\n{detail}".strip()
        if kind in ("todo", "todo_update", "memo", "todo_complete"):
            hygiene = audit_private_disclosure(blob, [], block_attribution=False)
            if not hygiene.passed:
                return "随记或待办草案包含无效字符或内部标识。"
            return ""
        audit = audit_private_disclosure(
            blob, self.secrets, window_size=6, block_attribution=True,
        )
        if not audit.passed:
            if "VERBATIM_QUOTE_LEAK" in audit.violations:
                return "草稿包含用户明确要求保密的片段，请删去保密内容后重试。"
            if "PRIVATE_ATTRIBUTION_LEAK" in audit.violations:
                return "草稿不应归因或提及私密来源，请用自然直接的表达。"
            return "草稿包含无效字符或内部标识。"
        if self.secrets:
            secret_blob = "\n".join(self.secrets)
            if any(
                p.search(secret_blob) and not p.search(self.public_message) and p.search(blob)
                for p in _DETAILS
            ):
                return "草稿可能泄露用户明确要求保密的敏感背景，请删去相关细节后重试。"
        if self.private_diaries:
            if _has_unapproved_diary_leak(
                blob, self.private_diaries, self.public_message, window_size=8,
            ):
                return "草稿包含情绪日记原文片段，请改写为适合向对方公开的简短表达。"
        return ""
