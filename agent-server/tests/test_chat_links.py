"""Regression checks on subject-link validation, chronology ordering, and memory scope isolation."""

from app.agents.chat_links import order_chat_quotes
from app.agents.chat_memory import MemoryTurn, _valid_subject
from app.agents.chat_reads import plan_access


def entry(uid="a", content="我的雨衣是深蓝色", **fields):
    return dict({
        "owner_id": "u", "relationship_id": "r", "id": uid, "version": 3,
        "scope_type": "personal", "field": "chat", "content": content,
        "updated_at": "2025-03-27T07:55:05Z", "origin_thread": "thread",
    }, **fields)


def test_topic_is_verified_but_never_added_to_the_new_quote():
    updated = "改成淡紫色了。"
    row = entry()
    turn = MemoryTurn.prepare(updated, 4, plan_access(updated), "u", "r", [row], disabled=False)
    assert not turn.propose("update_memory", updated, 1, "雨衣")["accepted"]
    turn.expose("a")
    assert turn.propose("update_memory", updated, 1, "雨衣")["accepted"]
    assert turn.pending == dict(op="update", target="a", grantVersion=4, version=3, content=updated, subject="雨衣")
    assert _valid_subject("雨衣", row, "雨衣换了") == ""
    assert _valid_subject("外套", row, updated) == ""
    assert _valid_subject("雨衣", entry(origin_thread=None), updated) == ""
    assert _valid_subject(row["content"], row, updated) == ""


def test_memory_turn_enforces_owner_and_space_scope_without_exposing_internal_metadata():
    own = entry(uid="a")
    other_user = entry(uid="b", owner_id="other")
    other_space = entry(uid="c", relationship_id="elsewhere")
    turn = MemoryTurn.prepare("雨衣什么颜色", 4, plan_access("雨衣什么颜色"), "u", "r",
                              [own, other_user, other_space], disabled=False)
    assert list(turn.targets) == ["a"]
    info = turn.describe("a", {"content": own["content"]})
    assert info["ref"] == 1 and info["domain"] == "personal_chat"
    assert not info.keys() & {"subject_key", "origin_thread", "id", "owner_id", "relationship_id"}
    assert "ref" not in turn.describe("b", {"content": other_user["content"]})
    assert "ref" not in turn.describe("c", {"content": other_space["content"]})


def test_chronology_preserves_source_slots_and_edit_references():
    new = dict(domain="personal_chat", updated_at="2026-09-02 12:00")
    old = dict(domain="personal_chat", updated_at="2026-08-30 12:00", ref=3)
    shared = dict(domain="shared_fact", updated_at="2026-09-03 12:00")
    items = [new, shared, old]
    assert order_chat_quotes(items)
    assert items == [old, shared, new] and items[0]["ref"] == 3 and "ref" not in items[2]
    partial = [new, dict(domain="personal_chat", ref=7)]
    assert not order_chat_quotes(partial) and partial[0] is new
