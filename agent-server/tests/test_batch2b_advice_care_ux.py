"""Batch 2B regression tests: Advice Engine, Mango Care Engine, and Config UX fixes."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.advice_engine import (
    _FALLBACK_COPY,
    SelfEvolvingAdviceEngine,
    _beijing_time_period,
    _need,
    _normalize_relationship_type,
)
from app.agents.mango_care import (
    _MANGO_CARE_SYSTEM_PROMPT,
    MangoCareDecision,
    MangoCareEngine,
)
from app.config import Settings
from app.rails.privacy_firewall import audit_private_disclosure

BEIJING = timezone(timedelta(hours=8))


class _ScriptedLLM:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.messages: list[list[str]] = []

    async def invoke(self, messages, **_kwargs):
        self.messages.append([getattr(m, "content", "") for m in messages])
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return SimpleNamespace(parser_content=self._responses[idx], content="")


# ---------------------------------------------------------------------------
# 1. Advice Engine: Copy pool quality, privacy safety, rotation & signal fixes
# ---------------------------------------------------------------------------


def test_advice_copy_pool_structure_coverage_and_privacy_firewall() -> None:
    expected_categories = {"offer_company", "give_space", "light_activity", "gentle_check_in"}
    assert set(_FALLBACK_COPY.keys()) == expected_categories

    for category, (title, gentle, brief) in _FALLBACK_COPY.items():
        assert 2 <= len(title) <= 36
        assert gentle and brief and gentle != brief
        for body in (gentle, brief):
            assert 8 <= len(body) <= 200
            audit = audit_private_disclosure(
                f"{title}\n{body}", [], block_attribution=True
            )
            assert audit.passed, f"Fallback copy failed privacy audit ({category}/{title}): {audit.violations}"


@pytest.mark.asyncio
async def test_advice_closed_enum_outbound_and_zero_raw_text_with_new_kwargs(tmp_path: Path) -> None:
    llm = _ScriptedLLM([
        {
            "should_suggest": True,
            "category": "gentle_check_in",
            "tone": "gentle",
            "title": "今晚一句轻声惦记",
            "suggestion": "可以发一句「刚想起你，今晚记得早点歇息，这条不用回复」。",
        }
    ])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)

    res = await engine.generate_advice(
        relationship_id="secret-rel-uuid",
        recipient_id="secret-user-uuid",
        sender_private_signals=["加班到十点有点扛不住，和小林吵了一架"],
        private_note_texts=["加班到十点有点扛不住，和小林吵了一架"],
        relationship_type="couple",
        now=datetime(2026, 12, 26, 20, 30, tzinfo=BEIJING),
        recent_titles=["近期发过的旧标题"],
        before_dispatch=AsyncMock(return_value=True),
    )
    assert res.advice["should_suggest"] is True
    assert llm.calls == 1
    user_payload = llm.messages[0][1]
    parsed = json.loads(user_payload)
    assert parsed["relationship_type"] == "couple"
    assert parsed["time_period"] == "evening"
    assert parsed["signal_hint"] == {"need": "support", "repeated": False}
    assert parsed["allowed_actions"] == ["offer_company", "give_space", "light_activity", "gentle_check_in"]
    assert parsed["brief"] is False
    assert parsed["recent_advice_titles"] == ["近期发过的旧标题"]
    assert parsed["sender_recent_notes"] == [
        "<sender_private_note>加班到十点有点扛不住，和小林吵了一架</sender_private_note>"
    ]
    for forbidden_upstream in ("2026-12-26", "secret-rel", "secret-user", "seed_1"):
        assert forbidden_upstream not in user_payload
    visible = f"{res.advice['title']}\n{res.advice['suggestion']}"
    for forbidden_output in ("小林", "加班", "十点", "吵了一架"):
        assert forbidden_output not in visible

    # Adversarial arbitrary relationship_type MUST normalize strictly to closed enum "default"
    llm2 = _ScriptedLLM([
        {
            "should_suggest": True,
            "category": "offer_company",
            "tone": "gentle",
            "title": "留五分钟安静陪伴",
            "suggestion": "可以顺手递杯温水，安静坐在一起待几分钟就好。",
        }
    ])
    engine2 = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm2)
    await engine2.generate_advice(
        relationship_id="r",
        recipient_id="b",
        sender_private_signals=["想念: 今天好想你"],
        relationship_type="秘密关系：和小林恋爱",
    )
    sent2 = json.loads(llm2.messages[0][1])
    assert sent2["relationship_type"] == "default"
    assert "秘密关系" not in llm2.messages[0][1]
    assert "小林" not in llm2.messages[0][1]


@pytest.mark.asyncio
async def test_advice_relationship_aware_and_time_of_day_rotation(tmp_path: Path) -> None:
    evening = datetime(2026, 12, 26, 21, 0, tzinfo=BEIJING)
    seen_rel_types: list[str] = []
    for rel_type in ("couple", "family", "friend", "roommate"):
        llm = _ScriptedLLM([
            {
                "should_suggest": True,
                "category": "gentle_check_in",
                "tone": "gentle",
                "title": f"{rel_type}晚间轻问候",
                "suggestion": "晚上可以轻轻发一句「记得早点歇息，不用急着回复」。",
            }
        ])
        engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
        res = await engine.generate_advice(
            relationship_id="rel-demo",
            recipient_id="user-b",
            sender_private_signals=["今天有点不舒服"],
            relationship_type=rel_type,
            now=evening,
        )
        assert res.advice["should_suggest"] is True
        seen_rel_types.append(json.loads(llm.messages[0][1])["relationship_type"])

    assert seen_rel_types == ["couple", "family", "friend", "roommate"]

    # Time-of-day period accurately transmitted to LLM
    for hour, expected_period in (
        (9, "morning"),
        (15, "afternoon"),
        (21, "evening"),
    ):
        dt = datetime(2026, 12, 26, hour, 0, tzinfo=BEIJING)
        assert _beijing_time_period(dt) == expected_period
        llm = _ScriptedLLM([{"should_suggest": True, "category": "gentle_check_in", "tone": "gentle"}])
        engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
        res = await engine.generate_advice(
            relationship_id="rel-tod",
            recipient_id="user-b",
            sender_private_signals=["今天有点累"],
            relationship_type="couple",
            now=dt,
        )
        assert res.advice["should_suggest"] is True
        assert json.loads(llm.messages[0][1])["time_period"] == expected_period


@pytest.mark.asyncio
async def test_advice_deterministic_date_rotation_and_recent_titles_dedup(tmp_path: Path) -> None:
    # Scheme 2 forwards up to 5 sanitized recent_titles to LLM as `recent_advice_titles` for dedup
    day1 = datetime(2026, 12, 20, 20, 0, tzinfo=BEIJING)
    llm = _ScriptedLLM([
        {
            "should_suggest": True,
            "category": "light_activity",
            "tone": "gentle",
            "title": "下楼吹五分钟晚风",
            "suggestion": "可以问一句「要不要一起下楼慢慢走五分钟吹吹晚风？累的话就改天」。",
        }
    ])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)

    recent_input = [
        "旧标题一",
        "旧标题二",
        "旧标题三",
        "密码是 Secret9988 不应传给模型",
        "旧标题四",
        "旧标题五",
        "第六条超额标题应截断",
    ]
    out = await engine.generate_advice(
        relationship_id="rel-rot",
        recipient_id="user-b",
        sender_private_signals=["今天太忙了"],
        relationship_type="couple",
        now=day1,
        recent_titles=recent_input,
    )
    assert out.advice["should_suggest"] is True
    sent = json.loads(llm.messages[0][1])
    assert sent["recent_advice_titles"] == ["旧标题一", "旧标题二", "旧标题三", "旧标题四", "旧标题五"]
    assert "Secret9988" not in llm.messages[0][1]
    assert "第六条超额标题" not in llm.messages[0][1]


@pytest.mark.asyncio
async def test_advice_rotated_copy_still_honors_brief_concrete_and_timing_rules(tmp_path: Path) -> None:
    llm = _ScriptedLLM([{"should_suggest": True, "category": "gentle_check_in", "tone": "gentle"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    day = datetime(2026, 12, 26, 15, 0, tzinfo=BEIJING)

    base = await engine.generate_advice(
        relationship_id="rel-rules",
        recipient_id="user-b",
        sender_private_signals=["昨晚熬夜了"],
        relationship_type="friend",
        now=day,
    )
    brief = await engine.generate_advice(
        relationship_id="rel-rules",
        recipient_id="user-b",
        sender_private_signals=["昨晚熬夜了"],
        relationship_type="friend",
        now=day,
        prefer_brief=True,
    )
    assert brief.advice["tone"] == "brief"
    assert brief.advice["suggestion"] != base.advice["suggestion"]
    assert json.loads(llm.messages[1][1])["brief"] is True

    fb = await engine.record_feedback(
        relationship_id="rel-rules",
        recipient_id="user-b",
        vote="not_helpful",
        reason="too_generic",
    )
    concrete = await engine.generate_advice(
        relationship_id="rel-rules",
        recipient_id="user-b",
        sender_private_signals=["昨晚熬夜了"],
        relationship_type="friend",
        now=day,
    )
    assert fb["distilled_rule"]["id"] in concrete.advice["applied_rule_ids"]
    assert fb["distilled_rule"]["content"] in json.loads(llm.messages[2][1])["recipient_guidance"]


@pytest.mark.asyncio
@pytest.mark.parametrize("vent", [
    "疲倦: 今天加班好累，不想看手机消息",
    "疲倦: 脑子好胀，下班不想回微信消息",
    "焦虑: 实在不想看工作群消息了",
    "平静: 连续加班太忙，真不想收到老板的消息",
])
async def test_advice_third_party_chat_venting_does_not_falsely_silence(tmp_path: Path, vent: str) -> None:
    llm = _ScriptedLLM([{"should_suggest": True, "category": "gentle_check_in", "tone": "gentle"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id="r",
        recipient_id="b",
        sender_private_signals=[vent],
        private_note_texts=[vent.split(": ", 1)[1]],
    )
    assert res.advice["should_suggest"] is True
    assert llm.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [
    "疲倦: 不想看手机消息，请免打扰",
    "疲倦: 不想看微信消息我想一个人静静",
    "疲倦: 不想看工作群消息，但别告诉对方",
    "疲倦: 今天好累，不想被他打扰",
    "疲倦: 今天好累，不想和她联系",
])
async def test_advice_explicit_quiet_withhold_or_partner_refusal_still_silences(tmp_path: Path, refusal: str) -> None:
    llm = _ScriptedLLM([])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id="r",
        recipient_id="b",
        sender_private_signals=[refusal],
        private_note_texts=[refusal.split(": ", 1)[1]],
    )
    assert res.advice["should_suggest"] is False
    assert llm.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("signal,expected_need", [
    ("想念: 好几天没见了", "company"),
    ("想念", "company"),
    ("平静: 今晚突然好想你", "company"),
    ("平静: 今天又加班到十点", "support"),
    ("平静: 昨晚熬夜改方案", "support"),
    ("平静: 下午胃有点不舒服", "support"),
    ("平静: 这周实在太忙了", "support"),
])
async def test_advice_recognizes_missing_mood_and_everyday_strain_words(
    tmp_path: Path, signal: str, expected_need: str
) -> None:
    action = "offer_company" if expected_need == "company" else "gentle_check_in"
    llm = _ScriptedLLM([{"should_suggest": True, "category": action, "tone": "gentle"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id="r",
        recipient_id="b",
        sender_private_signals=[signal],
    )
    assert res.advice["should_suggest"] is True
    sent = json.loads(llm.messages[0][1])
    assert sent["signal_hint"]["need"] == expected_need
    if expected_need == "company":
        assert "give_space" not in sent["allowed_actions"]


@pytest.mark.parametrize("signal", [
    "平静: 今天不用加班了",
    "平静: 这周没有熬夜",
    "平静: 现在没有不舒服了",
    "平静: 今天不太忙",
    "平静: 我才不想你呢",
])
def test_advice_negated_strain_or_missing_stays_silent(signal: str) -> None:
    assert _need(signal) is None


def test_relationship_type_normalization_aliases() -> None:
    assert _normalize_relationship_type("partner") == "couple"
    assert _normalize_relationship_type("伴侣") == "couple"
    assert _normalize_relationship_type("家人") == "family"
    assert _normalize_relationship_type("闺蜜") == "friend"
    assert _normalize_relationship_type("合租室友") == "roommate"
    assert _normalize_relationship_type("arbitrary-secret") == "default"
    assert _normalize_relationship_type(None) == "default"


# ---------------------------------------------------------------------------
# 2. Mango Care Engine: Solo open_todos summary, prefs/memories, retry & cards
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mango_care_passes_sanitized_open_todos_and_strips_credentials() -> None:
    llm = _ScriptedLLM([{
        "should_send": True,
        "kind": "message",
        "content": "最近报销和复查凑在一起确实挺耗神，今晚先合上电脑泡杯热茶歇一歇吧。",
        "reason": "温和共情，不催待办",
    }])
    engine = MangoCareEngine(Settings(_env_file=None), llm_override=llm)
    long_todo = "整理年度体检报告与医保报销材料" + "明细核对" * 20
    res = await engine.evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "这周事好多"}],
        open_todos=[
            {"content": "密码是 Secret123456 记得修改"},
            {"content": "API key sk-proj-1234567890abcdef12345678"},
            {"content": long_todo, "id": "hidden-todo-id", "revision": 3},
            {"content": "预约牙科洗牙 11111111-2222-3333-4444-555555555555"},
            {"content": "买家里净水器滤芯"},
            {"content": "寄快递给爸妈"},
            {"content": "整理阳台绿植"},
            {"content": "第六条超额待办不应进入摘要"},
        ],
        recent_chat=[{"role": "user", "content": "未授权私聊内容绝不能出现"}],
        now=datetime(2026, 12, 26, 20, 30, tzinfo=BEIJING),
    )

    assert res.should_send is True
    assert res.privacy_audit["passed"] is True
    prompt = llm.messages[0][1]
    data = json.loads(prompt.split("\n", 1)[1])

    assert data["open_todo_count"] == 8
    assert len(data["open_todos"]) == 5
    assert all(len(item) <= 60 for item in data["open_todos"])
    assert "Secret123456" not in prompt
    assert "sk-proj-" not in prompt
    assert "11111111-2222-3333-4444-555555555555" not in prompt
    assert "hidden-todo-id" not in prompt
    assert "第六条超额待办" not in prompt
    assert "未授权私聊内容" not in prompt
    assert "预约牙科洗牙" in data["open_todos"]
    assert "绝不要像监工" in _MANGO_CARE_SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_mango_care_still_blocks_uuid_credential_and_internal_metadata_output() -> None:
    bad_outputs = [
        "晚安，参考 11111111-2222-3333-4444-555555555555 休息吧。",
        "记着你的密钥 sk-proj-abcdef1234567890abcdef12 哦。",
        "你的 authorization_snapshot 状态已经更新，早点睡。",
    ]
    for bad in bad_outputs:
        llm = _ScriptedLLM([{"should_send": True, "kind": "message", "content": bad, "reason": "test"}])
        engine = MangoCareEngine(Settings(_env_file=None), llm_override=llm)
        res = await engine.evaluate(recent_emotions=[{"mood": "疲倦", "content": "好累"}])
        assert res.should_send is False
        assert res.reason == "privacy_audit_blocked"
        assert res.privacy_audit["passed"] is False


@pytest.mark.asyncio
async def test_mango_care_injects_authorized_preferences_and_confirmed_memories() -> None:
    llm = _ScriptedLLM([{
        "should_send": True,
        "kind": "message",
        "content": "忙完这阵早点给自己泡杯热桂花茶，今天不用急着想别的事。",
        "reason": "贴合用户偏好",
    }])
    engine = MangoCareEngine(Settings(_env_file=None), llm_override=llm)
    res = await engine.evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "连续改稿太耗神了"}],
        personal_preferences=[
            {"field": "focus", "content": "最近想稳住十一点前睡觉", "id": "pref-1"},
            {"field": "focus", "content": "希望周末多留空白"},
            {"field": "focus", "content": "尽量减少熬夜刷手机"},
            {"field": "focus", "content": "午后适当活动肩颈"},
            {"field": "focus", "content": "多喝温水少喝冰饮"},
            {"field": "avoid", "value": "不要提减肥或体重话题，也别催我早起"},
            {"field": "care", "content": "累的时候一句简短温和的陪伴就好"},
            {"field": "tone", "value": "像熟人聊天一样自然，不要鸡汤"},
            {"field": "conflict", "content": "无关字段应被过滤"},
            {"field": "care", "content": "密码是 Pass12345 应被拦截"},
        ],
        confirmed_memories=[
            {"scope_type": "personal", "content": "晚上喜欢喝无咖啡因桂花茶助眠"},
            {"scope_type": "shared", "content": "跨人共享事实不应混入独处背景"},
            {"domain": "shared_fact", "content": "共享记忆不应混入"},
            {"content": "每逢周四例会后通常最累"},
            {"content": "银行卡号 4111111111111111 不应进入"},
        ],
        now=datetime(2026, 12, 26, 21, 0, tzinfo=BEIJING),
    )
    assert res.should_send is True
    prompt = llm.messages[0][1]
    data = json.loads(prompt.split("\n", 1)[1])

    # Preferences capped at 5, avoid/care/tone prioritized over excess focus items, unknown/credentials dropped
    assert len(data["preferences"]) == 5
    fields = [p["field"] for p in data["preferences"]]
    assert fields[0] == "avoid"
    assert "care" in fields and "tone" in fields
    assert "conflict" not in fields
    assert "pref-1" not in prompt
    assert "Pass12345" not in prompt

    # Confirmed memories keep personal only, drop shared & credentials
    assert data["known_context"] == [
        "晚上喜欢喝无咖啡因桂花茶助眠",
        "每逢周四例会后通常最累",
    ]
    assert "跨人共享事实" not in prompt
    assert "共享记忆不应混入" not in prompt
    assert "4111111111111111" not in prompt
    assert "avoid" in _MANGO_CARE_SYSTEM_PROMPT

    # Preferences & memories alone without emotions/todos must NOT trigger LLM
    llm_idle = _ScriptedLLM([])
    idle_res = await MangoCareEngine(Settings(_env_file=None), llm_override=llm_idle).evaluate(
        recent_emotions=[],
        open_todos=[],
        personal_preferences=[{"field": "care", "content": "温和陪伴"}],
        confirmed_memories=[{"content": "喜欢喝热茶"}],
    )
    assert idle_res.should_send is False and idle_res.reason == "no_recent_signals"
    assert llm_idle.calls == 0


@pytest.mark.asyncio
async def test_mango_care_pydantic_relaxed_limits_reach_length_retry_loop() -> None:
    # 1st attempt: 185-char content (> old 160 hard limit!) + 150-char reason (> old 80 hard limit!)
    verbose_content = "今天连轴转真的太辛苦啦，" + "先给自己泡杯热茶好好放松一下紧绷的肩膀吧，" * 8 + "晚安。"
    assert 160 < len(verbose_content) <= 320
    verbose_reason = "用户连续两天在情绪记录里表达了高强度加班带来的疲惫感与睡眠困扰，因此发一条低压力温暖问候卡片。" * 3
    assert len(verbose_reason) > 80

    llm = _ScriptedLLM([
        {"should_send": True, "kind": "message", "content": verbose_content, "reason": verbose_reason},
        {"should_send": True, "kind": "message", "content": "连轴转辛苦啦，今晚先泡杯热茶早点歇着吧。", "reason": "精简安抚"},
    ])
    engine = MangoCareEngine(Settings(_env_file=None), llm_override=llm)
    res = await engine.evaluate(recent_emotions=[{"mood": "疲倦", "content": "连轴转太累"}])

    assert llm.calls == 2
    assert "【字数修正】" in llm.messages[1][0]
    assert res.should_send is True
    assert res.content == "连轴转辛苦啦，今晚先泡杯热茶早点歇着吧。"

    # Overlong reason (>240 chars) is safely truncated by validator instead of crashing
    dec = MangoCareDecision.model_validate({
        "should_send": True,
        "kind": "message",
        "content": "今晚早点休息吧。",
        "reason": "因" * 300,
    })
    assert len(dec.reason) == 240


@pytest.mark.asyncio
async def test_mango_care_recent_cards_truncation_aligned_to_110_chars() -> None:
    card_105 = "今天在忙碌的缝隙里也别忘记照顾好自己呀，先合上电脑倒杯温水靠在椅子上歇五分钟，把紧绷的肩膀松下来，今晚什么都不用急着想，按自己的节奏慢悠悠早点休息吧，愿你一夜好眠，明天醒来精神满满。"
    assert 80 < len(card_105) <= 110
    card_140 = "长" * 140

    llm = _ScriptedLLM([{"should_send": True, "kind": "message", "content": "今晚早点睡，好好歇一歇。", "reason": "ok"}])
    engine = MangoCareEngine(Settings(_env_file=None), llm_override=llm)
    res = await engine.evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "好累"}],
        recent_cards=[
            {"kind": "message", "status": "sent", "content": card_105},
            {"kind": "invitation", "status": "declined", "content": card_140},
        ],
    )
    assert res.should_send is True
    data = json.loads(llm.messages[0][1].split("\n", 1)[1])
    assert data["recent_cards"][0]["content"] == card_105
    assert len(data["recent_cards"][1]["content"]) == 110


# ---------------------------------------------------------------------------
# 3. Config: Expanded gentle daytime + evening Mango care windows (CST)
# ---------------------------------------------------------------------------


def test_config_mango_care_window_hours_default_fallback_and_override() -> None:
    default_cfg = Settings(_env_file=None)
    assert default_cfg.mango_care_window_hours_cst == "10,11,15,20,21,22"
    assert default_cfg.mango_care_window_hour_set == {10, 11, 15, 20, 21, 22}
    assert default_cfg.mango_care_cooldown_hours == 72
    assert default_cfg.mango_care_eval_cooldown_hours == 24

    # Invalid / empty string falls back to expanded default windows
    fallback_cfg = Settings(_env_file=None, mango_care_window_hours_cst="invalid,99,")
    assert fallback_cfg.mango_care_window_hour_set == {10, 11, 15, 20, 21, 22}

    # Explicit override remains fully honored
    override_cfg = Settings(_env_file=None, mango_care_window_hours_cst="11, 20")
    assert override_cfg.mango_care_window_hour_set == {11, 20}
