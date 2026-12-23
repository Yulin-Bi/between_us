"""Regression checks on authorized lookups and corrections, without mandatory model tools."""

from dataclasses import replace

import pytest

from app.agents.chat_links import (
    _fingerprint, followup_terms, linked_chat_hits, order_chat_quotes, preference_cues, protected_by_request,
    subject_for_update,
)
from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import plan_access
from app.memory.dual_domain import RecalledMemory


def entry(uid="a", content="我的雨衣是深蓝色", **fields):
    return dict({
        "owner_id": "u", "relationship_id": "r", "id": uid, "version": 3,
        "scope_type": "personal", "field": "chat", "content": content,
        "updated_at": "2025-03-27T07:55:05Z", "origin_thread": "thread",
    }, **fields)


def hit(row, **fields):
    return RecalledMemory(mem_id=row["id"], content=row["content"], domain="personal_inferred", score=.4, **fields)


def test_topic_is_verified_but_never_added_to_the_new_quote():
    updated = "改成淡紫色了。"
    row = entry()
    turn = MemoryTurn.prepare(updated, 4, plan_access(updated), "u", "r", [row], disabled=False)
    assert not turn.propose("update_memory", updated, 1, "雨衣")["accepted"]
    turn.expose("a")
    assert turn.propose("update_memory", updated, 1, "雨衣")["accepted"]
    assert turn.pending == dict(op="update", target="a", grantVersion=4, version=3, quote=updated, subject="雨衣")
    assert subject_for_update("雨衣", row, "雨衣换了") == ""
    assert subject_for_update("外套", row, updated) == ""
    assert subject_for_update("雨衣", entry(origin_thread=None), updated) == ""
    assert subject_for_update(row["content"], row, updated) == ""


def test_correction_link_is_scoped_read_only_and_metadata_stays_internal():
    saved = entry(content="改成淡紫色了。", subject_key=_fingerprint("u", "r", "雨衣"))
    turn = MemoryTurn.prepare("雨衣什么颜色", 4, plan_access("雨衣什么颜色"), "u", "r", [saved], disabled=False)

    def find(row, writing=False):
        return linked_chat_hits([], [row], "雨衣", turn.message, writing=writing, neighbours=False)

    assert not find({**saved, "owner_id": "other"})
    assert not find({**saved, "relationship_id": "elsewhere"})
    assert not find(saved, True)
    item, = find(saved)
    assert item.evidence_limit and item.content == saved["content"]
    info = turn.describe("a", {"evidence_limit": item.evidence_limit}, validity="仅本周")
    assert not info.keys() & {"ref", "subject_key", "origin_thread"} and info["validity"] == "仅本周"
    assert not item.to_dict().keys() & {"subject_key", "origin_thread", "can_draft", "alias_only"}


def test_neighbour_is_a_lead_and_cannot_displace_the_direct_target():
    a, b = entry(), entry("b", "口袋有两层")
    def query(other, enabled=True):
        return linked_chat_hits([hit(a), replace(hit(other), score=0)], [a, other], "雨衣", "忘掉雨衣细节",
                                writing=False, neighbours=enabled)
    x, y = query(b)
    assert x.mem_id == "a" and y.mem_id == "b" and y.evidence_limit
    assert query(b, False)[1].score == 0
    for field in (dict(origin_thread="other"), dict(updated_at="2025-03-27T06:55:04Z"),
                  dict(owner_id="other"), dict(relationship_id="other"), dict(content="别告诉他我穿什么")):
        assert query({**b, **field})[1].score == 0


@pytest.mark.parametrize("keep", ["颜色不要动", "保留颜色", "颜色留着"])
def test_asks_to_keep_a_separate_attribute(keep):
    msg = "把材质忘掉，" + keep
    t = MemoryTurn.prepare(msg, 1, plan_access(msg), "u", "r", [
        entry("a", "颜色是灰色"), entry("b", "材质是纯棉"),
    ], disabled=False)
    for key in ("a", "b"):
        t.expose(key)
    assert not t.propose("forget_memory", ref=1)["accepted"]
    assert t.propose("forget_memory", ref=2)["accepted"]
    assert t.pending["target"] == "b"
    assert not protected_by_request("忘掉材质，其他的不用动", "材质是纯棉")


def test_unverified_alias_is_not_a_draft_source():
    a = entry(content="越野跑用的背包容量很小")
    def check(question, query, **flags):
        item, = linked_chat_hits([hit(a, evidence_limit="核实", **flags)], [a], query, question,
                                 writing=True, neighbours=False)
        return item
    assert not check("借背包", "旅行包|背包", alias_only=True).can_draft
    assert not check("帮我借越野跑的背包", "旅行包|背包|越野跑").can_draft
    item = check("帮我借越野跑的背包", "旅行包|背包|越野跑", alias_only=True)
    assert item.can_draft and item.evidence_limit


def test_cues_never_supply_terms_absent_from_the_request():
    rows = ["我喜欢晨跑时自己听音乐。"]
    assert preference_cues("选个我喜欢的方式", rows) == ("喜欢",)
    assert not preference_cues("她喜欢什么", rows)
    assert not preference_cues("我的偏好是什么", rows)


def test_outgoing_followup_never_returns_extra_content_or_uses_weak_or_private_evidence():
    a = entry(content="合唱团排练日我负责领钥匙和点名。")
    b = entry("b", "钥匙改由他人领，我只点名。", updated_at="2025-04-02T00:00:00Z")
    def check(item, delivered=None):
        return followup_terms({"a": a, "b": item}, delivered or [hit(a)], "合唱团")

    assert check(b) == ["钥匙", "点名"]
    assert not check(b, [hit(a, evidence_limit="线索")])
    assert not check(b, [hit(a), hit(b)])
    assert not check(dict(b, content="我只管点名。"))
    assert not check(dict(b, content=b["content"] + "别告诉同事。"))
    assert not check(dict(b, updated_at="2025-03-20T00:00:00Z"))
    assert not check(dict(b, owner_id="v"))
    assert not check(dict(b, relationship_id="q"))


def test_chronology_preserves_source_slots_and_edit_references():
    new = dict(domain="personal_chat", updated_at="2026-09-02 12:00", evidence_limit="仅供核对")
    old = dict(domain="personal_chat", updated_at="2026-08-30 12:00", ref=3)
    shared = dict(domain="shared_fact", updated_at="2026-09-03 12:00")
    items = [new, shared, old]
    assert order_chat_quotes(items)
    assert items == [old, shared, new] and items[0]["ref"] == 3 and "ref" not in items[2]
    partial = [new, dict(domain="personal_chat", ref=7)]
    assert not order_chat_quotes(partial) and partial[0] is new


def test_alias_timeline_requires_user_word_and_cannot_expand_a_draft():
    a = entry(content="我在校队管领队证和储物箱。")
    b = entry("b", "领队证交给队长了，我只管储物箱。")
    first = hit(a, alias_only=True, evidence_limit="核对对象")
    def read(message, writing=False):
        return linked_chat_hits([first], [a, b], "运动队|校队", message, writing=writing, neighbours=False)
    items = read("校队的分工呢？")
    assert {x.mem_id for x in items} == {"a", "b"}
    assert all(x.evidence_limit and not x.can_draft for x in items)
    assert read("我需要做什么？") == [first]
    assert read("校队的分工呢？", writing=True) == [first]
    assert not preference_cues("我最喜欢什么", [])


def test_report_time_is_not_an_expiry_and_conditions_are_not_corrections():
    from datetime import date, datetime, timezone
    from app.agents.chat_validity import validity_hint, validate_timing
    stamp = datetime(2026, 6, 10, tzinfo=timezone.utc)
    discovery = "今天刚核实过，仓库一直是东侧的门。"
    assert not validate_timing(discovery, discovery, "update")
    assert not validity_hint(discovery, stamp, date(2026, 7, 1))
    timed = "今天是六月十号。到六月十六号之前暂时在西侧等。"
    assert not validate_timing(timed, timed, "remember")
    assert validate_timing(timed, timed, "update")
    assert "2026-06-15" in validity_hint(timed, stamp, date(2026, 6, 14))
    assert "已过期" in validity_hint(timed, stamp, date(2026, 6, 16))


def test_incidental_forgetfulness_cannot_authorize_deletion():
    msg = "我每次预约都选上午，柜台总是忘记登记。"
    turn = MemoryTurn.prepare(msg, 1, plan_access(msg), "u", "r", [], disabled=False)
    assert "forget_memory" not in turn.available
    assert turn.propose("remember", msg)["accepted"]


def test_join_on_two_independent_literals_is_bounded_and_read_only():
    a = entry(content="表弟叫小宁，表妹叫小仪。")
    b = entry("b", "后来小仪去了成都，小宁留在长沙。")
    c = entry("c", "小宁的行程尚未定。")
    d = entry("d", "我曾在成都和长沙上学。")
    hidden = entry("e", "小仪和小宁的事别告诉他。")
    rows = [a, b, c, d, hidden]
    direct, lead = linked_chat_hits([hit(a)], rows, "表弟", "表弟去了哪", writing=False, neighbours=False)
    assert direct.mem_id == "a" and lead.mem_id == "b" and lead.evidence_limit and not lead.can_draft
    assert len(linked_chat_hits([hit(a)], rows, "表弟", "表弟去了哪", writing=True, neighbours=False)) == 1
    assert not linked_chat_hits([], rows, "表弟", "表弟去了哪", writing=False, neighbours=False)


def test_restatement_cue_is_scoped_and_does_not_trigger_on_unrelated_statements():
    own = entry(content="我每年给相册做一张封面。保密代号秋季。")
    def hint(text, rows):
        turn = MemoryTurn.prepare(text, 1, plan_access(text), "u", "r", rows, disabled=False)
        assert turn.pending is None
        return turn.routine_hint()

    assert not hint("我昨天买了支笔。", [own])
    restated = "我一直给相册做封面。"
    cue = hint(restated, [own])
    assert "重述" in cue and "秋季" not in cue and "相册" not in cue
    assert "重述" not in hint(restated, [dict(own, relationship_id="elsewhere")])
    assert "重述" not in hint(restated, [dict(own, owner_id="other")])


def test_partial_match_requires_two_distinct_literals_and_one_in_the_question():
    original = entry(content="河东的木工教室在南楼，陶艺教室在北楼。")
    change = entry("b", "陶艺搬到新楼，木工照旧。")
    third = entry("c", "新楼木工安排停车。")
    confidential = entry("d", "陶艺和木工我都报了，别告诉他。")
    partial = hit(original, evidence_limit="只作线索")

    def read(question, *, items=None, draft=False, forget=False):
        return linked_chat_hits(
            [partial], items or [original, change, third, confidential], "课程安排", question,
            writing=draft, neighbours=forget,
        )

    question = "想去陶艺教室，去哪儿？"
    hits = read(question)
    assert [h.mem_id for h in hits] == ["a", "b"]
    assert all(h.evidence_limit and not h.can_draft for h in hits)
    assert read("河东下雨了吗？") == [partial]
    assert read(question, draft=True) == [partial]
    assert read(question, forget=True) == [partial]
    assert read(question, items=[original, dict(change, owner_id="other")]) == [partial]
    assert read(question, items=[original, dict(change, relationship_id="elsewhere")]) == [partial]
    assert read(question, items=[original, entry("e", "陶艺要涨价了。")]) == [partial]
    assert read(question, items=[original, entry("f", "教室里要打扫。")]) == [partial]


def test_only_a_later_contiguous_phrase_can_bridge_an_indirect_question():
    ref = entry(content="外婆做的桔子果酱放在上层，其他的收进橱柜。")
    weak = replace(hit(ref, evidence_limit="部分文字相同"), score=.26)
    new = entry("b", "桔子果酱换到冷藏室了。", updated_at="2025-03-29T08:00:00Z")

    def links(*others, anchor=weak):
        return linked_chat_hits([anchor], [ref, *others], "收纳", "这些东西都放哪儿？",
                                writing=False, neighbours=False)

    found = links(new)
    assert [m.mem_id for m in found] == ["a", "b"]
    assert found[1].evidence_limit and not found[1].can_draft
    assert links(dict(new, updated_at=None)) == [weak]
    assert links(dict(new, updated_at="2025-03-26T07:55:05Z")) == [weak]
    assert links(dict(new, content="桔子和别的果酱已经送人。")) == [weak]
    assert links(dict(new, content="桔子果酱的事别告诉他。")) == [weak]
    assert links(new, anchor=replace(weak, alias_only=True)) == [replace(weak, alias_only=True)]
