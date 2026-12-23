"""Local SDK frame replay. No provider, DB, or external requests."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agents import personal_assistant as chat
from app.agents.recap_engine import CrossDomainRecapEngine
from app.config import Settings
from app.rails.privacy_firewall import ModelCallInputs, PrivacyFirewallRail

UUID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def replay(monkeypatch):
    """Exercise the real consumer and request-local tools with synthetic SDK frames."""
    tools = {}
    replies = []

    def tool(*, name, **kwargs):
        def decorate(fn):
            fn.card = SimpleNamespace(id=name, name=name)
            tools[fn.__name__] = fn
            return fn
        return decorate

    agent = MagicMock()
    agent.context_engine.create_context = AsyncMock()
    agent.aclose = AsyncMock()
    agent.register_rail = AsyncMock()
    monkeypatch.setattr(chat, "tool", tool)
    monkeypatch.setattr(chat, "Runner", MagicMock())
    monkeypatch.setattr(chat, "ReActAgent", MagicMock(return_value=agent))
    monkeypatch.setattr(chat, "ReActAgentConfig", MagicMock())
    monkeypatch.setattr(chat, "create_agent_session", MagicMock())
    engine = chat.PersonalAssistantEngine(
        Settings(_env_file=None, llm_api_key="synthetic-platform"), SimpleNamespace(rpc_as_user=AsyncMock(return_value=[])),
        SimpleNamespace(vector_backend="memory"),
    )

    async def run(terminal, *, message="hello", drafts=(), deltas=(), notes=None, memos=None, events=None, relationship_id="space"):
        async def stream(*args, **kwargs):
            if memos:
                engine._supabase.rpc_as_user.return_value = memos
                await tools["read_my_memos"]()
            if notes:
                engine._supabase.rpc_as_user.return_value = notes
                await tools["read_my_emotions"]()
            for draft in drafts:
                if isinstance(draft, tuple):
                    tool_name, args = draft
                    replies.append(await tools[tool_name](**args))
                else:
                    replies.append(await tools["draft_action_suggestion"](**draft))
            for delta in deltas:
                yield SimpleNamespace(type="llm_output", payload={"content": delta, "result_type": "answer"})
            if terminal is not None:
                yield SimpleNamespace(type="answer", payload=terminal)

        agent.stream = stream
        turn = engine.stream_turn(
            user_id="u", access_token="fixture", request_id="r", lease_token="lease",
            relationship_id=relationship_id, session_id="thread", message=message,
            history=[], confirmed_memories=[],
        )
        frames = [item async for item in turn]
        if events is not None:
            events.extend(frames)
        return frames[-1]["result"]

    return run, replies


@pytest.mark.parametrize("terminal", [
    {"result_type": "error", "output": "Max iterations reached without completion"},
    {"result_type": "error", "output": "模型未返回有效内容（空响应），请重试或检查上下文。"},
    {"result_type": "error", "output": "private provider diagnostic"},
    {"result_type": "answer", "output": "  "},
    None,
])
async def test_error_or_incomplete_turn_cannot_commit_partial_text(replay, terminal):
    run, _ = replay
    with pytest.raises(RuntimeError, match="MODEL_UNAVAILABLE") as err:
        await run(terminal, deltas=["incomplete"])
    assert "private provider diagnostic" not in str(err.value)


@pytest.mark.parametrize("bad_call,unsafe", [
    (("draft_action_suggestion", {"kind": "wish_card", "title": UUID, "detail": "陪我散步"}), UUID),
    (("draft_action_suggestion", {"kind": "wish_card", "title": "提醒", "detail": "memory_snapshot"}), "memory_snapshot"),
    (("draft_new_todo", {"content": "service_role"}), "service_role"),
    (("draft_new_todo", {"content": UUID}), UUID),
    (("draft_action_suggestion", {"kind": "wish_card", "title": "温" * 70 + UUID, "detail": "陪我散步"}), UUID),
    (("draft_action_suggestion", {"kind": "wish_card", "title": "提醒", "detail": "一方私下说希望留些空间"}), "一方私下说"),
    (("draft_action_suggestion", {"kind": "wish_card", "title": "提醒", "detail": "今天我担心同事打听我的病历"}), "病历"),
])
async def test_rejected_draft_never_reenters_model_or_saved_metadata(replay, bad_call, unsafe):
    run, replies = replay
    good = {"kind": "wish_card", "title": "散步", "detail": "晚饭后一起散步吧"}
    result = await run({"result_type": "answer", "output": "可以了"},
                       message="帮我写一张心意卡，约她晚饭后散步。", drafts=[bad_call, good],
                       notes=[{"content": "今天我担心同事打听我的病历"}])
    assert replies[0]["draft_created"] is False
    assert unsafe not in str(replies[0])
    assert replies[1]["draft_created"] is True
    assert result.draft_actions == [{**good, "requires_confirmation": True}]


@pytest.mark.parametrize(("relationship_id", "call", "allowed"), [
    ("space", ("draft_new_todo", {"content": "明天去买花", "due_date": "2026-12-25"}), True),
    ("space", ("draft_action_suggestion", {"kind": "wish_card", "title": "明天去买花"}), True),
    ("space", ("draft_action_suggestion", {"kind": "invitation", "title": "明天去买花"}), True),
    ("space", ("draft_action_suggestion", {"kind": "todo", "title": "明天去买花"}), False),
    ("space", ("draft_action_suggestion", {"kind": "memo", "title": "明天去买花"}), False),
    (None, ("draft_new_todo", {"content": "明天去买花"}), True),
    (None, ("draft_new_todo", {"content": "明天去买花", "due_date": "2026-02-30"}), False),
])
async def test_draft_respects_mode_valid_kinds_and_requires_confirmation(replay, relationship_id, call, allowed):
    run, replies = replay
    result = await run({"result_type": "answer", "output": "草稿写好了！"},
                       relationship_id=relationship_id, drafts=[call])
    assert replies[0]["draft_created"] is allowed
    assert bool(result.draft_actions) is allowed
    assert all(action["requires_confirmation"] is True for action in result.draft_actions)


@pytest.mark.parametrize("marker", [UUID, "authorization_snapshot"])
async def test_stream_checks_identifiers_across_chunks_and_drops_drafts(replay, marker):
    run, _ = replay
    events = []
    result = await run(
        {"result_type": "answer", "output": marker},
        deltas=["开始", marker[:10], marker[10:], "后续文字"],
        drafts=[("draft_new_todo", {"content": "去散步"})], events=events,
    )
    emitted = "".join(item["text"] for item in events if item["type"] == "delta")
    assert emitted == "开始"
    assert {"type": "reset"} in events
    assert result.privacy_audit["passed"] is False
    assert marker not in result.answer
    assert not result.draft_actions


@pytest.mark.parametrize("marker", [
    UUID, "authorization_snapshot", "MEMORY_SNAPSHOT", "source_revisions", "service_role", "p_token"
])
async def test_no_provisional_identifier_bytes_even_one_character_at_a_time(replay, marker):
    run, _ = replay
    events = []
    await run({"result_type": "answer", "output": marker}, deltas=list(marker), events=events)
    assert not [item for item in events if item["type"] == "delta"]


@pytest.mark.parametrize("text", ["明天 12:35", "coffee", "ab123456-1234", "safe service_r", "早安"])
async def test_safe_partial_identifiers_are_flushed_exactly_once(replay, text):
    run, _ = replay
    events = []
    result = await run({"result_type": "answer", "output": text}, deltas=list(text), events=events)
    assert "".join(item["text"] for item in events if item["type"] == "delta") == text == result.answer


async def test_shared_invitation_is_checked_and_confirmable(replay):
    run, replies = replay
    events = []
    invite = {"kind": "invitation", "title": "去公园散步"}
    result = await run(
        {"result_type": "answer", "output": "邀请写好了"},
        message="帮我发个小邀请，去公园散步。", drafts=[invite],
        deltas=["邀请", "写好了"], events=events,
    )
    assert replies[0]["draft_created"] is True
    assert result.draft_actions == [{**invite, "detail": "", "requires_confirmation": True}]
    chat.validate_chat_output(result)
    result.draft_actions[0]["title"] = UUID
    with pytest.raises(RuntimeError, match="MODEL_UNAVAILABLE"):
        chat.validate_chat_output(result)


async def test_recap_connection_is_checked_even_when_other_fields_are_clean():
    llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        "title": "给你的一封信",
        "summary": "这一周你很忙，也开始给自己留出了散步和发呆的时间。",
        "advice": "下周也试试去公园散散步。",
        "cross_domain_connections": ["好好休息", UUID],
    })))
    engine = CrossDomainRecapEngine(Settings(_env_file=None), llm_override=llm)
    with pytest.raises(PermissionError, match="RECAP_OUTPUT_BLOCKED"):
        await engine.generate_recap(memos=[{"content": "散步"}])


async def test_empty_model_output_is_not_a_privacy_success_frame():
    rail = PrivacyFirewallRail()
    inputs = MagicMock(spec=ModelCallInputs)
    inputs.response = SimpleNamespace(content="", tool_calls=None)
    ctx = SimpleNamespace(inputs=inputs, extra={}, request_force_finish=MagicMock())
    await rail.after_model_call(ctx)
    ctx.request_force_finish.assert_not_called()
    assert rail.last_audit is None
