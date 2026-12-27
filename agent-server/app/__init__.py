"""知间（Between Us）openJiuwen Python Agent Server."""

import json
import logging

from openjiuwen.core.common.logging import LogEventType
from openjiuwen.core.common.logging.log_config import configure_log_config, get_log_config_snapshot


def _sdk_diagnostic(record: logging.LogRecord) -> bool:
    """Keep SDK diagnostics, never workflow payloads, provider messages or tracebacks."""
    if record.levelno < logging.WARNING:
        return False
    diagnostic = {"file": record.filename, "line": record.lineno}
    try:
        event = json.loads(record.msg)
        diagnostic["event_type"] = LogEventType(event["event_type"]).value
        code = int(event.get("error_code"))
        if -1 <= code <= 999999:
            diagnostic["error_code"] = code
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass  # Plain or unknown diagnostics still have a level and call site.
    record.msg = json.dumps(diagnostic)
    record.args = ()
    record.exc_info = record.exc_text = record.stack_info = None
    return True


# openJiuwen 0.1.22 emits full workflow inputs/outputs at INFO. The default
# backend uses these named stdlib loggers for both console and file handlers.
configure_log_config({**get_log_config_snapshot(), "level": "WARNING"})
for _name in (
    "workflow", "graph", "session", "llm", "memory", "retrieval", "context_engine",
    "interface", "common", "prompt_builder", "store", "tool",
):
    logging.getLogger(_name).addFilter(_sdk_diagnostic)

# Sanitize S3 credentials and exception payload messages across all `app.*` business loggers.
from app.rails.log_sanitizer import install_log_sanitizer as _install_log_sanitizer

_install_log_sanitizer("app")
