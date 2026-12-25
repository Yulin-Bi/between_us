"""Zero-plaintext PostgreSQL memory & privacy audit logger.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/audit/protected_audit_logger.py (_sanitize_detail)
- jiuwen_memory/common/type_def/audit.py (AuditEvent)

Design tailored for 知间（Between Us）:
- Enforces bounded detail payloads (<= 64 non-system keys, <= 256-char key names,
  <= 1024-char values).
- Matches sensitive key stems on the FULL key name BEFORE truncation so long keys
  cannot lose trailing sensitive markers.
- Exact-match allowlist for safe technical telemetry fields; never generalizes by
  suffix/prefix.
- Runs `has_credentials` fallback over every value (including allowlisted fields and
  nested structures) so credential plaintext can never reach PostgreSQL audit storage.
- Writes asynchronously via `supabase.rpc_as_admin("record_memory_audit", ...)` and
  degrades silently with a sanitized warning on failure (never blocks user requests).
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.rails.credential_guard import has_credentials

logger = logging.getLogger(__name__)

MAX_DETAIL_KEYS = 64
MAX_DETAIL_KEY_CHARS = 256
MAX_DETAIL_VALUE_CHARS = 1024
MAX_LIST_ITEMS = 32
MAX_NESTED_DEPTH = 2
TRUNCATED_SUFFIX = "...[truncated]"
REDACTED_VALUE = "[redacted]"

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

# Sensitive key stems matched case-insensitively on the FULL key name BEFORE truncation.
SENSITIVE_KEY_STEMS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "token",
    "password",
    "passwd",
    "passcode",
    "secret",
    "authorization",
    "credential",
    "private_key",
    "key_material",
    "key_hex",
    "key_b64",
    "root_key",
    "audit_key",
    "kdf",
    "content",
    "prompt",
    "query",
    "message",
    "headers",
    "cookie",
    "quote",
    "brief",
    "answer",
)

# Exact-match allowlist of known non-sensitive technical IDs / counters / rule codes.
# Never generalize to prefix/suffix matching (e.g. `raw_password_id` must still redact).
KNOWN_NON_SENSITIVE_FIELDS: frozenset[str] = frozenset(
    {
        "credential_id",
        "key_fp",
        "content_id",
        "token_count",
        "rule_ids",
        "categories",
        "violations",
        "scope",
        "count",
        "mode",
    }
)

# Server-authored system detail keys preserved outside the 64-key user budget.
SYSTEM_DETAIL_KEYS: frozenset[str] = frozenset({"decision", "request_id"})


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """Structured zero-plaintext audit event written to `private.memory_audit`."""

    operation: str
    actor_id: str | None = None
    memory_id: str | None = None
    purpose: str | None = None
    status: str = "ok"
    scope_type: str | None = None
    relationship_id: str | None = None
    layer: str | None = None
    decision: str | None = None
    reason_code: str | None = None
    request_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def _sanitize_key_name(name: str) -> str:
    clean = _CTRL_RE.sub("", name)
    if len(clean) > MAX_DETAIL_KEY_CHARS:
        return clean[:MAX_DETAIL_KEY_CHARS] + TRUNCATED_SUFFIX
    return clean


def _is_sensitive_key(full_name: str) -> bool:
    if full_name in KNOWN_NON_SENSITIVE_FIELDS:
        return False
    lowered = full_name.lower()
    return any(stem in lowered for stem in SENSITIVE_KEY_STEMS)


def _truncate_text(text: str, limit: int = MAX_DETAIL_VALUE_CHARS) -> str:
    if len(text) <= limit:
        return text
    if limit <= len(TRUNCATED_SUFFIX):
        return text[:limit]
    return text[: limit - len(TRUNCATED_SUFFIX)] + TRUNCATED_SUFFIX


def _sanitize_string(raw: str, *, limit: int = MAX_DETAIL_VALUE_CHARS) -> str:
    clean = _CTRL_RE.sub("", raw)
    # Run credential guard on the full string BEFORE truncation so secrets at the
    # tail cannot escape detection.
    if has_credentials(clean):
        return REDACTED_VALUE
    return _truncate_text(clean, limit=limit)


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return _sanitize_string(value)
    if isinstance(value, (list, tuple, set)):
        items: list[Any] = []
        seq = sorted(value, key=str) if isinstance(value, set) else value
        for idx, item in enumerate(seq):
            if idx >= MAX_LIST_ITEMS:
                break
            if isinstance(item, (bool, int)) and not isinstance(item, bool):
                items.append(item)
            elif isinstance(item, bool) or item is None:
                items.append(item)
            elif isinstance(item, Mapping) and depth < MAX_NESTED_DEPTH:
                items.append(_sanitize_mapping(item, depth=depth + 1))
            else:
                items.append(_sanitize_string(str(item), limit=256))
        return items
    if isinstance(value, Mapping):
        if depth < MAX_NESTED_DEPTH:
            return _sanitize_mapping(value, depth=depth + 1)
        return _sanitize_string(str(value))
    return _sanitize_string(str(value))


def _sanitize_mapping(detail: Mapping[Any, Any], *, depth: int = 0) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    consumed = 0
    for key, value in detail.items():
        name = key if isinstance(key, str) else str(key)
        if depth == 0 and name in SYSTEM_DETAIL_KEYS:
            safe[name] = _sanitize_value(value, depth=depth)
            continue
        if consumed >= MAX_DETAIL_KEYS:
            continue
        consumed += 1
        # Check sensitivity on the FULL original key name BEFORE truncation.
        if _is_sensitive_key(name):
            safe[_sanitize_key_name(name)] = REDACTED_VALUE
            continue
        safe[_sanitize_key_name(name)] = _sanitize_value(value, depth=depth)
    return safe


def sanitize_audit_detail(detail: Mapping[Any, Any] | None) -> dict[str, Any]:
    """Sanitize audit detail payload: <=64 keys, <=1024-char values, sensitive stems & credentials masked."""
    if not detail or not isinstance(detail, Mapping):
        return {}
    return _sanitize_mapping(detail, depth=0)


def _normalize_uuid(value: str | UUID | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return str(value)
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return str(UUID(cleaned))
    except ValueError:
        return None


async def record_audit_event(
    supabase: Any,
    *,
    operation: str,
    actor_id: str | UUID | None = None,
    memory_id: str | UUID | None = None,
    purpose: str | None = None,
    status: str = "ok",
    scope_type: str | None = None,
    relationship_id: str | UUID | None = None,
    layer: str | None = None,
    decision: str | None = None,
    reason_code: str | None = None,
    request_id: str | UUID | None = None,
    detail: Mapping[Any, Any] | None = None,
) -> str | None:
    """Sanitize and persist an audit event to `private.memory_audit` via `record_memory_audit`.

    Always degrades silently with a zero-PII warning on failure so auditing never
    blocks or disrupts user-facing requests.
    """
    if supabase is None or not hasattr(supabase, "rpc_as_admin"):
        return None
    clean_op = _CTRL_RE.sub("", str(operation or "")).strip()[:64]
    if not clean_op:
        return None
    clean_status = _CTRL_RE.sub("", str(status or "ok")).strip()[:64] or "ok"
    safe_detail = sanitize_audit_detail(detail)
    params = {
        "p_actor": _normalize_uuid(actor_id),
        "p_operation": clean_op,
        "p_memory_id": _normalize_uuid(memory_id),
        "p_purpose": _CTRL_RE.sub("", purpose).strip()[:64] if isinstance(purpose, str) and purpose.strip() else None,
        "p_status": clean_status,
        "p_scope_type": scope_type if scope_type in ("personal", "shared", "all", "admin", "system") else None,
        "p_relationship_id": _normalize_uuid(relationship_id),
        "p_layer": _CTRL_RE.sub("", layer).strip()[:32] if isinstance(layer, str) and layer.strip() else None,
        "p_decision": decision if decision in ("allow", "deny", "block", "observe", "degraded") else None,
        "p_reason_code": _CTRL_RE.sub("", reason_code).strip()[:64] if isinstance(reason_code, str) and reason_code.strip() else None,
        "p_request_id": _normalize_uuid(request_id),
        "p_detail": safe_detail,
    }
    try:
        result = await supabase.rpc_as_admin("record_memory_audit", params)
        return str(result) if isinstance(result, str) and result else None
    except Exception as exc:
        logger.warning(
            "Memory audit write degraded (op=%s, error=%s)",
            clean_op,
            type(exc).__name__,
        )
        return None
