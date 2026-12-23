"""Cross-source decisions are anchored only to the current user's request."""

from datetime import date

import pytest

from app.agents.chat_filters import infer_filters
from app.agents.chat_reads import AGREEMENTS, DRAFT, EMOTIONS, MEMOS, RECALL, TODO, plan_access


TODAY = date(2026, 12, 20)
READS = {AGREEMENTS, EMOTIONS, MEMOS, RECALL}


@pytest.mark.parametrize(("text", "tools"), [
    ("我之前在备忘里写的取件码是什么？", (MEMOS,)),
    ("我今天还有什么待办？", (MEMOS,)),
    ("我们上次的小约定是什么？", (AGREEMENTS,)),
    ("我上个月的心情记录怎么样？", (EMOTIONS,)),
    ("先查我的待办，再结合我的情绪记录，帮我排个计划。", (MEMOS, EMOTIONS)),
    ("查上周的情绪记录，再参考我们的共同约定", (EMOTIONS, AGREEMENTS)),
    ("查小约定中的“休假”，再核对备忘里的“票”", (AGREEMENTS, MEMOS)),
    ("我今天有几个待办和几条小约定？", (MEMOS, AGREEMENTS)),
    ("请分别查上周的待办和上个月的情绪记录", (MEMOS, EMOTIONS)),
    ("我今天完成了几个待办？", (MEMOS,)),
    ("我有几条备忘", (MEMOS,)),
    ("我刚写了几条备忘，帮我查今天的小约定", (AGREEMENTS,)),
])
def test_grounded_questions_select_all_required_sources(text, tools):
    assert plan_access(text).required == tools


@pytest.mark.parametrize("text", [
    "你还记得我喜欢喝什么茶吗？", "你觉得我今天心情怎么样？", "我明天要做什么？",
    "我有几条备忘想发给你。", "我刚写了几条备忘。", "我今天完成了几个待办，真开心！",
    "查备忘需要多少步骤？", "长期记忆有哪些优缺点？", "待办和情绪记录可以一起查询吗？",
    "“分别查我的待办和小约定”用英文怎么说？", "查备忘是什么意思？",
])
def test_leave_personalization_and_ambiguous_conversation_to_agent(text):
    assert not plan_access(text).required


@pytest.mark.parametrize("text", [
    "对方昨天的情绪怎么样？", "你知道他最新的备忘内容吗？",
    "你还记得她的待办吗？", "查一下我男友前天的备忘", "老婆心情记录是什么？",
])
def test_do_not_substitute_own_records_for_a_third_party(text):
    access = plan_access(text)
    assert not access.required and READS <= access.blocked
    assert not access.include_history and not access.include_preferences


@pytest.mark.parametrize(("text", "blocked"), [
    ("你不可以看我的私人备忘。", {MEMOS, RECALL}),
    ("别碰我的情绪记录。", {EMOTIONS, RECALL}),
    ("不准借助工具，查一下备忘。", READS | {DRAFT, TODO}),
    ("只凭我现在说的内容回答。", READS | {DRAFT, TODO}),
])
def test_restrictions_do_not_reopen_tools(text, blocked):
    access = plan_access(text)
    assert not access.required and blocked <= access.blocked


@pytest.mark.parametrize(("text", "blocked"), [
    ("不要从长期记忆里找答案", {RECALL}),
    ("不允许从记忆中找答案", {RECALL}),
    ("别再从长期记忆中检索了", {RECALL}),
    ("别拿我的长期记忆当参考", {RECALL}),
    ("请不要根据之前的偏好给建议", {RECALL}),
    ("别在最近的备忘录里搜", {MEMOS, RECALL}),
    ("不在我的长期记忆里查", {RECALL}),
    ("这次不要把情绪记录当依据", {EMOTIONS, RECALL}),
    ("不要以共同约定为依据", {AGREEMENTS, RECALL}),
    ("请不要基于聊天记录来判断", READS),
])
def test_refusals_with_the_source_before_the_action(text, blocked):
    access = plan_access(text)
    assert not access.required and blocked <= access.blocked
    assert not access.include_preferences and not access.include_history


def test_source_first_refusal_keeps_an_explicit_other_read():
    access = plan_access("不要从待办里找，帮我查备忘")
    assert access.required == (MEMOS,) and access.item_kind == "memo"
    assert RECALL in access.blocked and not access.include_history
    assert not plan_access("查长期记忆。算了，别拿我的记忆做参考。").required
    assert READS <= plan_access("别从我的任何记录里推断").blocked
    assert READS <= plan_access("别在他的备忘录里找答案").blocked
    assert plan_access("我不在家时有哪些待办？").required == (MEMOS,)


@pytest.mark.parametrize("text", [
    "我不在乎别人怎么评价我的心情", "我特别在意自己的情绪", "把“别从备忘里找”翻译成英文",
    "我不在家，今天心情好多了", "我不想拿快递，今天很累",
])
def test_conversation_without_a_lookup_refusal_keeps_context(text):
    access = plan_access(text)
    assert not access.blocked and access.include_history and access.include_preferences


def test_combination_preserves_omissions_and_item_kind():
    access = plan_access("只看我的待办和我们的小约定")
    assert access.required == (MEMOS, AGREEMENTS) and access.item_kind == "todo"
    assert access.blocked == {EMOTIONS, RECALL, DRAFT, TODO}
    access = plan_access("别查待办也不要查情绪，只看小约定和我的备忘")
    assert access.required == (AGREEMENTS, MEMOS) and access.item_kind == "memo"
    assert access.blocked == {EMOTIONS, RECALL, DRAFT, TODO}


def test_quoted_terms_and_date_ranges_are_owned_by_their_source():
    text = "只查上月关于“出行”的备忘和本月包含“散步”的小约定"
    assert plan_access(text).required == (MEMOS, AGREEMENTS)
    assert infer_filters(text, MEMOS, TODAY) == dict(
        kind="memo", q="出行", start_date="2026-11-01", end_date="2026-11-30",
    )
    assert infer_filters(text, AGREEMENTS, TODAY) == dict(
        q="散步", start_date="2026-12-01", end_date="2026-12-31",
    )
    text = "先查我的备忘，包含“旅游”，再看我们的约定，关键词“散步”。"
    assert infer_filters(text, MEMOS, TODAY) == dict(kind="memo", q="旅游")
    assert infer_filters(text, AGREEMENTS, TODAY) == dict(q="散步")


@pytest.mark.parametrize("text", [
    "请分别统计上月的待办和本月的小约定", "上月的待办和本月的小约定各有几条？",
])
def test_each_source_counts_only_its_own_period(text):
    assert plan_access(text).required == (MEMOS, AGREEMENTS)
    assert infer_filters(text, MEMOS, TODAY) == dict(
        kind="todo", start_date="2026-11-01", end_date="2026-11-30", mode="count",
    )
    assert infer_filters(text, AGREEMENTS, TODAY) == dict(
        start_date="2026-12-01", end_date="2026-12-31", mode="count",
    )


def test_today_pending_uses_due_date_unless_creation_is_explicit():
    assert infer_filters("我今天还有什么待办？", MEMOS, TODAY) == dict(
        kind="todo", status="open", date_field="due", start_date="2026-12-20", end_date="2026-12-20",
    )
    assert infer_filters("查我今天创建的待办", MEMOS, TODAY)["date_field"] == "created"
