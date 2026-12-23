"""Model-selected private changes, using the real tool adapter and synthetic replies."""

from datetime import date, datetime

import pytest

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import RECALL, plan_access
from app.agents.chat_validity import validity_hint
from tests.test_chat_continuity import follow_up as follow_up
from tests.test_chat_fact_review import chat as chat


def prepare(message, *old):
    rows = [dict(id=f"item-{i}", content=content, field="chat", version=3,
                 owner_id="owner", relationship_id="space", scope_type="personal", origin_thread="thread")
            for i, content in enumerate(old, start=1)]
    return MemoryTurn.prepare(message, 5, plan_access(message), "owner", "space", rows, disabled=False)


async def test_model_can_qualify_an_event_without_rewriting_any_original(follow_up):
    run, read = follow_up
    change = "工作室搬到南区了。今天交还了原来的钥匙。"
    result, calls = await run([], change, "搬家辛苦了。", grant=5,
                              action=("remember", {"whole": True}),
                              retry=("remember", {"whole": True, "event_time": "今天"}))
    assert "event_time" in calls[1]["messages"][-1]["content"]
    assert result.memory_action == {"op": "remember", "quote": change, "grantVersion": 5}
    read.assert_not_awaited()
    # The model's decision is not a durable metadata field. Read dates relative
    # to the original row in Beijing and keep both interpretations available.
    stamp = datetime.fromisoformat("2027-02-03T16:30:00+00:00")
    hint = validity_hint(change, stamp, date(2027, 4, 1))
    assert "2027-02-04" in hint and "发生时间" in hint and "到期失效" in hint
    assert "仅供核对历史" not in hint


@pytest.mark.parametrize("text, marker", [
    ("我今天只来上一次体验课，明天离开。", "今天"),
    ("我今天临时去东区上课。", "今天"),
    ("我只在维修期间帮忙，今天先去一趟。", "今天"),
    ("这三天在东区，结束后回去。", "这三天"),
    ("明天我在东区。", "明天"),
    ("截至今天我在东区。", "今天"),
    ("仅限今天我在东区。", "今天"),
    ("今天改上早课的事还没决定。", "今天"),
    ("我今天拿到了钥匙。", "昨天"),
    ("我今天拿到了钥匙。", "今天拿到了"),
    ("我今天拿到了钥匙，别记下来。", "今天"),
    ("我今天拿到了密码。", "今天"),
    ("我今天拿到钥匙了吗？", "今天"),
])
def test_event_argument_cannot_remove_limits_or_bypass_consent(text, marker):
    turn = prepare(text)
    assert not turn.propose("remember", text, event_time=marker)["accepted"]
    assert turn.pending is None


def test_event_argument_cannot_drop_a_condition_or_replace_a_baseline():
    note = "今天收到新工牌了。"
    message = note + "请保密。"
    turn = prepare(message, "我的工牌原来是蓝色。")
    turn.expose("item-1")
    assert not turn.propose("remember", note, event_time="今天")["accepted"]
    assert not turn.propose("update_memory", message, 1, event_time="今天")["accepted"]
    assert turn.propose("remember", message, event_time="今天")["accepted"]
    assert turn.pending == dict(op="remember", quote=message, grantVersion=5)


@pytest.mark.parametrize("arguments", [{"partial": True}, {"partial": True, "ref": 7, "subject": "旧值"}])
async def test_partial_proposal_only_appends_the_current_statement(follow_up, arguments):
    run, read = follow_up
    change = "早课转到南区上了，下午的课还在原地。"
    result, calls = await run([], change, "明白了。", grant=5,
                              action=("update_memory", {**arguments, "whole": True}))
    spec = next(t["function"] for t in calls[0]["tools"] if t["function"]["name"] == "update_memory")
    assert "partial" in spec["parameters"]["required"]
    assert result.memory_action == dict(op="remember", quote=change, grantVersion=5)
    read.assert_not_awaited()


@pytest.mark.parametrize("arguments", [
    {"partial": False, "ref": 1, "whole": True},
    {"partial": True, "quote": "我去了南区。"},
    {"partial": True, "quote": "我搬到北区了。"},
])
async def test_unverified_ref_and_unsafe_partial_proposals_fail(follow_up, arguments):
    run, _ = follow_up
    result, _ = await run([], "我去了南区。请别告诉对方。", "好的。", grant=5,
                          action=("update_memory", arguments))
    assert result.memory_action is None


def test_ending_an_exception_targets_only_that_verified_exception():
    message = "水管修好了，我又能在茶水间接水了。"
    baseline = "我平时在茶水间取热水。"
    temporary = "水管检修期间，我在食堂接水。"
    turn = prepare(message, baseline, temporary)
    assert "forget_memory" not in turn.available
    assert baseline not in turn.routine_hint() and temporary not in turn.routine_hint()
    weak = turn.describe("item-2", {"content": temporary, "evidence_limit": "仅供核对"})
    assert "ref" not in weak and not turn.propose("update_memory", message, 2)["accepted"]
    turn.expose("item-2")
    assert not turn.propose("update_memory", message, 2, "别处")["accepted"]
    assert turn.propose("update_memory", message, 2, "水管")["accepted"]
    assert turn.pending == dict(op="update", quote=message, grantVersion=5, target="item-2", version=3)
    assert not turn.propose("remember", message)["accepted"]


@pytest.mark.parametrize("name, args", [
    ("update_memory", dict(ref=True, partial=False, whole=True)),
    ("update_memory", dict(ref="1", partial=False, whole=True)),
    ("update_memory", dict(ref=1, partial="false", whole=True)),
    ("update_memory", dict(ref=1, partial=0, whole=True)),
    ("update_memory", dict(ref=1, whole=True)),
    ("forget_memory", dict(ref=True)),
    ("remember", dict(whole="true")),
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
        [("update_memory", dict(partial=False, ref=2, subject="水管", whole=True))],
        "恢复原来的安排了。",
    ], memories=["我平时到茶水间接水。", "水管检修期间，我在食堂接水。"])
    assert "'ref': 2" in chat.requests[1]["messages"][-1]["content"]
    assert result.memory_action == dict(op="update", target="internal-1", version=2, grantVersion=2, quote=message)
    assert "internal-1" not in str(chat.requests)
