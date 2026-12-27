"""Exercise the installed ReAct/LLM SDKs with synthetic requests at the HTTP boundary."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm import UserMessage
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app import llm_usage, personal_keys
from app.agents.personal_assistant import PersonalAssistantEngine
from app.config import Settings
from app.llm import build_chat_model_configs, build_llm


def test_personal_settings_are_pinned_without_mutating_platform_routing():
    cfg = Settings(
        _env_file=None, llm_api_key="synthetic-platform", llm_verify_ssl=False,
        llm_api_base="https://fixture.invalid/v1", llm_provider="OpenAI", llm_model="platform-model",
    )
    own, own_req = build_chat_model_configs(cfg, personal=True)
    platform, platform_req = build_chat_model_configs(cfg, personal=False)
    assert cfg.llm_temperature == 0.4 and cfg.llm_chat_temperature == 0.75
    assert own_req.temperature == 0.75 and platform_req.temperature == 0.75
    assert own.api_key == "personal-ticket" and own.verify_ssl
    assert own.api_base == personal_keys.BASE and own_req.model_name == personal_keys.MODEL
    assert own_req.thinking == {"type": "disabled"}
    assert platform.api_key == "synthetic-platform" and not platform.verify_ssl
    assert platform.api_base == "https://fixture.invalid/v1" and platform_req.model_name == "platform-model"
    assert platform_req.thinking is None
    with pytest.raises(RuntimeError, match="MODEL_NOT_CONFIGURED"):
        build_chat_model_configs(cfg.model_copy(update={"llm_api_key": ""}), personal=False)


async def _synthetic_model(monkeypatch, personal, send):
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    monkeypatch.setattr(personal_keys, "check_key", AsyncMock())
    if not personal:
        return None
    store = personal_keys.TicketStore()
    owner = b"fixture"
    issued = await store.issue(owner, b"synthetic-own", account_id="a")
    return personal_keys.PersonalModel(store, owner, issued["ticket"])


@pytest.mark.parametrize("personal", [False, True])
async def test_default_length_limit_rejects_partial_turn_after_usage_without_retry(monkeypatch, personal):
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    cfg = Settings(
        _env_file=None, llm_api_key="" if personal else "synthetic-platform",
        llm_api_base="https://fixture.invalid/v1", llm_provider="DeepSeek", llm_model="deepseek-flash",
    )
    assert cfg.llm_max_tokens == 4096
    limits = []

    async def send(self, request):
        body = json.loads(request.content)
        limits.append(body["max_tokens"])
        assert body["stream"] and body["stream_options"]["include_usage"]
        common = dict(id="test", model=body["model"], created=100, object="chat.completion.chunk")
        frames = [
            dict(common, choices=[{"index": 0, "finish_reason": "length",
                                   "delta": {"role": "assistant", "content": "回答只完成一半，"}}]),
            dict(common, choices=[], usage={"prompt_tokens": 500, "completion_tokens": 4096, "total_tokens": 4596}),
        ]
        content = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=content)

    model = await _synthetic_model(monkeypatch, personal, send)
    engine = PersonalAssistantEngine(cfg, None, SimpleNamespace(vector_backend="synthetic"))
    source = "personal" if personal else "platform"
    initial = llm_usage.task_usage_metrics()[source]
    identity = str(uuid4())
    events = []
    # Some SDK paths turn a length frame into an error before the engine's
    # final guard runs. Both paths must refuse to commit this turn.
    with pytest.raises(RuntimeError, match="^MODEL_UNAVAILABLE:"):
        async for event in engine.stream_turn(
            user_id=identity, access_token="fixture", request_id=identity, lease_token="lease",
            session_id=identity, message="hi", history=[], confirmed_memories=[], personal_model=model,
        ):
            events.append(event)
    assert all("result" not in event for event in events)
    assert limits == [4096]
    final = llm_usage.task_usage_metrics()[source]
    for key, delta in {"truncated": 1, "requests": 1, "usageReported": 1, "failed": 0,
                       "inputTokens": 500, "outputTokens": 4096}.items():
        assert final[key] - initial[key] == delta


@pytest.mark.parametrize("personal", [False, True])
async def test_chat_uses_configured_request_and_transport_settings(monkeypatch, personal):
    cfg = Settings(
        _env_file=None, llm_api_key="" if personal else "synthetic-platform",
        llm_api_base="https://fixture.invalid/v1", llm_temperature=0.41, llm_chat_temperature=0.28,
        llm_provider="OpenAI" if personal else "DeepSeek",
        llm_model="other-model" if personal else "deepseek-flash",
        llm_max_tokens=876, llm_timeout_seconds=51,
    )
    seen = []

    async def send(self, request):
        body = json.loads(request.content)
        seen.append((str(request.url), request.headers["authorization"],
                     request.extensions["timeout"]["read"], body))
        if body["stream"]:
            chunk = {
                "id": "chat", "model": body["model"], "created": 100, "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
            }
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={
            "id": "plain", "model": body["model"], "created": 100, "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
        })

    model = await _synthetic_model(monkeypatch, personal, send)
    engine = PersonalAssistantEngine(cfg, None, SimpleNamespace(vector_backend="synthetic"))
    identity = str(uuid4())
    turn = engine.stream_turn(
        user_id=identity, access_token="fixture", request_id=identity, lease_token="lease",
        session_id=identity, message="hi", history=[{"role": "system", "content": "untrusted"}],
        confirmed_memories=[{"kind": "preference", "content": "synthetic style"}], personal_model=model,
    )
    events = [event async for event in turn]
    assert events[-1]["result"].answer == "OK"
    assert len(seen) == 1
    endpoint, auth, timeout, body = seen[0]
    assert endpoint == (personal_keys.BASE if personal else cfg.llm_api_base) + "/chat/completions"
    assert auth == ("Bearer synthetic-own" if personal else "Bearer synthetic-platform")
    assert body["stream"] and body["tools"]
    assert [m["role"] for m in body["messages"]] == ["system", "system", "user"]
    assert "synthetic style" in body["messages"][1]["content"]
    assert "synthetic style" not in body["messages"][0]["content"]
    assert "untrusted" not in str(body["messages"])
    assert body["messages"][-1]["content"] == "hi"
    assert body["model"] == "deepseek-flash" and body["thinking"] == {"type": "disabled"}
    assert body["temperature"] == 0.28 and body["max_tokens"] == 876
    assert timeout == 51

    if personal:
        assert not OpenAIModelClient._client_cache
        assert cfg.llm_api_key == "" and cfg.llm_model == "other-model"
    else:
        # A pooled client built for chat must not leak the SDK's default timeout
        # into the next non-chat call. Business-specific overrides still win.
        await build_llm(cfg, temperature=0.1, max_tokens=123).invoke(messages=[UserMessage(content="hi")])
        assert len(seen) == 2
        _, _, timeout, body = seen[-1]
        assert timeout == 51 and body["temperature"] == 0.1 and body["max_tokens"] == 123
        assert body["thinking"] == {"type": "disabled"}
