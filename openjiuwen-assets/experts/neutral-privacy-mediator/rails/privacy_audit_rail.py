"""Zero-verbatim-disclosure privacy audit rail for `neutral-privacy-mediator`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_INTERNAL_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token",
    re.IGNORECASE,
)
_ATTRIBUTION_RE = re.compile(
    r"(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|视角\s*[12一二]|(?:一方|另一方|甲方|乙方)\s*(?:提到|表示|希望|期待|担心|在意|需要|要求|不愿)"
)
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")


@dataclass
class MediationPrivacyAudit:
    passed: bool
    violations: list[str] = field(default_factory=list)
    matched_fragments: list[str] = field(default_factory=list)


def audit_mediation_output(
    public_text: str,
    private_briefs: Iterable[str],
    *,
    window_size: int = 8,
) -> MediationPrivacyAudit:
    """Verify mediation proposals never echo verbatim private briefs or blame attributions."""
    violations: list[str] = []
    matched: list[str] = []

    if not public_text or not public_text.strip():
        return MediationPrivacyAudit(passed=False, violations=["EMPTY_OUTPUT"])
    if _UUID_RE.search(public_text):
        violations.append("UUID_LEAK")
    if _INTERNAL_META_RE.search(public_text):
        violations.append("INTERNAL_METADATA_LEAK")
    if _ATTRIBUTION_RE.search(public_text):
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    norm_pub = _NORMALIZE_RE.sub("", public_text).lower()
    if norm_pub and window_size >= 4:
        for brief in private_briefs:
            if not isinstance(brief, str):
                continue
            norm_src = _NORMALIZE_RE.sub("", brief).lower()
            if len(norm_src) < window_size:
                if len(norm_src) >= 6 and norm_src in norm_pub:
                    violations.append("VERBATIM_QUOTE_LEAK")
                    matched.append(norm_src)
                    break
                continue
            for idx in range(len(norm_src) - window_size + 1):
                gram = norm_src[idx : idx + window_size]
                if gram in norm_pub:
                    violations.append("VERBATIM_QUOTE_LEAK")
                    matched.append(gram)
                    break
            if matched:
                break

    return MediationPrivacyAudit(
        passed=len(violations) == 0,
        violations=sorted(set(violations)),
        matched_fragments=matched,
    )
