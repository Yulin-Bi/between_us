"""Exercise real openJiuwen tool routing with a scripted, offline model turn."""

import asyncio
from types import SimpleNamespace

import pytest
from openjiuwen.core.foundation.llm import ToolCall
from openjiuwen.core.single_agent.rail import AgentCallbackContext, AgentCallbackEvent

from app.agents import personal_assistant as chat
from app.config import Settings


@pytest.mark.parametrize("relationship", [None, "space"])
async def test_concurrent_turns_share_only_the_model_facing_schema(monkeypatch, relationship):
    snapshots = {}
    callbacks = []
    cards = {}
    calls = []
    registered = asyncio.Barrier(2)
    completed = asyncio.Barrier(2)
    first_closed = asyncio.Event()

    async def read(token, rpc, payload):
        calls.append((token, rpc, payload["p_request"], payload["p_token"]))
        return [{"content": token}]

    async def stream(self, inputs, session):
        owner = inputs["query"]
        manager = self.ability_manager
        callbacks.append(self.agent_callback_manager)
        assert self.agent_callback_manager.has_hooks(AgentCallbackEvent.BEFORE_TOOL_CALL)
        info = [tool.model_dump() for tool in await manager.list_tool_info()]
        snapshots[owner] = (self._config.prompt_template, info)
        cards[owner] = {card.name: card.id for card in manager.list()}
        await asyncio.wait_for(registered.wait(), 5)
        other = "b" if owner == "a" else "a"
        ctx = AgentCallbackContext(agent=self, session=session)

        async def call(name):
            tool = ToolCall(id="call", type="function", name=name, arguments="{}")
            [(result, _)] = await manager.execute(ctx, tool, session)
            return result

        assert await call("read_my_memos") == {"items": [{"content": owner}]}
        # Unknown names can otherwise fall back to global registry lookup.
        denied = await call(cards[other]["read_my_memos"])
        assert denied == {"result_type": "error", "output": ""} and ctx.has_force_finish_request
        await asyncio.wait_for(completed.wait(), 5)
        if owner == "b":
            await asyncio.wait_for(first_closed.wait(), 5)
            assert self.agent_callback_manager.has_hooks(AgentCallbackEvent.BEFORE_TOOL_CALL)
            assert chat.Runner.resource_mgr.get_tool(cards["b"]["read_my_memos"]) is not None
            raise RuntimeError("synthetic stream failure")
        yield SimpleNamespace(type="answer", payload={"result_type": "answer", "output": "ok"})

    monkeypatch.setattr(chat.ReActAgent, "stream", stream)
    settings = Settings(_env_file=None, llm_provider="DeepSeek", llm_api_key="fixture",
                        llm_api_base="https://example.invalid/v1", llm_model="deepseek-flash")
    engine = chat.PersonalAssistantEngine(settings, SimpleNamespace(rpc_as_user=read),
                                          SimpleNamespace(vector_backend="memory"))

    async def turn(owner):
        events = engine.stream_turn(
            user_id=owner, access_token=owner, request_id=f"req-{owner}", lease_token=f"lease-{owner}",
            relationship_id=relationship, session_id="same-thread", message=owner,
            history=[], confirmed_memories=[],
        )
        try:
            return [event async for event in events]
        finally:
            if owner == "a":
                first_closed.set()

    good, failed = await asyncio.gather(turn("a"), turn("b"), return_exceptions=True)
    if isinstance(good, BaseException):
        raise good
    assert good[-1]["result"].answer == "ok"
    assert isinstance(failed, RuntimeError) and str(failed) == "synthetic stream failure"
    assert snapshots["a"] == snapshots["b"]
    expected = ["recall_my_memories", "read_my_memos"]
    if relationship:
        expected.extend(["read_my_emotions", "read_shared_agreements"])
    expected.extend(["draft_new_todo", "draft_update_todo", "draft_complete_todo", "draft_new_memo"])
    if relationship:
        expected.append("draft_action_suggestion")
    prompt, info = snapshots["a"]
    assert [item["name"] for item in info] == expected
    assert "自主决定" in prompt[0]["content"]
    assert sorted(calls) == [(owner, "chat_read_sources", f"req-{owner}", f"lease-{owner}")
                             for owner in ("a", "b")]
    ids = [tid for group in cards.values() for tid in group.values()]
    assert len(set(ids)) == 2 * len(expected)
    assert all(tid not in str(snapshots) and chat.Runner.resource_mgr.get_tool(tid) is None for tid in ids)
    assert not any(manager.has_hooks(event) for manager in callbacks for event in AgentCallbackEvent)
