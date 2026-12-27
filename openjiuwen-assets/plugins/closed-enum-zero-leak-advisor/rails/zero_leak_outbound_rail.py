"""openJiuwen Rail preventing private raw text leakage across `closed_enum` and `authorized_deidentified` modes (v1.1.0)."""

from __future__ import annotations

from collections.abc import Sequence
import importlib.util
import json
from pathlib import Path
import re
from typing import Any, Literal

try:
    from openjiuwen.harness.rails.base import DeepAgentRail
except Exception:  # pragma: no cover - fallback when harness extras are absent
    from openjiuwen.core.single_agent.rail import AgentRail as DeepAgentRail

PLUGIN_VERSION = "1.1.0"

_ALLOWED_ACTIONS = frozenset(
    {"offer_company", "give_space", "light_activity", "gentle_check_in", "none"}
)
_ALLOWED_TONES = frozenset({"gentle", "brief"})
_PRIVATE_MARKER_RE = re.compile(
    r"请保密|不要外传|别告诉对方|别让对方知道|免打扰|勿扰|私密日记原文"
)

_CACHED_TOOL_MODULE: Any | None = None


def _load_tool_module() -> Any:
    global _CACHED_TOOL_MODULE
    if _CACHED_TOOL_MODULE is not None:
        return _CACHED_TOOL_MODULE
    tool_path = Path(__file__).resolve().parents[1] / "tools" / "zero_leak_advisor_tool.py"
    spec = importlib.util.spec_from_file_location("_zero_leak_advisor_tool_internal", tool_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load sibling tool module at {tool_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _CACHED_TOOL_MODULE = mod
    return mod


class ZeroLeakOutboundRail(DeepAgentRail):
    """Dual-mode rail guarding outbound prompts and post-LLM advice outputs.

    - `mode="closed_enum"` (default, 100% v1.0.0 compatible): redacts private markers before
      outbound model calls and rejects any non-enum / extra-key replies.
    - `mode="authorized_deidentified"`: additionally enforces the 4-layer output privacy
      firewall on `{title, suggestion}` replies and fails closed to `should_suggest=False`
      on any credential/UUID/verbatim/private-detail/attribution violation.
    """

    def __init__(
        self,
        *,
        mode: Literal["closed_enum", "authorized_deidentified"] = "closed_enum",
        sender_raw_notes: Sequence[str] | None = None,
        sender_pref_texts: Sequence[str] | None = None,
        sender_mem_texts: Sequence[str] | None = None,
        shared_memory_texts: Sequence[str] | None = None,
        recent_advice_titles: Sequence[str] | None = None,
    ) -> None:
        super().__init__()
        if mode not in ("closed_enum", "authorized_deidentified"):
            raise ValueError(f"Unsupported mode: {mode}")
        self.mode = mode
        self._sender_raw_notes = list(sender_raw_notes or ())
        self._sender_pref_texts = list(sender_pref_texts or ())
        self._sender_mem_texts = list(sender_mem_texts or ())
        self._shared_memory_texts = list(shared_memory_texts or ())
        self._recent_advice_titles = list(recent_advice_titles or ())
        self._agent: Any | None = None
        self.blocked_outbound_count: int = 0
        self.rejected_output_count: int = 0
        self.last_violations: list[str] = []

    def init(self, agent: Any) -> None:
        self._agent = agent

    def uninit(self, agent: Any) -> None:
        self._agent = None

    async def before_model_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        messages = getattr(inputs, "messages", None) if inputs is not None else None
        if not isinstance(messages, list):
            return
        for msg in messages:
            content = getattr(msg, "content", None)
            if isinstance(content, str) and _PRIVATE_MARKER_RE.search(content):
                self.blocked_outbound_count += 1
                setattr(
                    msg,
                    "content",
                    json.dumps(
                        {"should_suggest": False, "reason": "private_note_redacted_locally"},
                        ensure_ascii=False,
                    ),
                )

    async def after_model_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        response = getattr(inputs, "response", None) if inputs is not None else None
        if response is None:
            return
        content = getattr(response, "content", None)
        if not isinstance(content, str) or not content.strip():
            return
        stripped = content.strip()
        if not stripped.startswith("{"):
            return
        try:
            parsed = json.loads(stripped)
        except ValueError:
            return
        if not isinstance(parsed, dict) or "should_suggest" not in parsed:
            return

        category = parsed.get("category")
        tone = parsed.get("tone", "gentle")
        self.last_violations = []

        if self.mode == "closed_enum":
            extra_keys = set(parsed.keys()) - {"should_suggest", "category", "tone"}
            if (
                extra_keys
                or not isinstance(parsed.get("should_suggest"), bool)
                or category not in _ALLOWED_ACTIONS
                or tone not in _ALLOWED_TONES
            ):
                self.rejected_output_count += 1
                self.last_violations = ["CLOSED_ENUM_SCHEMA_VIOLATION"]
                setattr(
                    response,
                    "content",
                    json.dumps({"should_suggest": False, "category": "none"}, ensure_ascii=False),
                )
            return

        # `authorized_deidentified` mode: allow title & suggestion only if 4-layer privacy audit passes
        allowed_keys = {"should_suggest", "category", "tone", "title", "suggestion"}
        extra_keys = set(parsed.keys()) - allowed_keys
        if (
            extra_keys
            or not isinstance(parsed.get("should_suggest"), bool)
            or category not in _ALLOWED_ACTIONS
            or tone not in _ALLOWED_TONES
        ):
            self.rejected_output_count += 1
            self.last_violations = ["SCHEMA_VIOLATION"]
            setattr(
                response,
                "content",
                json.dumps({"should_suggest": False, "category": "none"}, ensure_ascii=False),
            )
            return

        if not parsed["should_suggest"]:
            return

        tool_mod = _load_tool_module()
        audit = tool_mod.audit_deidentified_output(
            title=str(parsed.get("title") or ""),
            suggestion=str(parsed.get("suggestion") or ""),
            sender_raw_notes=self._sender_raw_notes,
            sender_pref_texts=self._sender_pref_texts,
            sender_mem_texts=self._sender_mem_texts,
            shared_memory_texts=self._shared_memory_texts,
            recent_advice_titles=self._recent_advice_titles,
            attempt=2,
        )
        if not audit["passed"]:
            self.rejected_output_count += 1
            self.last_violations = list(audit["violations"])
            setattr(
                response,
                "content",
                json.dumps(audit["fail_closed_fallback"], ensure_ascii=False),
            )
