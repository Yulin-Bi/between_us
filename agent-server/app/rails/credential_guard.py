"""S3-only strong credential firewall with bounded regex timeout (ReDoS guard).

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/security/privacy/privacy_impl/static_privacy_classifier.py
- jiuwen_memory/common/security/privacy/privacy_impl/rule_patterns.py
- jiuwen_memory/common/security/privacy/privacy_impl/regex.py

Design tailored for 知间（Between Us）:
- Enforces zero-credential persistence by detecting S3 strong credentials (cloud keys,
  PEM private keys, JWTs, DB URIs with passwords, Bearer tokens >= 12 chars, Luhn-valid
  bank cards, checksum-valid 18-digit CN ID cards, delimited key-value credentials, and
  Chinese spoken credential assignments).
- Deliberately allows everyday personal facts (phone numbers, emails, license plates,
  passport/ticket numbers like G20261225, names, addresses, dates, amounts, and bare
  discussion words such as "密码箱", "token 真便宜", "《不能说的秘密》secret").
- Uses `regex` with a shared per-call deadline budget (default 150ms) and hit capacity
  cap; both timeout and capacity overflow fail closed.
- Detection records NEVER retain matched credential plaintext — only rule_id, category,
  and span offsets.
"""

from __future__ import annotations

import time
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Callable, Sequence

import regex

DEFAULT_TIMEOUT_MS: float = 150.0
DEFAULT_MAX_HITS: int = 256
REDACTION_MASK: str = "[REDACTED]"
FAIL_CLOSED_MASK: str = "[REDACTED_ON_GUARD_TIMEOUT]"


def luhn_ok(raw: str) -> bool:
    """Normalize spaces/hyphens and verify a 16-19 digit card number with Luhn mod-10."""
    digits = raw.replace(" ", "").replace("-", "")
    if not 16 <= len(digits) <= 19 or any(ch not in "0123456789" for ch in digits):
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch) * (2 if idx % 2 else 1)
        total += val - 9 if val > 9 else val
    return total % 10 == 0


def id_card_ok(raw: str) -> bool:
    """Validate an 18-digit Chinese resident ID card (calendar date + ISO 7064 MOD 11-2)."""
    if len(raw) != 18 or any(ch not in "0123456789" for ch in raw[:17]):
        return False
    if raw[-1] not in "0123456789Xx":
        return False
    try:
        year = int(raw[6:10])
        month = int(raw[10:12])
        day = int(raw[12:14])
        if not 1800 <= year <= 2099:
            return False
        date(year, month, day)
    except ValueError:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(raw[:17], weights))
    return "10X98765432"[total % 11] == raw[-1].upper()


_EXPLANATORY_CN_PREFIX_RE = regex.compile(
    r"^(?:敏感|隐私|私密|机密|不能|不会|不可|不得|不应|不要|无需|不用|不许|不准|不允许|不建议|不支持|不保存|不存储"
    r"|用来|用于|一次性|必填|选填|加密|属于|允许|请在|请到|请前往|请先|见设置|在设置"
    r"|由系统|会自动|仅限|仅供|只用于|绝不|严禁)"
)
_LENGTH_SPEC_CN_RE = regex.compile(r"^\d+位(?:数|数字|字符|密码|验证码|口令|以上|以下|以内)$")
_ASCII_CRED_CHAR_RE = regex.compile(r"[A-Za-z0-9]")


def _strip_cn_wrappers(value: str) -> str:
    return value.strip().lstrip("「『【《“”‘’*(").rstrip("」』】》“”‘’*)")


def credential_value_ok(raw: str) -> bool:
    """Reject purely CJK metaphors/prose and Chinese safety explanations on spoken/kv rules."""
    cleaned = _strip_cn_wrappers(raw)
    if not cleaned:
        return False
    if _EXPLANATORY_CN_PREFIX_RE.match(cleaned):
        return False
    if _LENGTH_SPEC_CN_RE.match(cleaned):
        return False
    # Real passwords/PINs/OTPs/API keys in spoken or key=value form contain ASCII letters or digits;
    # purely CJK values such as "慢慢生活" / "早睡" / "请在模型设置里填写" are prose or metaphors.
    if not _ASCII_CRED_CHAR_RE.search(cleaned):
        return False
    return True


def mnemonic_value_ok(raw: str) -> bool:
    """Detect English or Chinese mnemonic word-lists while ignoring safety explanations."""
    cleaned = _strip_cn_wrappers(raw)
    if not cleaned:
        return False
    if _EXPLANATORY_CN_PREFIX_RE.match(cleaned):
        return False
    if _LENGTH_SPEC_CN_RE.match(cleaned):
        return False
    if not regex.search(r"[A-Za-z0-9\u4e00-\u9fff]", cleaned):
        return False
    return True


_VALIDATORS: dict[str, Callable[[str], bool]] = {
    "luhn": luhn_ok,
    "id_card_cn": id_card_ok,
    "credential_value": credential_value_ok,
    "mnemonic_value": mnemonic_value_ok,
}


@dataclass(frozen=True, slots=True)
class CredentialRule:
    """Static definition of an S3 credential detection rule."""

    rule_id: str
    category: str
    pattern: str
    flags: int = regex.MULTILINE
    group: str | int = 0
    validator: str | None = None


@dataclass(frozen=True, slots=True)
class CompiledCredentialRule:
    definition: CredentialRule
    compiled: regex.Pattern[str]


@dataclass(frozen=True, slots=True)
class CredentialDetection:
    """Matched credential span metadata. Never stores the matched secret text."""

    rule_id: str
    category: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class CredentialScanResult:
    """Aggregated scan result. Never retains raw secret fragments."""

    has_credential: bool
    detections: tuple[CredentialDetection, ...] = ()
    fail_closed: bool = False
    reason: str = ""

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(sorted({d.rule_id for d in self.detections}))

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(sorted({d.category for d in self.detections}))


S3_CREDENTIAL_RULES: tuple[CredentialRule, ...] = (
    CredentialRule(
        rule_id="pem_private_key",
        category="credential.private_key",
        pattern=(
            r"-----BEGIN (?P<kind>(?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY)-----"
            r"(?:(?!-----BEGIN |-----END )[\s\S])*"
            r"-----END (?P=kind)-----"
        ),
    ),
    CredentialRule(
        rule_id="pem_private_key_header",
        category="credential.private_key",
        pattern=r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY-----",
    ),
    CredentialRule(
        rule_id="aws_access_key",
        category="credential.aws_key",
        pattern=r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])",
    ),
    CredentialRule(
        rule_id="aliyun_access_key",
        category="credential.aliyun_key",
        pattern=r"(?<![A-Za-z0-9])LTAI[0-9A-Za-z]{12,26}(?![A-Za-z0-9])",
    ),
    CredentialRule(
        rule_id="tencent_secret_id",
        category="credential.tencent_key",
        pattern=r"(?<![A-Za-z0-9])AKID[0-9A-Za-z]{16,40}(?![A-Za-z0-9])",
    ),
    CredentialRule(
        rule_id="openai_compatible_key",
        category="credential.api_key",
        pattern=r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])",
    ),
    CredentialRule(
        rule_id="github_pat",
        category="credential.github_pat",
        pattern=r"(?<![A-Za-z0-9])(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{22,})(?![A-Za-z0-9])",
    ),
    CredentialRule(
        rule_id="google_api_key",
        category="credential.google_api_key",
        pattern=r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])",
    ),
    CredentialRule(
        rule_id="slack_token",
        category="credential.slack_token",
        pattern=r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}(?![A-Za-z0-9])",
    ),
    CredentialRule(
        rule_id="jwt_token",
        category="credential.jwt",
        pattern=r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])",
    ),
    CredentialRule(
        rule_id="db_connection_string",
        category="credential.db_conn",
        pattern=r"(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^\s:/]+:[^\s@]+@[^\s]+",
        flags=regex.IGNORECASE | regex.MULTILINE,
    ),
    CredentialRule(
        rule_id="bearer_token",
        category="credential.bearer",
        pattern=r"\bBearer\s+(?P<value>[A-Za-z0-9._~+/-]{12,}=*)",
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
    ),
    CredentialRule(
        rule_id="bank_card_luhn",
        category="credential.bank_card",
        pattern=r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)",
        validator="luhn",
    ),
    CredentialRule(
        rule_id="id_card_cn",
        category="credential.id_card_cn",
        pattern=(
            r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}"
            r"(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![A-Za-z0-9_])"
        ),
        validator="id_card_cn",
    ),
    CredentialRule(
        rule_id="kv_credential_double_quoted",
        category="credential.labeled",
        pattern=(
            r'(?<![A-Za-z0-9_])(?:api[_ -]?key|(?:access|refresh|auth|session|bearer)[_ -]?token'
            r'|token|password|passwd|passcode|client[_ -]?secret|secret[_ -]?key|secret'
            r'|private[_ -]?key|pin|otp|cvv|cvc)["\']?\s*[:=]\s*"(?P<value>(?:\\.|[^"\\])+)"'
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
    ),
    CredentialRule(
        rule_id="kv_credential_single_quoted",
        category="credential.labeled",
        pattern=(
            r"(?<![A-Za-z0-9_])(?:api[_ -]?key|(?:access|refresh|auth|session|bearer)[_ -]?token"
            r"|token|password|passwd|passcode|client[_ -]?secret|secret[_ -]?key|secret"
            r"|private[_ -]?key|pin|otp|cvv|cvc)[\"']?\s*[:=]\s*'(?P<value>(?:\\.|[^'\\])+)'"
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
    ),
    CredentialRule(
        rule_id="kv_credential_value",
        category="credential.labeled",
        pattern=(
            r"(?<![A-Za-z0-9_])(?:api[_ -]?key|(?:access|refresh|auth|session|bearer)[_ -]?token"
            r"|token|password|passwd|passcode|client[_ -]?secret|secret[_ -]?key|secret"
            r"|private[_ -]?key|pin|otp|cvv|cvc)[\"']?\s*[:=]\s*(?![\"'])"
            r"(?P<value>[^\s\"',;，；。！？!?}]+)"
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
        validator="credential_value",
    ),
    CredentialRule(
        rule_id="en_spoken_credential",
        category="credential.spoken",
        pattern=(
            r"\b(?:password|passwd|passcode|pin(?:\s+code)?|otp|cvv|cvc)"
            r"\s+is\s+[\"']?(?P<value>[^\s\"',;，；。！？!?]{3,64})[\"']?"
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
    ),
    CredentialRule(
        rule_id="cn_spoken_credential",
        category="credential.spoken_cn",
        pattern=(
            r"(?:密码|密钥|口令|验证码|动态码|安全码|私钥"
            r"|(?<![A-Za-z])(?:pin\s*码?|otp|cvv|cvc)(?![A-Za-z]))"
            r"\s*(?:是|为|[:=])\s*(?!啥|什么|多少|哪[个些里]?)"
            r"(?P<value>[^\s，,。！？!?;；\"'】）)]+)"
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
        validator="credential_value",
    ),
    CredentialRule(
        rule_id="cn_spoken_mnemonic",
        category="credential.spoken_cn",
        pattern=(
            r"助记词\s*(?:是|为|[:=])\s*(?!啥|什么|多少|哪[个些里]?)"
            r"(?P<value>[^\s，,。！？!?;；\"'】）)]+)"
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
        validator="mnemonic_value",
    ),
    CredentialRule(
        rule_id="cn_code_adjacent",
        category="credential.spoken_cn",
        pattern=(
            r"(?:验证码|动态码|安全码|口令|密码"
            r"|(?<![A-Za-z])(?:pin\s*码?|otp|cvv|cvc)(?![A-Za-z]))"
            r"[\s,，:=]+(?P<value>(?=[A-Za-z0-9!@#$%^&*._-]*\d)[A-Za-z0-9!@#$%^&*._-]{4,32})"
            r"(?![A-Za-z0-9])"
        ),
        flags=regex.IGNORECASE | regex.MULTILINE,
        group="value",
    ),
)


def compile_rules(rules: Sequence[CredentialRule]) -> tuple[CompiledCredentialRule, ...]:
    compiled: list[CompiledCredentialRule] = []
    for rule in rules:
        pat = regex.compile(rule.pattern, rule.flags)
        if rule.validator is not None and rule.validator not in _VALIDATORS:
            raise ValueError(f"Unknown credential validator: {rule.validator}")
        compiled.append(CompiledCredentialRule(rule, pat))
    return tuple(compiled)


_COMPILED_S3_RULES: tuple[CompiledCredentialRule, ...] = compile_rules(S3_CREDENTIAL_RULES)


class CredentialGuard:
    """Bounded S3 credential detector with shared per-call deadline and fail-closed semantics."""

    def __init__(
        self,
        rules: Sequence[CredentialRule] | None = None,
        *,
        timeout_ms: float = DEFAULT_TIMEOUT_MS,
        max_hits: int = DEFAULT_MAX_HITS,
    ) -> None:
        if timeout_ms <= 0:
            raise ValueError("timeout_ms must be positive")
        if max_hits <= 0:
            raise ValueError("max_hits must be positive")
        self._compiled = _COMPILED_S3_RULES if rules is None else compile_rules(rules)
        self._timeout_ms = float(timeout_ms)
        self._max_hits = int(max_hits)

    def scan(
        self,
        text: str,
        *,
        timeout_ms: float | None = None,
        max_hits: int | None = None,
    ) -> CredentialScanResult:
        if not isinstance(text, str) or not text:
            return CredentialScanResult(has_credential=False)

        budget_ms = self._timeout_ms if timeout_ms is None else float(timeout_ms)
        cap = self._max_hits if max_hits is None else int(max_hits)
        if budget_ms <= 0:
            return CredentialScanResult(
                has_credential=True,
                detections=(
                    CredentialDetection(
                        rule_id="regex_timeout_fail_closed",
                        category="credential.guard_fail_closed",
                        start=0,
                        end=0,
                    ),
                ),
                fail_closed=True,
                reason="timeout",
            )

        normalized = unicodedata.normalize("NFKC", text)
        deadline = time.monotonic() + (budget_ms / 1000.0)
        hits: list[CredentialDetection] = []

        for entry in self._compiled:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return CredentialScanResult(
                    has_credential=True,
                    detections=(
                        CredentialDetection(
                            rule_id="regex_timeout_fail_closed",
                            category="credential.guard_fail_closed",
                            start=0,
                            end=0,
                        ),
                    ),
                    fail_closed=True,
                    reason="timeout",
                )
            try:
                for match in entry.compiled.finditer(normalized, timeout=remaining):
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    group = entry.definition.group
                    start, end = match.span(group)
                    if start < 0 or end <= start:
                        continue
                    validator_name = entry.definition.validator
                    if validator_name is not None:
                        if not _VALIDATORS[validator_name](match.group(group)):
                            continue
                    hits.append(
                        CredentialDetection(
                            rule_id=entry.definition.rule_id,
                            category=entry.definition.category,
                            start=start,
                            end=end,
                        )
                    )
                    if len(hits) > cap:
                        return CredentialScanResult(
                            has_credential=True,
                            detections=tuple(hits[:cap]),
                            fail_closed=True,
                            reason="capacity_exceeded",
                        )
            except TimeoutError:
                return CredentialScanResult(
                    has_credential=True,
                    detections=(
                        CredentialDetection(
                            rule_id="regex_timeout_fail_closed",
                            category="credential.guard_fail_closed",
                            start=0,
                            end=0,
                        ),
                    ),
                    fail_closed=True,
                    reason="timeout",
                )

        if not hits:
            return CredentialScanResult(has_credential=False)
        return CredentialScanResult(has_credential=True, detections=tuple(hits))

    def has_credentials(self, text: str, *, timeout_ms: float | None = None) -> bool:
        return self.scan(text, timeout_ms=timeout_ms).has_credential

    def redact(
        self,
        text: str,
        *,
        mask: str = REDACTION_MASK,
        timeout_ms: float | None = None,
    ) -> str:
        if not isinstance(text, str) or not text:
            return text
        result = self.scan(text, timeout_ms=timeout_ms)
        if not result.has_credential:
            return text
        if result.fail_closed:
            return FAIL_CLOSED_MASK

        normalized = unicodedata.normalize("NFKC", text)
        spans = sorted((d.start, d.end) for d in result.detections if d.end > d.start)
        if not spans:
            return FAIL_CLOSED_MASK

        merged: list[tuple[int, int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                prev_start, prev_end = merged[-1]
                merged[-1] = (prev_start, max(prev_end, end))
            else:
                merged.append((start, end))

        parts: list[str] = []
        cursor = 0
        for start, end in merged:
            parts.append(normalized[cursor:start])
            parts.append(mask)
            cursor = end
        parts.append(normalized[cursor:])
        return "".join(parts)


DEFAULT_CREDENTIAL_GUARD = CredentialGuard()


def scan_credentials(
    text: str,
    *,
    timeout_ms: float = DEFAULT_TIMEOUT_MS,
    max_hits: int = DEFAULT_MAX_HITS,
) -> CredentialScanResult:
    """Scan text for S3 strong credentials with shared timeout budget and fail-closed safety."""
    return DEFAULT_CREDENTIAL_GUARD.scan(text, timeout_ms=timeout_ms, max_hits=max_hits)


def has_credentials(text: str, *, timeout_ms: float = DEFAULT_TIMEOUT_MS) -> bool:
    """Return True if text contains any S3 strong credential (or scan fails closed)."""
    return DEFAULT_CREDENTIAL_GUARD.has_credentials(text, timeout_ms=timeout_ms)


def redact_credentials(
    text: str,
    *,
    mask: str = REDACTION_MASK,
    timeout_ms: float = DEFAULT_TIMEOUT_MS,
) -> str:
    """Replace all S3 credential spans with `mask`, failing closed on timeout."""
    return DEFAULT_CREDENTIAL_GUARD.redact(text, mask=mask, timeout_ms=timeout_ms)
