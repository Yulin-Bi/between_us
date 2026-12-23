"""Offline, synthetic credentials. No upstream traffic."""
import asyncio
import time
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app import personal_keys as keys
from app.agents.chat_transport import plain_messages, prepare_history
from app.agents.personal_assistant import PersonalAssistantEngine
from app.foreground_ai import AIBusy
from tests.test_chat_integrity import setup_chat, settings
from tests.test_foreground_ai import capacity, client, until

SECRET = b"sk-synthetic-owner-not-a-real-key"


async def test_fair_queues_share_budget_and_cancel_handoffs():
    gate = capacity(1, 2)
    release = await gate.acquire()
    tasks = []
    for personal in (True, False, False, True):
        tasks.append(asyncio.create_task(gate.acquire(chat=True, personal=personal)))
        await until(lambda: gate.snapshot()["waiting"] == len(tasks))
    with pytest.raises(AIBusy):
        await gate.acquire(chat=True, personal=True)
    release()
    for idx in (1, 0, 2, 3):
        done, _ = await asyncio.wait([t for t in tasks if not t.done()], timeout=1,
                                     return_when=asyncio.FIRST_COMPLETED)
        assert done == {tasks[idx]}
        tasks[idx].result()()
    assert gate.snapshot()["peak_active"] == 1 and not gate.busy
    release = await gate.acquire()
    a = asyncio.create_task(gate.acquire(chat=True))
    b = asyncio.create_task(gate.acquire(chat=True, personal=True))
    await until(lambda: gate.snapshot()["waiting"] == 2)
    release()
    a.cancel()
    await asyncio.gather(a, return_exceptions=True)
    (await asyncio.wait_for(b, 1))()
    assert not gate.busy


def test_json_fast_path_preserves_plain_fields_and_falls_back_for_tools():
    rows = [{"role": "assistant", "content": str(i), "reasoning_content": ""} for i in range(18)]
    original = {"messages": rows, "extra_body": {"thinking": {"type": "disabled"}}}
    updated = plain_messages(original)
    assert updated["messages"] == [] and updated["extra_body"]["messages"] == original["messages"]
    assert updated["extra_body"]["thinking"] == original["extra_body"]["thinking"]
    assert "messages" not in original["extra_body"]
    rows[0]["tool_calls"] = []
    assert plain_messages(original) is original


def test_counts_scoped_to_one_history():
    history = [{"role": "assistant", "content": "你好世界" * 120}]
    window, messages, count = prepare_history(history, "hi", False)
    first = count.count_messages(messages)
    assert count.count_messages(messages) == first and window.messages[0][1] == history[0]["content"]
    assert not prepare_history([], "hi", False)[2]._counts


async def test_ciphertext_binding_revocation_and_expiry(monkeypatch):
    monkeypatch.setattr(keys, "check_key", AsyncMock())
    store = keys.TicketStore()
    owner = b"a"
    ticket = (await store.issue(owner, SECRET, account_id="a"))["ticket"]
    assert SECRET.decode() not in ticket and store.open(owner, ticket) == SECRET
    for other, value in [(b"b", ticket), (owner, ticket[:-6] + "aaaaaa"), (owner, "bad")]:
        with pytest.raises(HTTPException):
            store.open(other, value)
    store.revoke(b"b", ticket)
    assert store.open(owner, ticket) == SECRET
    store.revoke(owner, ticket)
    with pytest.raises(HTTPException):
        store.open(owner, ticket)
    value = (await store.issue(owner, SECRET, account_id="a"))["ticket"]
    store.entries[value.split(".")[0]].deadline = time.monotonic() - 1
    with pytest.raises(HTTPException):
        store.open(owner, value)


async def test_account_ticket_budget_keeps_recent_sessions_and_separate_owners(monkeypatch):
    store = keys.TicketStore()
    monkeypatch.setattr(keys, "check_key", AsyncMock())
    monkeypatch.setattr(keys, "MAX_TICKETS", 17)

    async def connect(account, session):
        owner = keys.binding(account, session)
        issued = await store.issue(owner, SECRET, account_id=account)
        return owner, issued["ticket"]

    other = await connect("b", "device-0")
    tabs = [await connect("a", f"device-{i}") for i in range(16)]
    assert store.open(*tabs[0]) == SECRET
    obsolete = store.entries[tabs[1][1].split(".")[0]].timer
    with pytest.raises(HTTPException):
        store.open(other[0], tabs[1][1])
    with pytest.raises(HTTPException) as full:
        await connect("c", "device-0")
    assert full.value.status_code == 503 and not obsolete.cancelled()
    new = await connect("a", "device-16")
    assert obsolete.cancelled() and len(store.entries) == 17
    with pytest.raises(HTTPException) as expired:
        store.open(*tabs[1])
    assert expired.value.detail == "KEY_EXPIRED"
    for pair in [other, new, tabs[0], *tabs[2:]]:
        assert store.open(*pair) == SECRET
        store.revoke(*pair)
    assert not store.entries and not store._recent


async def test_key_validation_failure_preserves_connection_and_ttl_frees_budget(monkeypatch):
    store = keys.TicketStore()
    monkeypatch.setattr(keys, "check_key", AsyncMock())
    monkeypatch.setattr(keys, "TICKETS_PER_ACCOUNT", 1)
    monkeypatch.setattr(keys, "TTL", 0)
    issued = await store.issue(b"session", SECRET, account_id="a")
    ident = issued["ticket"].split(".")[0]
    monkeypatch.setattr(keys, "check_key", AsyncMock(side_effect=HTTPException(400, "KEY_INVALID")))
    with pytest.raises(HTTPException):
        await store.issue(b"new", SECRET, account_id="a")
    assert ident in store.entries
    await until(lambda: not store.entries)
    assert not store._recent


async def test_http_ticket_invalid_or_revoked_never_falls_back(monkeypatch):
    async def stream(**params):
        assert params["personal_model"].check() is None
        from app.agents.personal_assistant import PersonalChatResult
        yield {"type": "result", "result": PersonalChatResult(answer="hello")}

    app, body, calls = setup_chat(stream)
    url = "/v1/personal-agent"
    async with client(app) as http:
        bad = await http.post(url + "/key", content="secret", headers={"Content-Type": "text/plain"})
        assert bad.status_code == 400 and "secret" not in bad.text
        monkeypatch.setattr(keys, "check_key", AsyncMock())
        check = await http.post(url + "/key", content=SECRET, headers={"Content-Type": "text/plain"})
        assert check.status_code == 200 and SECRET.decode() not in check.text
        data = {"ticket": check.json()["ticket"]}
        assert (await http.post(url + "/own", json=body)).status_code == 422
        assert (await http.post(url + "/own", json={**body, **data})).status_code == 200
        assert "ticket" not in str(calls) and SECRET.decode() not in str(calls)
        assert (await http.post(url + "/key/remove", json=data)).status_code == 200
        assert (await http.post(url + "/own", json={**body, **data})).status_code == 409
        assert app.state.runtime.supabase.rpc_as_user.await_count == 1


async def test_real_sdk_routes_each_key_without_global_cache(monkeypatch, caplog):
    from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient
    import json
    from types import SimpleNamespace
    seen = []

    async def send(self, request):
        assert request.url == httpx.URL(keys.BASE + "/chat/completions")
        body = json.loads(request.content)
        assert body["model"] == keys.MODEL and body["stream"]
        rows = body["messages"]
        assert len(rows) == 44 and [m["role"] for m in rows[:2]] == ["system", "system"]
        assert rows[-2]["role"] == "system" and "续聊" in rows[-2]["content"]
        assert rows[-1]["role"] == "user"
        n = rows[-1]["content"].split("-")[-1]
        assert [m["content"] for m in rows[2:-2]] == [f"turn {n}/{i}" for i in range(40)]
        assert "沟通偏好" in rows[1]["content"]
        seen.append((request.headers["authorization"], body["messages"][-1]["content"]))
        stream = ('data: {"id":"t","model":"deepseek-flash","created":100,'
                  '"object":"chat.completion.chunk","choices":[{"index":0,"delta":'
                  '{"role":"assistant","content":"checked"},"finish_reason":"stop"}]}\n\n'
                  'data: [DONE]\n\n')
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(keys, "check_key", AsyncMock())
    store = keys.TicketStore()
    engine = PersonalAssistantEngine(settings(), None, SimpleNamespace(vector_backend="synthetic"))

    async def one(n):
        raw = SECRET + str(n).encode()
        identity = str(uuid4())
        owner = identity.encode()
        ticket = (await store.issue(owner, raw, account_id="a"))["ticket"]
        turn = engine.stream_turn(user_id=identity, access_token="fixture", request_id=identity,
                                  lease_token="lease", session_id=identity, message=f"input-{n}",
                                  history=[dict(role="user" if i % 2 == 0 else "assistant",
                                                content=f"turn {n}/{i}") for i in range(40)],
                                  confirmed_memories=[], personal_model=keys.PersonalModel(store, owner, ticket))
        events = [event async for event in turn]
        assert events[-1]["result"].answer == "checked"
        assert raw.decode() not in str(events)

    await asyncio.gather(one(1), one(2))
    assert sorted(seen) == [(f"Bearer {SECRET.decode()}{i}", f"input-{i}") for i in (1, 2)]
    assert SECRET.decode() not in str(OpenAIModelClient._client_cache)
    assert SECRET.decode() not in caplog.text
