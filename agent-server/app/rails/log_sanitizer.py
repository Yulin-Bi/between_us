"""Business log sanitization filter and exception traceback redactor.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/log/privacy_filter.py (`SensitiveDataFilter`, `_redacted_exception_text`)

Preserves stack frame filenames, line numbers, function names, and exception class names
for debugging, while stripping exception messages (which may carry private user text,
prompts, or upstream provider payloads) and redacting S3 credentials from log lines.
"""

from __future__ import annotations

import logging
import sys
from types import TracebackType
from typing import Any

from app.rails.credential_guard import REDACTION_MASK, redact_credentials

LOG_MASK: str = REDACTION_MASK


class _ProtectedLogValue:
    """Explicit redaction marker whose str/repr never reveals the wrapped value."""

    __slots__ = ()

    def __str__(self) -> str:
        return LOG_MASK

    def __repr__(self) -> str:
        return LOG_MASK


_REDACTED_VALUE = _ProtectedLogValue()


def redact_for_log(value: Any) -> _ProtectedLogValue:
    """Mark any sensitive argument so it always renders as `[REDACTED]`."""
    del value
    return _REDACTED_VALUE


def sanitize_log_text(text: str) -> str:
    """Redact S3 credentials from log text while leaving normal diagnostics intact."""
    if not isinstance(text, str) or not text:
        return text
    return redact_credentials(text, mask=LOG_MASK)


def redact_exception_text(
    exc_or_type: BaseException | type[BaseException] | None,
    exc_traceback: TracebackType | None = None,
) -> str:
    """Format a traceback keeping file/line/function names while hiding exception message text."""
    if isinstance(exc_or_type, BaseException):
        exc_type: type[BaseException] | None = type(exc_or_type)
        tb = exc_traceback if exc_traceback is not None else exc_or_type.__traceback__
    else:
        exc_type = exc_or_type
        tb = exc_traceback

    type_name = getattr(exc_type, "__name__", "Exception")
    stack_lines: list[str] = []
    current = tb
    while current is not None:
        code = current.tb_frame.f_code
        stack_lines.append(
            f'  File "{code.co_filename}", line {current.tb_lineno}, in {code.co_name}\n'
        )
        current = current.tb_next
    if not stack_lines:
        return f"{type_name}: {LOG_MASK}"
    return f"Traceback (most recent call last):\n{''.join(stack_lines)}{type_name}: {LOG_MASK}"


def _resolve_arg(value: Any) -> Any:
    if isinstance(value, _ProtectedLogValue):
        return LOG_MASK
    if isinstance(value, BaseException):
        return type(value).__name__
    if isinstance(value, str):
        return sanitize_log_text(value)
    if isinstance(value, tuple):
        return tuple(_resolve_arg(item) for item in value)
    if isinstance(value, list):
        return [_resolve_arg(item) for item in value]
    if isinstance(value, dict):
        return {key: _resolve_arg(item) for key, item in value.items()}
    return value


class SensitiveDataFilter(logging.Filter):
    """Sanitize credentials, exception arguments, and tracebacks before formatting."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, _ProtectedLogValue):
                record.msg = LOG_MASK
                record.args = ()
            elif isinstance(record.msg, BaseException):
                record.msg = type(record.msg).__name__
                record.args = ()
            else:
                if record.args:
                    record.args = _resolve_arg(record.args)
                if isinstance(record.msg, str):
                    try:
                        rendered = record.msg % record.args if record.args else record.msg
                        record.msg = sanitize_log_text(rendered)
                        record.args = ()
                    except Exception:
                        record.msg = sanitize_log_text(record.msg)
                else:
                    record.msg = _resolve_arg(record.msg)

            if record.exc_info:
                if record.exc_info is True:
                    exc_type, _, exc_tb = sys.exc_info()
                elif isinstance(record.exc_info, tuple) and len(record.exc_info) == 3:
                    exc_type, _, exc_tb = record.exc_info
                else:
                    exc_type, exc_tb = Exception, None
                record.exc_info = (exc_type, Exception(LOG_MASK), exc_tb)
                record.exc_text = redact_exception_text(exc_type, exc_tb)
            elif record.exc_text:
                record.exc_text = sanitize_log_text(record.exc_text)
        except Exception:
            # Fail closed: never emit an unsanitized record if filtering fails.
            return False
        return True


class _SanitizingNullHandler(logging.NullHandler):
    """Runs SensitiveDataFilter in-place on propagated child logger records before root handlers."""

    def handle(self, record: logging.LogRecord) -> bool:
        return bool(self.filter(record))


_SENSITIVE_DATA_FILTER = SensitiveDataFilter()
_SANITIZING_HANDLER = _SanitizingNullHandler()
_SANITIZING_HANDLER.addFilter(_SENSITIVE_DATA_FILTER)


def install_log_sanitizer(target: logging.Logger | logging.Handler | str = "app") -> SensitiveDataFilter:
    """Idempotently attach `SensitiveDataFilter` to a logger (including descendants) or handler."""
    if isinstance(target, str):
        obj: logging.Logger | logging.Handler = logging.getLogger(target)
    else:
        obj = target
    if _SENSITIVE_DATA_FILTER not in obj.filters:
        obj.addFilter(_SENSITIVE_DATA_FILTER)
    if isinstance(obj, logging.Logger) and _SANITIZING_HANDLER not in obj.handlers:
        obj.addHandler(_SANITIZING_HANDLER)
    return _SENSITIVE_DATA_FILTER
