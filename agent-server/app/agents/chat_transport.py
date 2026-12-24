"""Adapters for the per-turn openJiuwen 0.1.22 model. No shared SDK mutation."""

import re
from typing import Any

from openjiuwen.core.context_engine import TiktokenCounter
from openjiuwen.core.foundation.tool import LocalFunction
from openjiuwen.core.foundation.llm import AssistantMessage, UserMessage
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_context import build_window
from app.agents.chat_search import MAX_ACTIONS, ToolSequence
from app.llm_usage import observe_model


def _drop_empty_optionals(inputs: dict, schema: dict) -> dict:
    """Treat empty strings on non-required fields as omitted so standard JSON Schema patterns don't trip LLMs."""
    required = set(schema.get("required", ()))
    props = schema.get("properties", {})
    cleaned = {}
    for key, value in inputs.items():
        if key not in required and key in props and value == "":
            continue
        cleaned[key] = value
    return cleaned


class ReadTool(LocalFunction):
    """Normalize empty optional strings before openJiuwen's Pydantic pattern check."""

    def __init__(self, original: LocalFunction):
        super().__init__(original.card, original.func)

    async def invoke(self, inputs, **kwargs):
        if isinstance(inputs, dict):
            inputs = _drop_empty_optionals(inputs, self.card.input_params)
        return await super().invoke(inputs, **kwargs)


class WriteTool(LocalFunction):
    """Check JSON types before SDK validation can turn true into reference 1."""

    def __init__(self, original: LocalFunction):
        super().__init__(original.card, original.func)

    async def invoke(self, inputs, **kwargs):
        if not isinstance(inputs, dict) or type(inputs.get("ref", 0)) is not int:
            return {"accepted": False, "error": "ref 应为本轮查到的整数编号。"}
        if "content" in inputs and not isinstance(inputs["content"], str):
            return {"accepted": False, "error": "content 必须是文字。"}
        schema = self.card.input_params
        if inputs.keys() - schema["properties"].keys() or set(schema.get("required", ())) - inputs.keys():
            return {"accepted": False, "error": "仅使用工具定义中的参数。"}
        cleaned = _drop_empty_optionals(inputs, schema)
        return await super().invoke(cleaned, **kwargs)


class DraftTool(LocalFunction):
    """Guard draft tool types & optional dates before SDK validation can coerce booleans."""

    def __init__(self, original: LocalFunction):
        super().__init__(original.card, original.func)

    async def invoke(self, inputs, **kwargs):
        if not isinstance(inputs, dict):
            return {"draft_created": False, "error": "参数格式无效。"}
        schema = self.card.input_params
        props = schema["properties"]
        if "ref" in props and "ref" in inputs and type(inputs["ref"]) is not int:
            return {"draft_created": False, "error": "ref 须为本轮 read_my_memos 返回的整数 todo_ref。"}
        if "clear_due_date" in props and "clear_due_date" in inputs and type(inputs["clear_due_date"]) is not bool:
            return {"draft_created": False, "error": "clear_due_date 只能填 true 或 false。"}
        if inputs.keys() - props.keys() or set(schema.get("required", ())) - inputs.keys():
            return {"draft_created": False, "error": "仅使用工具定义中的必填与可选参数。"}
        cleaned = _drop_empty_optionals(inputs, schema)
        if "kind" in props and "enum" in props["kind"] and cleaned.get("kind") not in props["kind"]["enum"]:
            return {"draft_created": False, "error": "不支持的草案类型。"}
        if "due_date" in props and cleaned.get("due_date") is not None:
            due = cleaned["due_date"]
            if not isinstance(due, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due.strip()):
                return {"draft_created": False, "error": "截止日期须为合法的 YYYY-MM-DD 格式。"}
            cleaned["due_date"] = due.strip()
        return await super().invoke(cleaned, **kwargs)


def wrap_read_tool(original):
    return ReadTool(original) if isinstance(original, LocalFunction) else original


def wrap_draft_tool(original):
    return DraftTool(original) if isinstance(original, LocalFunction) else original


def wrap_write_tool(original):
    return WriteTool(original) if isinstance(original, LocalFunction) else original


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
    if messages:
        counter.count_messages(messages)
    return window, messages, counter


def plain_messages(params: dict[str, Any]) -> dict[str, Any]:
    """Skip the OpenAI SDK's recursive TypedDict conversion for plain JSON."""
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
    def __init__(self, fallback, sequence: ToolSequence | None = None):
        self.fallback = fallback
        self.sequence = sequence
        self.rounds = 0

    def apply_cached(self, params):
        return self.fallback.apply_cached(params)

    async def call(self, create, params, *, is_stream):
        if self.sequence and self.sequence.read_failed:
            raise RuntimeError("MODEL_UNAVAILABLE: record access failed")
        self.rounds += 1
        if self.sequence and (self.sequence.stop or len(self.sequence.seen) >= MAX_ACTIONS
                              or self.rounds > MAX_ACTIONS):
            # Leave a complete final generation for the answer after the action limit.
            self.sequence.answer_only = True
            params = {k: v for k, v in params.items() if k not in ("tools", "tool_choice")}
        elif not params.get("tools"):
            params = {key: value for key, value in params.items() if key not in ("tools", "tool_choice")}
        return await self.fallback.call(create, plain_messages(params), is_stream=is_stream)


def prepare_model(agent, personal=None, *, sequence: ToolSequence | None = None):
    model = agent.get_llm()
    client = getattr(model, "_client", None)
    if personal is not None:
        if not isinstance(client, OpenAIModelClient):
            raise RuntimeError("Personal model transport unavailable")
        client.model_client_config.use_shared_llm_http_client = False
        default_timeout = client.model_client_config.timeout
        client._create_async_openai_client = lambda timeout=None: personal.client(
            timeout=default_timeout if timeout is None else timeout
        )
    if isinstance(client, OpenAIModelClient) and hasattr(client, "_chat_request_fallback"):
        client._chat_request_fallback = _PreparedChat(client._chat_request_fallback, sequence)
        observe_model(model, "personal" if personal is not None else "platform")
