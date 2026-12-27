"""Tests for closed-enum-zero-leak-advisor."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from openjiuwen.core.single_agent.rail.base import AgentCallbackContext, AgentCallbackEvent, ModelCallInputs

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tool_mod = _load("tools/zero_leak_advisor_tool.py", "zero_leak_advisor_tool_test")
rail_mod = _load("rails/zero_leak_outbound_rail.py", "zero_leak_outbound_rail_test")


@pytest.mark.asyncio
async def test_local_signal_extraction_respects_quiet_recovery_and_other_subject() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    empty_res = await tool.invoke({})
    assert empty_res["success"] is False

    # Quiet / withhold stops any outbound suggestion
    quiet = await tool.invoke(
        {"action": "extract_safe_signals", "notes": ["今天太累了，但是先别告诉对方，我想自己静静。"]}
    )
    assert quiet["success"] is True
    assert quiet["eligible"] is False
    assert quiet["outbound_payload"] is None

    # Recovered note clears prior strain
    recovered = await tool.invoke(
        {"action": "extract_safe_signals", "notes": ["中午有点累，睡完午觉已经缓过来了。"]}
    )
    assert recovered["eligible"] is False

    # Talking about a coworker is ignored
    other = await tool.invoke(
        {"action": "extract_safe_signals", "notes": ["同事今天压力很大很崩溃。"]}
    )
    assert other["eligible"] is False

    # Actionable repeated overload without activity request
    valid = await tool.invoke(
        {
            "action": "extract_safe_signals",
            "notes": ["今天CPU烧了好烦躁", "还是有点透支，不想听歌也不想出门"],
            "prefer_brief": True,
        }
    )
    assert valid["eligible"] is True
    payload = valid["outbound_payload"]
    assert payload["need"] == "overload"
    assert payload["repeated"] is True
    assert "light_activity" not in payload["allowed_actions"]
    assert payload["prefer_brief"] is True

    # Outbound gate accepts enum-only payload and rejects raw text leakage
    ok_gate = await tool.invoke({"action": "validate_outbound_payload", "payload": payload})
    assert ok_gate["passed"] is True

    bad_gate = await tool.invoke(
        {
            "action": "validate_outbound_payload",
            "payload": {**payload, "raw_diary": "今天和老板吵架了"},
        }
    )
    assert bad_gate["passed"] is False


@pytest.mark.asyncio
async def test_local_template_renderer_and_collision_suppression() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    rendered = await tool.invoke(
        {
            "action": "render_local_advice",
            "category": "offer_company",
            "tone": "gentle",
            "policies": ["concrete", "timing"],
            "notes": ["今天工作量太大，希望有人陪陪我"],
        }
    )
    advice = rendered["advice"]
    assert advice["should_suggest"] is True
    assert "五分钟" in advice["suggestion"]
    assert "方便" in advice["suggestion"]

    # If the user's private note shares >=4 consecutive chars with template copy, suppress silently
    collided = await tool.invoke(
        {
            "action": "render_local_advice",
            "category": "offer_company",
            "tone": "brief",
            "notes": ["我就想问一句一起待会儿吗"],
        }
    )
    assert collided["advice"]["should_suggest"] is False
    assert collided["advice"]["suppressed"] is True


@pytest.mark.asyncio
async def test_zero_leak_rail_redacts_private_outbound_and_blocks_free_text() -> None:
    rail = rail_mod.ZeroLeakOutboundRail()
    assert rail.get_callbacks()

    msg = SimpleNamespace(content="私密日记原文：今天和家人闹矛盾了，别告诉对方。")
    await rail.before_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.BEFORE_MODEL_CALL,
            inputs=ModelCallInputs(messages=[msg], tools=[], response={}),
        )
    )
    assert rail.blocked_outbound_count == 1
    assert "闹矛盾" not in msg.content

    bad_resp = SimpleNamespace(
        content=json.dumps(
            {"should_suggest": True, "category": "offer_company", "free_copy": "TA今天和老板吵架了快去安慰"},
            ensure_ascii=False,
        )
    )
    await rail.after_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.AFTER_MODEL_CALL,
            inputs=ModelCallInputs(messages=[], tools=[], response=bad_resp),
        )
    )
    assert rail.rejected_output_count == 1
    assert json.loads(bad_resp.content) == {"should_suggest": False, "category": "none"}


@pytest.mark.asyncio
async def test_third_party_msg_protection_missing_mood_and_closed_context_enums() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    assert tool_mod.PLUGIN_VERSION == "1.1.0"
    assert rail_mod.PLUGIN_VERSION == "1.1.0"

    # Venting about work group / boss messages must NOT falsely mute advice
    work_group = await tool.invoke(
        {
            "action": "extract_safe_signals",
            "notes": ["今天不想看工作群消息，好心累有点头疼"],
            "relationship_type": "伴侣",
            "time_period": "2026-12-27T10:30:00+08:00",
        }
    )
    assert work_group["eligible"] is True
    payload_wg = work_group["outbound_payload"]
    assert payload_wg["need"] == "support"
    assert payload_wg["relationship_type"] == "couple"
    assert payload_wg["time_period"] == "morning"
    assert (await tool.invoke({"action": "validate_outbound_payload", "payload": payload_wg}))["passed"] is True

    boss_msg = await tool.invoke(
        {
            "action": "extract_safe_signals",
            "notes": ["不想收老板消息，今天真的想念你"],
            "relationship_type": "roommate",
            "time_period": "evening",
        }
    )
    assert boss_msg["eligible"] is True
    payload_bm = boss_msg["outbound_payload"]
    assert payload_bm["need"] == "company"
    assert "give_space" not in payload_bm["allowed_actions"]
    assert payload_bm["relationship_type"] == "roommate"
    assert payload_bm["time_period"] == "evening"

    # Direct refusal aimed at partner / care cards STILL mutes
    real_quiet = await tool.invoke(
        {
            "action": "extract_safe_signals",
            "notes": ["今天心累，但不想收到对方的关怀消息"],
        }
    )
    assert real_quiet["eligible"] is False
    assert real_quiet["reason"] == "quiet_or_withhold_detected"

    # Invalid closed-enum values for relationship_type / time_period are rejected by outbound gate
    bad_rel = await tool.invoke(
        {
            "action": "validate_outbound_payload",
            "payload": {**payload_wg, "relationship_type": "free_text_relation"},
        }
    )
    assert bad_rel["passed"] is False

    bad_tp = await tool.invoke(
        {
            "action": "validate_outbound_payload",
            "payload": {**payload_wg, "time_period": "midnight_party"},
        }
    )
    assert bad_tp["passed"] is False


@pytest.mark.asyncio
async def test_authorized_deidentified_payload_prep_drops_focus_ids_and_credentials() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    prepared = await tool.invoke(
        {
            "action": "prepare_authorized_prompt_payload",
            "sender_recent_notes": [
                "今天不想看工作群消息，被李总骂了一顿好委屈，工单 123e4567-e89b-12d3-a456-426614174000 还没搞定"
            ],
            "sender_preferences": [
                {"field": "focus", "value": "近期专注冲刺注册会计师考试（绝不能外传给跨人建议）"},
                {"field": "avoid", "value": "不要讲大道理，别追问细节"},
                {"field": "care", "value": "累的时候喜欢喝热乌龙茶、安静待一会儿"},
                {"field": "tone", "value": "语气松弛温和，密钥 sk-proj-abcdefghijklmnop123456"},
                {"field": "conflict", "value": "先抱一下再慢慢聊"},
            ],
            "sender_memories": [
                {"scope_type": "personal", "content": "平时晚上九点以后不太想出门"},
                {"scope_type": "shared", "content": "这条属于共享记忆，不应混入 sender_memory"},
            ],
            "shared_memories": ["周末经常一起在家泡乌龙茶看老电影"],
            "recipient_guidance": [
                {"id": "ace_1a2b3c4d", "section": "tone", "content": "保持温和简短，不说教。"},
                {"id": "ace_deadbeef", "section": "avoidance", "content": "别再提医院复诊和老王"},
                "seed_1 优先给出 10 分钟内可完成的小行动",
            ],
            "recent_advice_titles": ["顺手泡杯热茶", "顺手泡杯热茶", "留五分钟安静陪伴"],
            "relationship_type": "恋人",
            "time_period": "afternoon",
        }
    )
    assert prepared["success"] is True
    assert prepared["eligible"] is True
    assert prepared["mode"] == "authorized_deidentified"

    prompt = prepared["prompt_payload"]
    prompt_str = json.dumps(prompt, ensure_ascii=False)
    assert prompt["relationship_type"] == "couple"
    assert prompt["time_period"] == "afternoon"
    assert "注册会计师" not in prompt_str
    assert "focus" not in prompt_str
    assert "sk-proj-" not in prompt_str
    assert "123e4567-e89b-12d3-a456-426614174000" not in prompt_str
    assert "ace_1a2b3c4d" not in prompt_str
    assert "seed_1" not in prompt_str
    assert "医院复诊" not in prompt_str
    assert len(prompt["sender_care_preferences"]) == 3  # avoid, care, conflict (focus & cred-bearing tone dropped)
    assert prompt["sender_care_preferences"][0].startswith("<sender_preference>【避坑边界")
    assert prompt["sender_personal_memories"] == ["<sender_memory>平时晚上九点以后不太想出门</sender_memory>"]
    assert prompt["recipient_guidance"] == ["保持温和简短，不说教。"]
    assert prompt["recent_advice_titles"] == ["顺手泡杯热茶", "留五分钟安静陪伴"]


@pytest.mark.asyncio
async def test_authorized_deidentified_four_layer_output_firewall_and_rail() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    audit_ctx = {
        "sender_raw_notes": ["今天在办公室被李总批评，晚上21:30还要核对8500元房贷账单，胃疼得睡不着"],
        "sender_pref_texts": ["累的时候喜欢喝热乌龙纯茶、别讲道理也别追问细节"],
        "sender_mem_texts": ["心情低落时最怕被追问具体发生了什么"],
        "shared_memory_texts": ["周末晚上经常一起在家泡乌龙茶听老歌"],
        "recent_advice_titles": ["今晚一起听首歌"],
    }

    # Layer 1: Strong credential / UUID / internal ID blocked
    cred_res = await tool.invoke(
        {
            "action": "audit_deidentified_output",
            "title": "轻轻问候一下",
            "suggestion": "可以顺手泡杯热茶，参考 123e4567-e89b-12d3-a456-426614174000 或 sk-proj-abcdefghijklmnop123456。",
            **audit_ctx,
            "attempt": 1,
        }
    )
    assert cred_res["passed"] is False
    assert "CREDENTIAL_OR_ID_LEAK" in cred_res["violations"]
    assert cred_res["recommended_action"] == "rewrite"

    # Layer 2: 6-gram verbatim & private details (work/boss/medical/financial/name/time/amount) blocked
    detail_res = await tool.invoke(
        {
            "action": "audit_deidentified_output",
            "title": "安慰一下吧",
            "suggestion": "听说在办公室被李总批评还胃疼，要不要早点休息别管房贷账单了？",
            **audit_ctx,
            "attempt": 2,
        }
    )
    assert detail_res["passed"] is False
    assert "PRIVATE_DETAIL_LEAK" in detail_res["violations"]
    assert "VERBATIM_QUOTE_LEAK" in detail_res["violations"]
    assert detail_res["recommended_action"] == "suppress"
    assert detail_res["fail_closed_fallback"] == {"should_suggest": False, "category": "none"}

    # Layer 3: Preference verbatim (8-gram) & cross-user attribution blocked
    pref_attr_res = await tool.invoke(
        {
            "action": "audit_deidentified_output",
            "title": "温柔陪伴",
            "suggestion": "对方最近情绪很累，因为对方偏好累的时候喜欢喝热乌龙纯茶、别讲道理。",
            **audit_ctx,
            "attempt": 1,
        }
    )
    assert pref_attr_res["passed"] is False
    assert "VERBATIM_QUOTE_LEAK" in pref_attr_res["violations"]
    assert "PRIVATE_ATTRIBUTION_LEAK" in pref_attr_res["violations"]

    # Layer 4: Duplicate recent title & diagnostic wording blocked
    dup_res = await tool.invoke(
        {
            "action": "audit_deidentified_output",
            "title": "今晚一起听首歌",
            "suggestion": "你必须马上带人去看是不是抑郁症，别拖延了。",
            **audit_ctx,
        }
    )
    assert dup_res["passed"] is False
    assert "DUPLICATE_TITLE" in dup_res["violations"]
    assert "DIAGNOSTIC_OR_PREACHY" in dup_res["violations"]

    # Clean, de-identified copy using shared memory naturally PASSES all 4 layers
    clean_res = await tool.invoke(
        {
            "action": "audit_deidentified_output",
            "title": "泡杯热茶坐一会儿",
            "suggestion": "今晚可以顺手泡杯乌龙茶放在手边，放首老歌安静待几分钟，不用找话题也不催着聊。",
            **audit_ctx,
        }
    )
    assert clean_res["passed"] is True
    assert clean_res["violations"] == []
    assert clean_res["recommended_action"] == "allow"
    assert clean_res["fail_closed_fallback"] is None

    # Rail in `authorized_deidentified` mode allows clean reply and fail-closes leaky reply
    deid_rail = rail_mod.ZeroLeakOutboundRail(
        mode="authorized_deidentified",
        **audit_ctx,
    )
    good_resp = SimpleNamespace(
        content=json.dumps(
            {
                "should_suggest": True,
                "category": "offer_company",
                "tone": "gentle",
                "title": "泡杯热茶坐一会儿",
                "suggestion": "今晚可以顺手泡杯乌龙茶放在手边，放首老歌安静待几分钟，不用找话题。",
            },
            ensure_ascii=False,
        )
    )
    await deid_rail.after_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.AFTER_MODEL_CALL,
            inputs=ModelCallInputs(messages=[], tools=[], response=good_resp),
        )
    )
    assert deid_rail.rejected_output_count == 0
    assert json.loads(good_resp.content)["should_suggest"] is True

    leaky_resp = SimpleNamespace(
        content=json.dumps(
            {
                "should_suggest": True,
                "category": "offer_company",
                "tone": "gentle",
                "title": "别再为工作难过了",
                "suggestion": "对方最近很累，被李总批评后胃疼得睡不着，赶紧去哄哄。",
            },
            ensure_ascii=False,
        )
    )
    await deid_rail.after_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.AFTER_MODEL_CALL,
            inputs=ModelCallInputs(messages=[], tools=[], response=leaky_resp),
        )
    )
    assert deid_rail.rejected_output_count == 1
    assert "PRIVATE_ATTRIBUTION_LEAK" in deid_rail.last_violations
    assert "PRIVATE_DETAIL_LEAK" in deid_rail.last_violations
    assert json.loads(leaky_resp.content) == {"should_suggest": False, "category": "none"}
