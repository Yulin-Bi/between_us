"""Model-selected private changes, using the real tool adapter and synthetic replies."""

import pytest

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import RECALL, plan_access
from tests.test_chat_continuity import follow_up as follow_up
from tests.test_chat_fact_review import chat as chat


def prepare(message, *old):
    rows = [dict(id=f"item-{i}", content=content, field="chat", version=3,
                 owner_id="owner", relationship_id="space", scope_type="personal", origin_thread="thread")
            for i, content in enumerate(old, start=1)]
    return MemoryTurn.prepare(message, 5, plan_access(message), "owner", "space", rows, disabled=False)


async def test_model_can_remember_time_bounded_fact_directly_without_artificial_timing_veto(follow_up):
    run, read = follow_up
    change = "工作室搬到南区了。今天交还了原来的钥匙。"
    result, _ = await run([], change, "搬家辛苦了。", grant=5, action=("remember", {"content": change}))
    assert result.memory_action == {"op": "remember", "content": change, "grantVersion": 5}
    read.assert_not_awaited()


@pytest.mark.parametrize("text", [
    "我今天拿到了钥匙，别记下来。",
    "我今天拿到了密码。",
])
def test_consent_and_credentials_still_block_writes(text):
    turn = prepare(text)
    assert not turn.available
    assert not turn.propose("remember", text)["accepted"]
    assert turn.pending is None


def test_confidentiality_caveat_must_stay_with_saved_fact():
    note = "今天收到新工牌了。"
    message = note + "请保密。"
    turn = prepare(message, "我的工牌原来是蓝色。")
    turn.expose("item-1")
    assert not turn.propose("remember", note)["accepted"]
    assert turn.propose("remember", message)["accepted"]
    assert turn.pending == dict(op="remember", content=message, grantVersion=5)


async def test_additive_change_uses_remember_and_update_only_replaces(follow_up):
    run, read = follow_up
    change = "早课转到南区上了，下午的课还在原地。"
    result, calls = await run([], change, "明白了。", grant=5,
                              action=("remember", {"content": change}))
    spec = next(t["function"] for t in calls[0]["tools"] if t["function"]["name"] == "update_memory")
    assert spec["parameters"]["required"] == ["ref", "content"]
    assert "partial" not in spec["parameters"]["properties"]
    assert "event_time" not in spec["parameters"]["properties"]
    assert "whole" not in spec["parameters"]["properties"]
    assert result.memory_action == dict(op="remember", content=change, grantVersion=5)
    read.assert_not_awaited()


@pytest.mark.parametrize("arguments", [
    {"ref": 1, "content": "我去了南区。请别告诉对方。"},
    {"ref": 99, "content": "我去了南区。请别告诉对方。"},
])
async def test_unverified_ref_proposals_fail(follow_up, arguments):
    run, _ = follow_up
    result, _ = await run([], "我去了南区。请别告诉对方。", "好的。", grant=5,
                          action=("update_memory", arguments))
    assert result.memory_action is None


def test_ending_an_exception_targets_only_that_verified_exception():
    message = "水管修好了，我又能在茶水间接水了。"
    baseline = "我平时在茶水间取热水。"
    temporary = "水管检修期间，我在食堂接水。"
    turn = prepare(message, baseline, temporary)
    assert not turn.propose("update_memory", message, 2)["accepted"]
    turn.expose("item-2")
    assert turn.propose("update_memory", message, 2, "水管")["accepted"]
    assert turn.pending == dict(op="update", content=message, grantVersion=5, target="item-2", version=3)
    # Max 1 memory mutation per turn.
    assert not turn.propose("remember", message)["accepted"]


@pytest.mark.parametrize("name, args", [
    ("update_memory", dict(ref=True, content="我改去南门取件了。")),
    ("update_memory", dict(ref="1", content="我改去南门取件了。")),
    ("update_memory", dict(content="我改去南门取件了。")),
    ("forget_memory", dict(ref=True)),
    ("remember", dict(content=123)),
])
async def test_raw_tool_argument_coercion_cannot_change_the_first_visible_row(chat, name, args):
    message = "请忘掉我的取件点。" if name == "forget_memory" else "我改去南门取件了。"
    result = await chat.run(message, [
        [(RECALL, {"query": "取件"})], [(name, args)], "好的。",
    ], memories=["我在东门取件。"])
    assert "'ref': 1" in chat.requests[1]["messages"][-1]["content"]
    assert "'accepted': False" in chat.requests[2]["messages"][-1]["content"]
    assert result.memory_action is None


async def test_model_can_end_the_identified_exception_without_touching_the_baseline(chat):
    message = "水管修好了，我又能在茶水间接水了。"
    result = await chat.run(message, [
        [(RECALL, {"query": "水管"})],
        [("update_memory", dict(ref=2, content=message))],
        "恢复原来的安排了。",
    ], memories=["我平时到茶水间接水。", "水管检修期间，我在食堂接水。"])
    assert "'ref': 2" in chat.requests[1]["messages"][-1]["content"]
    assert result.memory_action == dict(op="update", target="internal-1", version=2, grantVersion=2, content=message)
    assert "internal-1" not in str(chat.requests)
