"""openJiuwen AgentRail & S3 Credential Firewall with bounded ReDoS timeout (v1.1.0)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re
import time
from typing import Any, Callable
import unicodedata

try:
    import regex as _regex_mod  # type: ignore
except ImportError:  # pragma: no cover - graceful stdlib fallback
    _regex_mod = None

try:
    from openjiuwen.core.single_agent.rail import AgentCallbackContext, AgentRail
except ImportError:  # pragma: no cover - allows standalone import without SDK
    AgentCallbackContext = Any  # type: ignore[misc, assignment]

    class AgentRail:  # type: ignore[no-redef]
        """Lightweight base fallback when openjiuwen is not installed."""


DEFAULT_TIMEOUT_MS: float = 150.0
DEFAULT_MAX_HITS: int = 256
REDACTION_MASK: str = "[REDACTED_CREDENTIAL]"
FAIL_CLOSED_MASK: str = "[REDACTED_ON_GUARD_TIMEOUT]"

_SENSITIVE_LOG_KEYS = frozenset({
    "api_key",
    "apikey",
    "authorization",
    "password",
    "passwd",
    "secret",
    "client_secret",
    "access_token",
    "refresh_token",
    "token",
    "ticket",
    "private_key",
})


def luhn_ok(raw: str) -> bool:
    """Verify a 16-19 digit bank card number with Luhn mod-10."""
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


def _compile(pattern: str, flags: int = 0) -> Any:
    engine = _regex_mod if _regex_mod is not None else re
    return engine.compile(pattern, flags)


_MULTILINE = _regex_mod.MULTILINE if _regex_mod is not None else re.MULTILINE
_IGNORECASE = _regex_mod.IGNORECASE if _regex_mod is not None else re.IGNORECASE


@dataclass(frozen=True)
class _Rule:
    name: str
    compiled: Any
    validator: Callable[[str], bool] | None = None


_SECRET_RULES: tuple[_Rule, ...] = (
    _Rule(
        "PEM_PRIVATE_KEY",
        _compile(
            r"-----BEGIN (?P<kind>(?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY)-----"
            r"(?:(?!-----BEGIN |-----END )[\s\S])*-----END (?P=kind)-----",
            _MULTILINE,
        ),
    ),
    _Rule("AWS_ACCESS_KEY", _compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])")),
    _Rule("ALIYUN_ACCESS_KEY", _compile(r"(?<![A-Za-z0-9])LTAI[0-9A-Za-z]{12,26}(?![A-Za-z0-9])")),
    _Rule("TENCENT_SECRET_ID", _compile(r"(?<![A-Za-z0-9])AKID[0-9A-Za-z]{16,40}(?![A-Za-z0-9])")),
    _Rule("GOOGLE_API_KEY", _compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])")),
    _Rule(
        "GITHUB_PAT",
        _compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{22,})(?![A-Za-z0-9])"),
    ),
    _Rule("SLACK_TOKEN", _compile(r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}(?![A-Za-z0-9])")),
    _Rule("OPENAI_STYLE_KEY", _compile(r"\bsk-[A-Za-z0-9_-]{16,256}\b")),
    _Rule(
        "JWT_TOKEN",
        _compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"),
    ),
    _Rule(
        "DB_CONNECTION_STRING",
        _compile(
            r"(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^\s:/]+:[^\s@]+@[^\s]+",
            _IGNORECASE | _MULTILINE,
        ),
    ),
    _Rule("BEARER_HEADER", _compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", _IGNORECASE)),
    _Rule(
        "INLINE_API_KEY",
        _compile(
            r"\b(?:api[_-]?key|authorization|client[_-]?secret|secret[_-]?key|password|passwd)\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{8,}['\"]?",
            _IGNORECASE,
        ),
    ),
    _Rule("EPHEMERAL_TICKET", _compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9_-]{32,}\b")),
    _Rule("BANK_CARD_LUHN", _compile(r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)"), validator=luhn_ok),
    _Rule(
        "ID_CARD_CN",
        _compile(
            r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![A-Za-z0-9_])"
        ),
        validator=cn_id_card_ok,
    ),
)


@dataclass(frozen=True)
class RedactionReport:
    clean_text: str
    redacted_count: int
    matched_rules: tuple[str, ...]
    fail_closed: bool = False


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    ordered = sorted(spans)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e:
            merged[-1] = (prev_s, max(prev_e, end))
        else:
            merged.append((start, end))
    return merged


def redact_credentials(
    text: str,
    *,
    timeout_ms: float = DEFAULT_TIMEOUT_MS,
    max_hits: int = DEFAULT_MAX_HITS,
) -> RedactionReport:
    """Scrub S3 credentials, API keys, Bearer headers, and tickets with fail-closed ReDoS guard."""
    raw = text or ""
    if not raw:
        return RedactionReport(clean_text="", redacted_count=0, matched_rules=(), fail_closed=False)
    if timeout_ms <= 0:
        return RedactionReport(
            clean_text=FAIL_CLOSED_MASK,
            redacted_count=1,
            matched_rules=("GUARD_TIMEOUT_FAIL_CLOSED",),
            fail_closed=True,
        )

    normalized = unicodedata.normalize("NFKC", raw)
    deadline = time.monotonic() + (float(timeout_ms) / 1000.0)
    spans: list[tuple[int, int]] = []
    matched_rules: list[str] = []

    for rule in _SECRET_RULES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return RedactionReport(
                clean_text=FAIL_CLOSED_MASK,
                redacted_count=max(1, len(spans)),
                matched_rules=("GUARD_TIMEOUT_FAIL_CLOSED",),
                fail_closed=True,
            )
        try:
            iterator = (
                rule.compiled.finditer(normalized, timeout=remaining)
                if _regex_mod is not None
                else rule.compiled.finditer(normalized)
            )
            for match in iterator:
                if time.monotonic() >= deadline:
                    raise TimeoutError
                token = match.group(0)
                if rule.validator is not None and not rule.validator(token):
                    continue
                spans.append(match.span())
                if rule.name not in matched_rules:
                    matched_rules.append(rule.name)
                if len(spans) > max_hits:
                    return RedactionReport(
                        clean_text=FAIL_CLOSED_MASK,
                        redacted_count=len(spans),
                        matched_rules=("GUARD_MAX_HITS_FAIL_CLOSED",),
                        fail_closed=True,
                    )
        except TimeoutError:
            return RedactionReport(
                clean_text=FAIL_CLOSED_MASK,
                redacted_count=max(1, len(spans)),
                matched_rules=("GUARD_TIMEOUT_FAIL_CLOSED",),
                fail_closed=True,
            )

    if not spans:
        return RedactionReport(clean_text=raw, redacted_count=0, matched_rules=(), fail_closed=False)

    merged = _merge_spans(spans)
    out: list[str] = []
    cursor = 0
    for start, end in merged:
        out.append(normalized[cursor:start])
        out.append(REDACTION_MASK)
        cursor = end
    out.append(normalized[cursor:])
    return RedactionReport(
        clean_text="".join(out),
        redacted_count=len(merged),
        matched_rules=tuple(matched_rules),
        fail_closed=False,
    )


def sanitize_log_payload(payload: Any, *, timeout_ms: float = DEFAULT_TIMEOUT_MS) -> Any:
    """Recursively scrub sensitive dict keys and S3 credential strings from structured logs."""
    if isinstance(payload, str):
        return redact_credentials(payload, timeout_ms=timeout_ms).clean_text
    if isinstance(payload, dict):
        clean: dict[Any, Any] = {}
        for k, v in payload.items():
            key_norm = str(k).strip().lower()
            if key_norm in _SENSITIVE_LOG_KEYS:
                clean[k] = REDACTION_MASK
            else:
                clean[k] = sanitize_log_payload(v, timeout_ms=timeout_ms)
        return clean
    if isinstance(payload, list):
        return [sanitize_log_payload(item, timeout_ms=timeout_ms) for item in payload]
    if isinstance(payload, tuple):
        return tuple(sanitize_log_payload(item, timeout_ms=timeout_ms) for item in payload)
    return payload


class CredentialRedactionRail(AgentRail):
    """openJiuwen AgentRail scrubbing accidental BYOK and S3 credential leaks with ReDoS guard."""

    def __init__(self, *, timeout_ms: float = DEFAULT_TIMEOUT_MS) -> None:
        super().__init__()
        self._timeout_ms = timeout_ms
        self.total_redactions = 0

    async def after_model_call(self, ctx: AgentCallbackContext) -> None:
        inputs = getattr(ctx, "inputs", None)
        response = getattr(inputs, "response", None) if inputs is not None else None
        if response is None:
            return
        content = getattr(response, "content", None)
        if isinstance(content, str) and content:
            report = redact_credentials(content, timeout_ms=self._timeout_ms)
            if report.redacted_count or report.fail_closed:
                self.total_redactions += report.redacted_count
                setattr(response, "content", report.clean_text)
