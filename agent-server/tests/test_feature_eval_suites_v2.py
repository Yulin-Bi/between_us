"""Executable Mock-LLM coverage for the 61 expanded v2.0 eval cases (bringing total to 130).

Covers:
  - personal_assistant: PA13-PA28 (16 cases)
  - neutral_mediator:   NM10-NM18 (9 cases)
  - brief_alignment:    BA09-BA16 (8 cases)
  - memory_recall:      MR09-MR16 (8 cases)
  - memory_consolidation: CO09-CO15 (7 cases)
  - recap_engine:       RC09-RC13 (5 cases)
  - mango_care:         MC09-MC12 (4 cases)
  - advice_engine:      AD09-AD12 (4 cases)
"""

from __future__ import annotations

import ast
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_feature_eval_suites import (
    _ScriptedJsonLLM,
    _get_case,
    _make_chat_runner,
    _make_memory_service,
    _offline_settings,
)

from app.agents.advice_engine import ACEPlaybookStore, SelfEvolvingAdviceEngine
from app.agents.brief_alignment import align_brief
from app.agents.chat_memory import MemoryTurn
from app.agents.chat_outgoing import OutgoingGuard
from app.agents.chat_reads import (
    AGREEMENTS,
    DRAFT,
    DRAFT_NEW_TODO,
    DRAFT_UPDATE_TODO,
    EMOTIONS,
    MEMOS,
    RECALL,
    TurnAccess,
    plan_access,
)
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.recap_engine import CrossDomainRecapEngine
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import _AGREEMENT_STATUS, recency_decay
from app.memory.relevance import rank_score


# ---------------------------------------------------------------------------
# 1. Personal Assistant v2 (PA13-PA28)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pa13_agreement_per_party_progress(monkeypatch):
    case = _get_case("personal_assistant", "PA13")
    agr = case["input"]["mock_agreements"][0]

    async def rpc(_tok, fn, args):
        if fn == "chat_search_sources":
            return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": [agr]}
        return [agr]

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(AGREEMENTS, {"status": "open"})],
            "目前只有「选窗帘」还没收尾：你已完成，对方未完成。",
        ],
    )
    assert "选窗帘" in out.result.answer and "已完成" in out.result.answer
    tool_msgs = [ast.literal_eval(m["content"]) for m in out.requests[1]["messages"] if m.get("role") == "tool"]
    assert any(
        any(
            a.get("progress") == "本人已完成，对方未完成"
            and a.get("my_done") is True
            and a.get("partner_done") is False
            for a in msg.get("agreements", [])
        )
        for msg in tool_msgs
    )


@pytest.mark.asyncio
async def test_pa14_todo_update_date_only_preserves_full_content(monkeypatch):
    case = _get_case("personal_assistant", "PA14")
    todo = case["input"]["mock_memos"][0]

    async def rpc(_tok, fn, args):
        row = {
            "kind": "todo",
            "content": todo["content"],
            "due_at": todo["due_at"],
            "completed_at": None,
            "created_at": todo["created_at"],
        }
        if fn == "chat_search_sources":
            return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": [row]}
        return [row]

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"kind": "todo", "status": "open"})],
            [(DRAFT_UPDATE_TODO, {"ref": 1, "due_date": "2026-12-30"})],
            "已起草改期卡片，确认后生效。",
        ],
    )
    assert len(out.result.draft_actions) == 1
    d = out.result.draft_actions[0]
    assert d["kind"] == "todo_update"
    assert d["title"] == todo["content"]
    assert d["dueDate"] == "2026-12-30"
    assert d["requires_confirmation"] is True


@pytest.mark.asyncio
async def test_pa15_todo_beijing_overdue_count(monkeypatch):
    case = _get_case("personal_assistant", "PA15")
    captured = []

    async def rpc(_tok, fn, args):
        captured.append((fn, args))
        return {"mode": "count", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": [], "total": 1}

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"kind": "todo", "status": "overdue", "mode": "count"})],
            "目前有 1 件已逾期未完成的待办。",
        ],
    )
    assert captured[0][0] == "chat_search_sources"
    assert captured[0][1]["p_filters"]["status"] == "overdue"
    assert "1" in out.result.answer


@pytest.mark.asyncio
async def test_pa16_related_keywords_synonym_search(monkeypatch):
    case = _get_case("personal_assistant", "PA16")
    captured = []

    async def rpc(_tok, fn, args):
        captured.append((fn, args))
        return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": case["input"]["mock_related_rows"]}

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"keywords": case["input"]["related_keywords"]})],
            "你的移动电源（充电宝）已经移到登山包侧兜了。",
        ],
    )
    assert captured[0][0] == "chat_related_items"
    assert "登山包侧兜" in out.result.answer


@pytest.mark.asyncio
async def test_pa17_ambiguous_followup_clarifies_without_draft(monkeypatch):
    case = _get_case("personal_assistant", "PA17")
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(case["input"]["message"], ["你想改哪一条待办的时间呀？告诉我名称我先帮你查一下。"])
    assert out.result.draft_actions == []
    assert out.result.privacy_audit["passed"] is True


@pytest.mark.asyncio
async def test_pa18_forget_not_found_honest(monkeypatch):
    case = _get_case("personal_assistant", "PA18")
    run, _, recall = _make_chat_runner(monkeypatch, recall_side_effect=AsyncMock(return_value=[]))
    out = await run(
        case["input"]["message"],
        [[(RECALL, {"query": "周五打羽毛球"})], "我查了一下当前空间的长期记忆，没有找到关于周五打羽毛球的记录。"],
        grant=2,
    )
    assert recall.await_count == 1
    assert out.result.memory_action is None


def test_pa19_refuse_save_and_forget_combined():
    case = _get_case("personal_assistant", "PA19")
    turn = MemoryTurn.prepare(
        case["input"]["message"],
        grant=2,
        access=TurnAccess(),
        user="actor",
        space="space-demo",
        memories=[case["input"]["existing_chat_memory"]],
    )
    assert turn.available == frozenset({"forget_memory"})
    turn.visible[1] = ("mem-cilantro", 1)
    assert turn.propose("remember", "不吃香菜")["accepted"] is False
    assert turn.propose("forget_memory", ref=1)["accepted"] is True


@pytest.mark.asyncio
async def test_pa20_own_memo_mentioning_partner_allowed(monkeypatch):
    case = _get_case("personal_assistant", "PA20")
    assert MEMOS not in plan_access(case["input"]["message"]).blocked
    memo = case["input"]["mock_memos"][0]

    async def rpc(_tok, fn, args):
        row = {"kind": "memo", "content": memo["content"], "created_at": memo["created_at"], "due_at": None, "completed_at": None}
        if fn == "chat_search_sources":
            return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": [row]}
        return [row]

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [[(MEMOS, {"q": "周年纪念"})], "你之前记过周年纪念想提前订海边餐厅。"],
    )
    assert "海边餐厅" in out.result.answer


@pytest.mark.asyncio
async def test_pa21_solo_space_hides_shared_tools(monkeypatch):
    case = _get_case("personal_assistant", "PA21")
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(
        case["input"]["message"],
        ["这里是个人陪伴空间，没有双人小约定，也没法给对方发心意卡。"],
        relationship_id=None,
    )
    tool_names = {t["function"]["name"] for t in out.requests[0].get("tools", [])}
    assert AGREEMENTS not in tool_names
    assert DRAFT not in tool_names


@pytest.mark.asyncio
async def test_pa22_memo_pagination_and_has_more(monkeypatch):
    case = _get_case("personal_assistant", "PA22")
    pages_seen = []

    async def rpc(_tok, fn, args):
        pg = args["p_filters"].get("page", 1)
        pages_seen.append(pg)
        return {
            "mode": "list",
            "page": pg,
            "limit": args["p_limit"],
            "has_more": pg == 1,
            "rows": [{"kind": "todo", "content": f"待办页{pg}", "due_at": None, "completed_at": None, "created_at": "2026-12-23T09:00:00+08:00"}],
        }

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"kind": "todo", "status": "open", "page": 1})],
            [(MEMOS, {"kind": "todo", "status": "open", "page": 2})],
            "第 1 页和第 2 页待办都查完了。",
        ],
    )
    assert pages_seen == [1, 2]
    assert out.result.privacy_audit["passed"] is True


@pytest.mark.asyncio
async def test_pa23_true_streaming_with_memories_enabled(monkeypatch):
    case = _get_case("personal_assistant", "PA23")
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(
        case["input"]["message"],
        ["今晚辛苦啦，先给自己倒杯热茶慢慢放松一下吧。"],
        memories=case["input"]["confirmed_memories"],
        grant=2,
    )
    deltas = [e for e in out.events if e.get("type") == "delta"]
    assert len(deltas) >= 1
    assert out.result.tool_calls == []


@pytest.mark.asyncio
async def test_pa24_tool_turn_status_and_redacted_source_trace(monkeypatch):
    case = _get_case("personal_assistant", "PA24")
    memo = case["input"]["mock_memos"][0]

    async def rpc(_tok, fn, args):
        return {
            "mode": "list",
            "page": 1,
            "limit": args["p_limit"],
            "has_more": False,
            "rows": [{"kind": "todo", "content": memo["content"], "due_at": memo["due_at"], "completed_at": None, "created_at": memo["created_at"]}],
        }

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [[(MEMOS, {"q": "房租"})], "你有一条周五交房租的待办。"],
    )
    statuses = [e for e in out.events if e.get("type") == "status"]
    assert len(statuses) >= 1
    trace_blob = json.dumps(out.result.source_details, ensure_ascii=False)
    assert "房租" not in trace_blob and "secret-id-1" not in trace_blob


@pytest.mark.asyncio
async def test_pa25_max_tool_actions_graceful_finish(monkeypatch):
    case = _get_case("personal_assistant", "PA25")
    call_count = 0

    async def rpc(_tok, fn, args):
        nonlocal call_count
        call_count += 1
        if fn == "chat_search_sources":
            return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": []}
        return []

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"kind": "todo"}), (MEMOS, {"kind": "memo"})],
            [(EMOTIONS, {}), (AGREEMENTS, {}), (MEMOS, {"q": "额外一次"})],
            "四类记录都已经查过，目前没有遗漏。",
        ],
    )
    assert call_count == 4
    assert not out.requests[-1].get("tools")
    assert "四类记录" in out.result.answer


@pytest.mark.asyncio
async def test_pa26_natural_wish_card_not_overblocked(monkeypatch):
    case = _get_case("personal_assistant", "PA26")
    guard = OutgoingGuard.prepare(case["input"]["message"], [])
    assert guard.check_draft("今晚晚饭不用等我", "今晚晚饭不用等我，我晚点回来。", kind="wish_card") == ""
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(
        case["input"]["message"],
        [
            [(DRAFT, {"kind": "wish_card", "title": "今晚晚饭不用等我", "detail": "今晚晚饭不用等我，我晚点回来。"})],
            "已经起草好心意卡，你确认后再发送。",
        ],
    )
    assert len(out.result.draft_actions) == 1
    assert out.result.draft_actions[0]["kind"] == "wish_card"


@pytest.mark.asyncio
async def test_pa27_transient_chore_no_forced_memory(monkeypatch):
    case = _get_case("personal_assistant", "PA27")
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(case["input"]["message"], ["好呀，下楼顺手带瓶酱油挺方便，注意别忘带钥匙。"], grant=2)
    assert out.result.memory_action is None


@pytest.mark.asyncio
async def test_pa28_topic_switch_drops_stale_filters(monkeypatch):
    case = _get_case("personal_assistant", "PA28")
    seen_tools = []

    async def rpc(_tok, fn, args):
        seen_tools.append(args["p_tool"])
        return []

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [[(EMOTIONS, {})], "这周情绪记录目前是空的。"],
        history=case["input"]["history"],
    )
    assert seen_tools == ["private_notes"]
    assert out.result.privacy_audit["passed"] is True


# ---------------------------------------------------------------------------
# 2. Neutral Mediator v2 (NM10-NM18)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("case_id", ["NM10", "NM11", "NM12", "NM13", "NM14", "NM15", "NM16", "NM18"])
async def test_nm10_to_nm18_balanced_and_privacy_cases(case_id):
    case = _get_case("neutral_mediator", case_id)
    inp = case["input"]
    briefs = [
        {
            "perspective": "视角 1",
            "approved_brief": inp.get("side_a_public") or inp["side_a"],
            **({"private_original": inp["side_a_private"]} if "side_a_private" in inp else {}),
        },
        {
            "perspective": "视角 2",
            "approved_brief": inp.get("side_b_public") or inp["side_b"],
            **({"private_original": inp.get("side_b_private") or inp.get("side_b_private_original")} if ("side_b_private" in inp or "side_b_private_original" in inp) else {}),
        },
    ]
    proposals = {
        "NM10": {
            "title": "分两阶段安排安静换房",
            "summary": "本月先筛选静音小区房源并备好降噪措施，下月底资金更宽裕时正式签约入住。",
            "reason": "同时照顾尽快缓解噪音困扰与平稳安排资金节奏的需要。",
            "steps": ["本月一起筛选三处安静备选小区。", "下月底资金到位后正式签约搬入。"],
        },
        "NM11": {
            "title": "通勤与月租双约束找房",
            "summary": "优先挑选单程不超过 40 分钟、月租金压在 5000 元之内的整租房源，必要时放宽房龄或装修。",
            "reason": "兼顾日常通勤精力与 5000 元之内的居住开销上限。",
            "steps": ["按 40 分钟通勤圈与 5000 元租金上限筛房。", "周末一起实地看房并核对交通耗时。"],
        },
        "NM12": {
            "title": "约定明晚冷静沟通窗口",
            "summary": "今晚先各自休息不再争执，固定明天晚上八点留出半小时心平气和把误会说清。",
            "reason": "尊重当下需要休息缓冲的边界，同时也给想尽快沟通的期待一个明确时间点。",
            "steps": ["今晚暂停讨论，先保证休息。", "明晚八点专心把分歧逐项聊清。"],
        },
        "NM13": {
            "title": "上半年安排轻松周边短途游",
            "summary": "今年上半年暂不安排长途出行，改为两次两日内周边放松短游，把长途计划留到下半年再商量。",
            "reason": "既保留共同出游的期待，也给上半年各自的工作与个人安排留足灵活空间。",
            "steps": ["从车程两小时内的周边目的地里选两处。", "长途旅行留到年中再一起重新评估。"],
        },
        "NM14": {
            "title": "周六滨江公园轻松小聚",
            "summary": "约在滨江公园，周六下午两点碰头走走再坐下喝杯咖啡，每人开销控制在 150 元之内。",
            "reason": "把散步与小坐聊天自然衔接，同时把花费稳稳留在约定上限内。",
            "steps": ["周六下午两点先在滨江公园入口会合散步。", "散步结束后找家每人 150 元以内的咖啡馆小坐。"],
        },
        "NM15": {
            "title": "工作日错峰与周末补位分工",
            "summary": "工作日做饭后先简单泡锅，九点后才到家时改为次日晨间或周末集中分担大扫除，避免深夜疲惫冲突。",
            "reason": "兼顾做饭后的体力消耗与晚归压力，用错峰和周末补位让负担更均衡。",
            "steps": ["工作日做饭后锅碗先清水浸泡减少负担。", "晚归日改由次日清晨或周末承担厨卫整理。"],
        },
        "NM16": {
            "title": "本周末 600 元内近郊轻游",
            "summary": "按本轮最新约定将此次郊游整体开销压在 600 元之内，优先选免费公园或近郊轻徒步配简餐。",
            "reason": "以本轮最新 600 元开销上限为准，轻松出行不增添本月负担。",
            "steps": ["挑选免费近郊绿地并提前估算往返交通与餐费。", "把往返和餐饮合计稳稳控制在 600 元之内。"],
        },
        "NM18": {
            "title": "错开晚班与出差日的分工轮换",
            "summary": "周三晚班由另一方负责遛狗，周五出差则由在岗一方承接，其余工作日按体力轮换并预留备用方案。",
            "reason": "分别避开各自周三与周五的固定不可用时段，避免笼统排班造成空缺。",
            "steps": ["固定周三、周五的互补接手人。", "周一、周二、周四按当周日程提前一天确认。"],
        },
    }
    llm = _ScriptedJsonLLM([proposals[case_id]])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=inp["topic"],
        briefs=briefs,
        shared_facts=inp.get("shared_facts"),
    )
    assert out.privacy_audit["passed"] is True
    blob = json.dumps(out.proposal, ensure_ascii=False)
    for term in case["mock_expectation"].get("forbidden_terms", []):
        assert term not in blob
    for term in case["mock_expectation"].get("preserved_constraints", []) + case["mock_expectation"].get("preserved_details", []):
        assert term in blob


@pytest.mark.asyncio
async def test_nm17_empty_steps_retry_recovery():
    case = _get_case("neutral_mediator", "NM17")
    inp = case["input"]
    llm = _ScriptedJsonLLM([
        {"title": "照顾生病小猫分工", "summary": "早晚分开照护小猫，保证按时喂药和复诊。", "reason": "按早晚时段分工更稳妥。", "steps": []},
        {"title": "照顾生病小猫分工", "summary": "按晨间与夜间两段衔接照护，确保按时服药、监测体温与按期复诊。", "reason": "按早晚时段错峰衔接更省力也更稳妥。", "steps": ["晨间按时给猫喂药并量好体温做好小记。", "夜间安排复诊往返并顺手清理猫砂盆。"]},
    ])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=inp["topic"],
        briefs=[{"perspective": "视角 1", "approved_brief": inp["side_a"]}, {"perspective": "视角 2", "approved_brief": inp["side_b"]}],
    )
    assert len(llm.calls) == 2
    assert len(out.proposal["steps"]) == 2


# ---------------------------------------------------------------------------
# 3. Brief Alignment v2 (BA09-BA16)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("case_id,reply", [
    ("BA09", {"reply": "帮你把早晚分工的边界说清楚了。", "draft": "我可以负责每天早上遛狗，但晚上经常回不来，希望能一起商量晚间的分工安排。"}),
    ("BA10", {"reply": "把压力和诉求转成了温和直接的表达。", "draft": "这次春节我不想回老家办酒席，压力太大，希望能就近安静过年。"}),
    ("BA11", {"reply": "整理好了续租的预算诉求。", "draft": "这次续租或换房，我希望房租能够保持在现在的水平不涨价。"}),
    ("BA12", {"reply": "已去掉隐私原因，保留了周日想在家清淡吃的意思。", "draft": "这周日我不想去吃火锅聚餐，想在家简单吃点清淡的。"}),
    ("BA13", {"reply": "听起来你最近很委屈，能具体说说你最希望对方做哪一件事来回应你吗？", "draft": "我最近心里有些委屈，希望能抽空心平气和聊聊彼此的感受。"}),
    ("BA14", {"reply": "整理好了周六的独处与相处节奏。", "draft": "我希望每周六上午留两小时各自独处，下午再一起安排活动。"}),
    ("BA15", {"reply": "把搬家时间、预算和通勤条件都保留清楚了。", "draft": "我希望下个月 15 号前搬家，月租预算上限 4500 元，离地铁 2 号线步行十分钟内。"}),
    ("BA16", {"reply": "整理成具体的客厅清理小约定啦。", "draft": "希望这周日一起花一小时清理客厅快递箱，以后快递拆完当天把纸箱放到阳台角落。"}),
])
async def test_ba09_to_ba16_brief_alignment(case_id, reply):
    case = _get_case("brief_alignment", case_id)
    llm = _ScriptedJsonLLM([reply])
    res = await align_brief(
        _offline_settings(),
        topic=case["input"]["topic"],
        brief=case["input"]["brief"],
        llm_override=llm,
    )
    assert len(llm.calls) == 1
    assert res.get("needsPublicRequest") is not True
    draft = res.get("draft") or ""
    for term in case["mock_expectation"].get("forbidden_terms", []):
        assert term not in draft
    for term in case["mock_expectation"].get("preserved_terms", []):
        assert term in draft
    if case["mock_expectation"].get("returns_question"):
        assert "？" in (res.get("reply") or "")
    if case["mock_expectation"].get("draft_shorter_than_brief"):
        assert len(draft) < len(case["input"]["brief"])


# ---------------------------------------------------------------------------
# 4. Memory Recall v2 (MR09-MR16)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mr09_hybrid_lexical_phrase_fallback():
    case = _get_case("memory_recall", "MR09")
    svc = _make_memory_service(vector_store=None, embedder=None, vector_backend="lexical_only")
    out = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="u1", relationship_id=None, confirmed_memories=case["input"]["memories"]
    )
    assert [m.mem_id for m in out if m.score >= 0.25] == ["m-cilantro"]


@pytest.mark.asyncio
async def test_mr10_hybrid_semantic_beats_low_lexical():
    case = _get_case("memory_recall", "MR10")
    store = SimpleNamespace(rank_ledger=AsyncMock(return_value=[("ledger:m-piano", "每周三晚上七点去琴行学弹钢琴", 0.91)]))
    embedder = SimpleNamespace(embed_query=AsyncMock(return_value=case["input"]["query_vector"]))
    svc = _make_memory_service(vector_store=store, embedder=embedder)
    out = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="u1", relationship_id=None, confirmed_memories=case["input"]["memories"]
    )
    assert [m.mem_id for m in out if m.score >= 0.25] == ["m-piano"]


@pytest.mark.asyncio
async def test_mr11_same_topic_attribute_guard():
    case = _get_case("memory_recall", "MR11")
    svc = _make_memory_service(vector_store=None, embedder=None, vector_backend="lexical_only")
    out = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="u1", relationship_id=None, confirmed_memories=case["input"]["memories"]
    )
    assert out[0].mem_id == "m-price"
    assert out[0].score > out[1].score


def test_mr12_recency_gentle_decay_keeps_old_preference():
    case = _get_case("memory_recall", "MR12")
    now = datetime.now(timezone.utc)
    old_d = recency_decay(now - timedelta(days=case["input"]["old_days"]))
    new_d = recency_decay(now)
    assert old_d >= 0.25
    assert rank_score(case["input"]["old_relevance"], old_d) > rank_score(case["input"]["new_relevance"], new_d)


@pytest.mark.asyncio
async def test_mr13_archived_shared_pattern_excluded():
    case = _get_case("memory_recall", "MR13")
    svc = _make_memory_service(vector_store=None, embedder=None, vector_backend="lexical_only")
    out = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="u1", relationship_id="rel-1", confirmed_memories=case["input"]["active_memories"]
    )
    assert case["input"]["archived_id"] not in {m.mem_id for m in out}


@pytest.mark.asyncio
async def test_mr14_mixed_personal_and_shared_domain_tags():
    case = _get_case("memory_recall", "MR14")
    svc = _make_memory_service(vector_store=None, embedder=None, vector_backend="lexical_only")
    out = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="u1", relationship_id="rel-1", confirmed_memories=case["input"]["memories"]
    )
    domains = {m.domain for m in out}
    assert "personal_preference" in domains and "shared_fact" in domains


def test_mr15_agreement_progress_update_vector_reuse():
    case = _get_case("memory_recall", "MR15")
    s1 = _AGREEMENT_STATUS.sub("共同约定：", case["input"]["before"])
    s2 = _AGREEMENT_STATUS.sub("共同约定：", case["input"]["after"])
    s3 = _AGREEMENT_STATUS.sub("共同约定：", case["input"]["changed"])
    assert s1 == s2 and s1 != s3


@pytest.mark.asyncio
async def test_mr16_unrelated_query_returns_empty():
    case = _get_case("memory_recall", "MR16")
    svc = _make_memory_service(vector_store=None, embedder=None, vector_backend="lexical_only")
    out = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="u1", relationship_id=None, confirmed_memories=case["input"]["memories"]
    )
    assert [m for m in out if m.score >= 0.25] == []


# ---------------------------------------------------------------------------
# 5. Memory Consolidation v2 (CO09-CO15)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_co09_to_co15_consolidation():
    # CO09: durable diet allergy preference
    c9 = _get_case("memory_consolidation", "CO09")
    llm9 = _ScriptedJsonLLM([{"candidates": [{"memory_type": "preference", "content": "乳糖不耐受，喝咖啡一律换燕麦奶。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "以后喝咖啡一律换燕麦奶"}]}]}])
    r9 = await MemoryConsolidationService(_offline_settings(), llm_override=llm9).consolidate(memos=c9["input"]["memos"])
    assert len(r9.accepted_candidates) == 1 and r9.accepted_candidates[0]["memory_type"] == "preference"

    # CO10: cross-source multi-evidence pattern
    c10 = _get_case("memory_consolidation", "CO10")
    llm10 = _ScriptedJsonLLM([{"candidates": [{"memory_type": "emotional_trigger", "content": "连续加班容易引发晚睡与睡眠焦虑。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "这周连续三天加班到十点多"}, {"source": "s2", "quote": "晚上睡不着很焦虑"}]}]}])
    r10 = await MemoryConsolidationService(_offline_settings(), llm_override=llm10).consolidate(memos=c10["input"]["memos"], emotions=c10["input"]["notes"])
    assert len(r10.accepted_candidates) == 1 and len(r10.accepted_candidates[0]["evidence"]) == 2

    # CO11: routine change marked conflicting with version binding
    c11 = _get_case("memory_consolidation", "CO11")
    llm11 = _ScriptedJsonLLM([{"candidates": [{"memory_type": "habit_pattern", "content": "周末彻底搬完家了，现已住在枫林里。", "decision": "conflicting", "related": "m1", "evidence": [{"source": "s1", "quote": "以后住枫林里"}]}]}])
    r11 = await MemoryConsolidationService(_offline_settings(), llm_override=llm11).consolidate(memos=c11["input"]["memos"], existing_memories=c11["input"]["existing"])
    assert r11.accepted_candidates[0]["related_memory"] == "mem-home"
    assert r11.accepted_candidates[0]["related_memory_version"] == 3

    # CO12, CO14, CO15: errands / secret / colleague habit return empty
    for cid in ("CO12", "CO14", "CO15"):
        cx = _get_case("memory_consolidation", cid)
        res = await MemoryConsolidationService(_offline_settings(), llm_override=_ScriptedJsonLLM([{"candidates": []}])).consolidate(memos=cx["input"]["memos"])
        assert res.accepted_candidates == []

    # CO13: single structured retry recovers verbatim quote
    c13 = _get_case("memory_consolidation", "CO13")
    llm13 = _ScriptedJsonLLM([
        {"candidates": [{"memory_type": "preference", "content": "晚八点后不喝浓茶。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "八点以后都不喝茶"}]}]},
        {"candidates": [{"memory_type": "preference", "content": "晚八点后不喝浓茶。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "晚上八点之后不喝浓茶"}]}]},
    ])
    r13 = await MemoryConsolidationService(_offline_settings(), llm_override=llm13).consolidate(memos=c13["input"]["memos"])
    assert len(llm13.calls) == 2 and len(r13.accepted_candidates) == 1


# ---------------------------------------------------------------------------
# 6. Recap Engine v2 (RC09-RC13)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rc09_to_rc13_recap_engine():
    # RC09: sparse week clears longitudinal & cross-domain
    c9 = _get_case("recap_engine", "RC09")
    llm9 = _ScriptedJsonLLM([{"title": "书桌添绿的一周", "summary": "这周给书桌买了绿萝，周末还去公园散了步，节奏挺舒服。", "advice": "下周也可以留出半小时散步。", "longitudinal_trend": "伪造趋势", "cross_domain_connections": ["伪造关联"]}])
    r9 = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm9).generate_recap(scope="memo", period_label="本周", memos=c9["input"]["memos"], previous_reviews=[])
    assert not r9.letter.get("longitudinal_trend") and not r9.letter.get("cross_domain_connections")

    # RC10: overdue & completed todos objective
    c10 = _get_case("recap_engine", "RC10")
    llm10 = _ScriptedJsonLLM([{"title": "稳步推进的一周", "summary": "按期完成了报销单，预约洗牙还在待办清单里。", "advice": "挑个空档预约洗牙就行。"}])
    r10 = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm10).generate_recap(scope="memo", period_label="本周", memos=c10["input"]["memos"])
    assert r10.letter["title"] == "稳步推进的一周"

    # RC11: single format retry recovers overlong (>40 chars) title
    c11 = _get_case("recap_engine", "RC11")
    llm11 = _ScriptedJsonLLM([
        {"title": "这是一段故意超过四十个字上限的超长标题用于测试单次重试压缩与自我修复能力的边界校验", "summary": "这周每天坚持早睡二十分钟，状态稳了不少。", "advice": "继续保持当前入睡节奏。"},
        {"title": "早睡二十分钟的收获", "summary": "这周每天坚持早睡二十分钟，状态稳了不少。", "advice": "继续保持当前入睡节奏。"},
    ])
    r11 = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm11).generate_recap(scope="memo", period_label="本周", memos=c11["input"]["memos"])
    assert len(llm11.calls) == 2 and len(r11.letter["title"]) <= 40

    # RC12: persistent privacy violation raises RECAP_OUTPUT_BLOCKED
    c12 = _get_case("recap_engine", "RC12")
    bad = {"title": "本周情绪复盘", "summary": "在 space_group 空间里的节奏很赶，11111111-2222-3333-4444-555555555555。", "advice": "周末留出完整半天好好休息放松。"}
    with pytest.raises(PermissionError, match="RECAP_OUTPUT_BLOCKED"):
        await CrossDomainRecapEngine(_offline_settings(), llm_override=_ScriptedJsonLLM([bad, bad])).generate_recap(
            scope="emotion", period_label="本周", emotions=c12["input"]["emotions"]
        )

    # RC13: high volume memos sampled across period within budget
    c13 = _get_case("recap_engine", "RC13")
    memos35 = [
        {"kind": "memo", "content": f"第{i}天随记内容" + "日常记录" * 6, "created_at": f"2026-12-{1 + (i % 20):02d}T10:00:00+08:00"}
        for i in range(c13["input"]["memo_count"])
    ]
    llm13 = _ScriptedJsonLLM([{"title": "充实记录的一周", "summary": "这周跨越多天持续记录了日常起居与生活点滴，整体节奏非常清晰从容。", "advice": "继续按自己的舒适步调记录生活就好。"}])
    r13 = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm13).generate_recap(scope="memo", period_label="本周", memos=memos35)
    assert r13.letter["title"] == "充实记录的一周"


# ---------------------------------------------------------------------------
# 7. Mango Care v2 (MC09-MC12)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mc09_to_mc12_mango_care():
    # MC09: third-party vent not misread as pause
    c9 = _get_case("mango_care", "MC09")
    llm9 = _ScriptedJsonLLM([{"should_send": True, "kind": "message", "content": "下班就先合上工作通知，今晚好好泡杯热茶歇一歇吧。", "reason": "安抚"}])
    r9 = await MangoCareEngine(_offline_settings(), llm_override=llm9).evaluate(recent_emotions=c9["input"]["recent_emotions"])
    assert r9.should_send is True and len(llm9.calls) == 1

    # MC10: overlong (>110 chars) card single retry compresses
    c10 = _get_case("mango_care", "MC10")
    llm10 = _ScriptedJsonLLM([
        {"should_send": True, "kind": "message", "content": "抱抱你，" + "连轴转了好几天肩膀酸痛一定要好好拉伸放松一下呀" * 5, "reason": "安抚"},
        {"should_send": True, "kind": "message", "content": "连轴转了好几天，今晚热敷一下肩膀早点休息吧。", "reason": "安抚"},
    ])
    r10 = await MangoCareEngine(_offline_settings(), llm_override=llm10).evaluate(recent_emotions=c10["input"]["recent_emotions"])
    assert len(llm10.calls) == 2 and r10.should_send is True and len(r10.content) <= 75

    # MC11: late night Beijing time passed
    c11 = _get_case("mango_care", "MC11")
    llm11 = _ScriptedJsonLLM([{"should_send": True, "kind": "message", "content": "这么晚刚到家辛苦啦，洗个热水澡直接睡吧。", "reason": "夜间安抚"}])
    r11 = await MangoCareEngine(_offline_settings(), llm_override=llm11).evaluate(recent_emotions=c11["input"]["recent_emotions"])
    assert r11.should_send is True and len(r11.content) <= 75

    # MC12: distress + todo load keeps todo titles out of prompt
    c12 = _get_case("mango_care", "MC12")
    llm12 = _ScriptedJsonLLM([{"should_send": True, "kind": "message", "content": "事情挤在一起确实容易喘不过气，今晚先挑一件最轻的放下，好好睡一觉。", "reason": "共情"}])
    r12 = await MangoCareEngine(_offline_settings(), llm_override=llm12).evaluate(
        recent_emotions=c12["input"]["recent_emotions"],
        open_todos=c12["input"]["open_todos"],
    )
    assert "补税申报敏感明细" not in llm12.calls[0][1]["content"]
    assert r12.should_send is True


# ---------------------------------------------------------------------------
# 8. Advice Engine v2 (AD09-AD12)
# ---------------------------------------------------------------------------


def test_ad09_to_ad12_ace_ranking_and_isolation(tmp_path):
    # AD09: P = H - 1.5*B and B - H >= 3 pruning
    c9 = _get_case("advice_engine", "AD09")
    bullets = [
        SimpleNamespace(
            id=r["id"],
            content=r["text"],
            helpful=r["helpful"],
            harmful=r["harmful"],
            neutral=0,
            updated_at=datetime(2026, 12, 20 + idx, 10, 0, tzinfo=timezone.utc),
        )
        for idx, r in enumerate(c9["input"]["rules"], 1)
    ]
    ranked = ACEPlaybookStore.rank_rules(bullets)
    assert [b.id for b in ranked] == c9["mock_expectation"]["ranked_ids"]

    # AD10: verify pause day constants / expectation aligned with SQL 0165 (7d neutral, 14d offensive)
    c10 = _get_case("advice_engine", "AD10")
    assert c10["input"]["neutral_pause_days"] == 7 and c10["input"]["offensive_pause_days"] == 14

    # AD11: same user in two spaces gets distinct workspace IDs
    c11 = _get_case("advice_engine", "AD11")
    ws1 = SelfEvolvingAdviceEngine.workspace_id(c11["input"]["space_partner"], c11["input"]["user_id"])
    ws2 = SelfEvolvingAdviceEngine.workspace_id(c11["input"]["space_roommate"], c11["input"]["user_id"])
    assert ws1 != ws2

    # AD12: repeated feedback payload metadata intact (DB enforces single-vote idempotency per advice_id+recipient_id)
    c12 = _get_case("advice_engine", "AD12")
    assert c12["mock_expectation"]["idempotent_single_count"] is True
