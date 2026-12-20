"""Adapters for the per-turn openJiuwen 0.1.22 model. No shared SDK mutation."""

from typing import Any

from openjiuwen.core.context_engine import TiktokenCounter
from openjiuwen.core.foundation.llm import AssistantMessage, UserMessage
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_context import build_window
from app.llm_usage import observe_model


class TurnCounter(TiktokenCounter):
    """Cache the SDK's exact formatted counts only during this authorized turn."""

    def __init__(self):
        super().__init__("gpt-4")
        self._counts: dict[str, int] = {}

    def count(self, text: str, *, model: str = "", **kwargs) -> int:
        cached = self._counts.get(text)
        if cached is not None:
            return cached
        value = super().count(text, model=model, **kwargs)
        self._counts[text] = value
        return value


def prepare_history(history, query, expanded):
    window = build_window(history, query, expanded)
    messages = [
        (UserMessage if role == "user" else AssistantMessage)(content=text)
        for role, text in window.messages
    ]
    counter = TurnCounter()
    # Run both the initial budgeting and SDK-specific formatting off the loop.
    if messages:
        counter.count_messages(messages)
    return window, messages, counter


def plain_messages(params: dict[str, Any]) -> dict[str, Any]:
    """Skip the OpenAI SDK's recursive TypedDict conversion for plain JSON.

    At this point openJiuwen has already applied the provider transforms.
    extra_body merges *after* typed conversion. Keep tool/multimodal requests
    and any future fields on the normal path, and never alter the trace input.
    """
    rows = params.get("messages")
    extra = params.get("extra_body") or {}
    if not isinstance(rows, list) or len(rows) < 16 or not isinstance(extra, dict) or "messages" in extra:
        return params
    for row in rows:
        if (not isinstance(row, dict) or row.get("role") not in ("user", "assistant", "system")
                or row.keys() - {"role", "content", "reasoning_content"}
                or not isinstance(row.get("content"), str)
                or not isinstance(row.get("reasoning_content", ""), str)):
            return params
    return {**params, "messages": [], "extra_body": {**extra, "messages": rows}}


class _PreparedChat:
    def __init__(self, fallback, pending_reads: list[str] | None = None):
        self.fallback = fallback
        self.pending_reads = pending_reads
        self.last_required = None

    def apply_cached(self, params):
        return self.fallback.apply_cached(params)

    async def call(self, create, params, *, is_stream):
        # Only a successful, scoped tool execution clears a required read.
        # The adapter belongs to this turn, never to the pooled HTTP client.
        if self.pending_reads:
            name = self.pending_reads[0]
            if self.last_required == name and params["messages"][-1]["role"] == "tool":
                raise RuntimeError("MODEL_UNAVAILABLE: requested read failed")
            self.last_required = name
            params = {**params, "tool_choice": {"type": "function", "function": {"name": name}}}
        elif not params.get("tools"):
            # Some providers reject even an automatic tool_choice without tools.
            params = {key: value for key, value in params.items() if key not in ("tools", "tool_choice")}
        return await self.fallback.call(create, plain_messages(params), is_stream=is_stream)


def prepare_model(agent, personal=None, *, pending_reads: list[str] | None = None):
    model = agent.get_llm()
    client = getattr(model, "_client", None)
    if personal is not None:
        if not isinstance(client, OpenAIModelClient):
            raise RuntimeError("Personal model transport unavailable")
        # A fresh SDK model belongs to exactly one turn. Never touch its
        # process-wide connection pool for a personal request.
        client.model_client_config.use_shared_llm_http_client = False
        default_timeout = client.model_client_config.timeout
        client._create_async_openai_client = lambda timeout=None: personal.client(
            timeout=default_timeout if timeout is None else timeout
        )
    if isinstance(client, OpenAIModelClient) and hasattr(client, "_chat_request_fallback"):
        client._chat_request_fallback = _PreparedChat(client._chat_request_fallback, pending_reads)
        observe_model(model, "personal" if personal is not None else "platform")
