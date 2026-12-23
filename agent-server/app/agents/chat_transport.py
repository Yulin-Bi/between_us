"""Adapters for the per-turn openJiuwen 0.1.22 model. No shared SDK mutation."""

from typing import Any

from openjiuwen.core.context_engine import TiktokenCounter
from openjiuwen.core.foundation.tool import LocalFunction
from openjiuwen.core.foundation.llm import AssistantMessage, UserMessage
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_context import build_window
from app.agents.chat_fact_review import FactReview, REVIEW_OUTPUT_LIMIT
from app.agents.chat_search import MAX_ACTIONS, ToolSequence
from app.llm_usage import observe_model


class WriteTool(LocalFunction):
    """Check JSON types before SDK validation can turn true into reference 1."""

    def __init__(self, original: LocalFunction):
        super().__init__(original.card, original.func)

    async def invoke(self, inputs, **kwargs):
        if not isinstance(inputs, dict) or type(inputs.get("ref", 0)) is not int:
            return {"accepted": False, "hint": "ref 应为本轮查到的整数编号。"}
        if type(inputs.get("whole", False)) is not bool:
            return {"accepted": False, "hint": "whole 只能填 true 或 false。"}
        schema = self.card.input_params
        if inputs.keys() - schema["properties"].keys() or set(schema.get("required", ())) - inputs.keys():
            return {"accepted": False, "hint": "仅使用工具定义中的参数。"}
        return await super().invoke(inputs, **kwargs)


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
    def __init__(self, fallback, sequence: ToolSequence | None = None, review: FactReview | None = None):
        self.fallback = fallback
        self.sequence = sequence
        self.review = review
        self.rounds = 0

    def apply_cached(self, params):
        return self.fallback.apply_cached(params)

    async def call(self, create, params, *, is_stream):
        # Let the model select and combine any tools registered for this turn.
        if self.sequence and self.sequence.read_failed:
            raise RuntimeError("MODEL_UNAVAILABLE: record access failed")
        self.rounds += 1
        if self.review and self.review.requested:
            if not self.review.ready or self.rounds > MAX_ACTIONS + 1:
                raise RuntimeError("MODEL_UNAVAILABLE: invalid review state")
            # Keep the current turn's client, authentication and usage observer.
            # No provider fallback attempts or tools on the single review call.
            params = {k: v for k, v in params.items() if k not in ("tools", "tool_choice")}
            key = "max_completion_tokens" if "max_completion_tokens" in params else "max_tokens"
            params[key] = min(params.get(key) or REVIEW_OUTPUT_LIMIT, REVIEW_OUTPUT_LIMIT)
            return await create(**plain_messages(params))
        if self.sequence and (self.sequence.stop or len(self.sequence.seen) >= MAX_ACTIONS
                              or self.rounds > MAX_ACTIONS):
            # Leave a complete generation for the answer after the last read.
            # The rail also rejects a tool returned by a noncompliant provider.
            self.sequence.answer_only = True
            params = {k: v for k, v in params.items() if k not in ("tools", "tool_choice")}
        elif not params.get("tools"):
            # Some providers reject even an automatic tool_choice without tools.
            params = {key: value for key, value in params.items() if key not in ("tools", "tool_choice")}
        return await self.fallback.call(create, plain_messages(params), is_stream=is_stream)


def prepare_model(agent, personal=None, *, sequence: ToolSequence | None = None, review: FactReview | None = None):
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
        client._chat_request_fallback = _PreparedChat(client._chat_request_fallback, sequence, review)
        observe_model(model, "personal" if personal is not None else "platform")
    elif review:
        review.disabled = True
