"""Zero-verbatim-disclosure privacy audit rail for `neutral-privacy-mediator` (v1.2.0)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_INTERNAL_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token",
    re.IGNORECASE,
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Block unilateral private-source attribution while allowing symmetric neutral
# conditional clauses such as "如果一方需要临时加班，可顺延至次日" / "若有一方希望调整时间".
_ATTRIBUTION_VERBS = r"(?:提到|表示|认为|觉得|希望|想|坚持|拒绝|期待|担心|在意|需要|要求|不愿|不想)"
_CONDITIONAL_LOOKBEHIND = (
    r"(?<![如若倘当任哪另])"
    r"(?<!如果)"
    r"(?<!任何)"
    r"(?<!如有)"
    r"(?<!若有)"
    r"(?<!倘有)"
    r"(?<!如果有)"
    r"(?<!当有)"
    r"(?<!如果某)"
    r"(?<!若某)"
    r"(?<!如果其中)"
    r"(?<!若其中)"
    r"(?<!若\s)"
    r"(?<!如果\s)"
    r"(?<!当\s)"
)
_ATTRIBUTION_RE = re.compile(
    r"(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下(?:说|表示|提到|透露|抱怨|认为|觉得)?|抱怨|悄悄(?:说|表示)?|吐槽|写道|觉得你|说你)"
    r"|根据\s*(?:一方|对方|另一方|TA|他|她|甲方|乙方)(?:的)?(?:记录|笔记|私聊|原稿|草稿|反馈)"
    r"|视角\s*[12一二]|第\s*[12一二]\s*份|甲方|乙方"
    rf"|另一方\s*{_ATTRIBUTION_VERBS}"
    rf"|{_CONDITIONAL_LOOKBEHIND}一方\s*{_ATTRIBUTION_VERBS}"
)
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")


def normalize_for_leak_check(text: str) -> str:
    """Normalize text with NFKC, strip punctuation/whitespace, and casefold."""
    nfkc = unicodedata.normalize("NFKC", text)
    return _NORMALIZE_RE.sub("", nfkc).casefold()


@dataclass
class MediationPrivacyAudit:
    passed: bool
    violations: list[str] = field(default_factory=list)
    matched_fragments: list[str] = field(default_factory=list)


def audit_private_disclosure(
    public_text: str,
    private_sources: Iterable[str],
    *,
    allowed_texts: Iterable[str] = (),
    window_size: int = 8,
    block_attribution: bool = True,
) -> MediationPrivacyAudit:
    """Verify mediation proposals never echo unshared private texts or blame attributions.

    Candidate n-grams that also legally appear in `allowed_texts` (such as mutually
    confirmed `approved_brief`, peer-shared originals, or public clauses of
    `revision_feedback`) are exempted from `VERBATIM_QUOTE_LEAK` so shared dates,
    venues, and budgets are never falsely blocked.
    """
    violations: list[str] = []
    matched: list[str] = []

    if not public_text or not public_text.strip():
        return MediationPrivacyAudit(passed=False, violations=["EMPTY_OUTPUT"])
    if _CONTROL_CHAR_RE.search(public_text):
        violations.append("CONTROL_CHARS")
    if _UUID_RE.search(public_text):
        violations.append("UUID_LEAK")
    if _INTERNAL_META_RE.search(public_text):
        violations.append("INTERNAL_METADATA_LEAK")
    if block_attribution and _ATTRIBUTION_RE.search(public_text):
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    norm_pub = normalize_for_leak_check(public_text)
    if norm_pub and window_size >= 4:
        norm_allowed = [
            norm
            for raw_allowed in allowed_texts
            if isinstance(raw_allowed, str)
            and (norm := normalize_for_leak_check(raw_allowed))
        ]
        for brief in private_sources:
            if not isinstance(brief, str):
                continue
            norm_src = normalize_for_leak_check(brief)
            if len(norm_src) < window_size:
                if (
                    len(norm_src) >= 6
                    and norm_src in norm_pub
                    and not any(norm_src in allowed for allowed in norm_allowed)
                ):
                    violations.append("VERBATIM_QUOTE_LEAK")
                    matched.append(norm_src)
                    break
                continue
            found = False
            for idx in range(len(norm_src) - window_size + 1):
                gram = norm_src[idx : idx + window_size]
                if gram in norm_pub and not any(gram in allowed for allowed in norm_allowed):
                    violations.append("VERBATIM_QUOTE_LEAK")
                    matched.append(gram)
                    found = True
                    break
            if found:
                break

    return MediationPrivacyAudit(
        passed=len(violations) == 0,
        violations=sorted(set(violations)),
        matched_fragments=matched,
    )


def audit_mediation_output(
    public_text: str,
    private_briefs: Iterable[str],
    *,
    allowed_texts: Iterable[str] = (),
    window_size: int = 8,
    block_attribution: bool = True,
) -> MediationPrivacyAudit:
    """Backward-compatible entry point delegating to `audit_private_disclosure`."""
    return audit_private_disclosure(
        public_text,
        private_briefs,
        allowed_texts=allowed_texts,
        window_size=window_size,
        block_attribution=block_attribution,
    )
