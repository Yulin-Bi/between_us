"""Regression tests for P1-B:
1. PersonalStylePlaybook guidance formatting (`format_personal_style_guidance`)
2. Advice Engine purely local shared-interest matching (100% zero-raw-text outbound)
3. MangoCareEngine `style_playbook` prompt integration
4. CrossDomainRecapEngine Saturday `memo` vs Sunday `emotion` perspective sharpening + `style_playbook`
5. BackgroundWorkerOrchestrator `_load_personal_style_playbook` wiring into recap & mango care
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import recap_engine
from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.agents.mango_care import _MANGO_CARE_SYSTEM_PROMPT, MangoCareEngine
from app.agents.recap_engine import CrossDomainRecapEngine, RecapResult, audit_recap_output
from app.config import Settings
from app.memory.ace_utility import PersonalStylePlaybook, format_personal_style_guidance
from app.memory.dual_domain import DualDomainMemoryService
from app.rails.privacy_firewall import audit_private_disclosure
from app.workers.background import BackgroundWorkerOrchestrator

BEIJING = timezone(timedelta(hours=8))


class _ScriptedLLM:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def invoke(self, messages, **_kwargs):
        self.calls.append(
            [{"role": type(m).__name__, "content": getattr(m, "content", "")} for m in messages]
        )
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        nxt = self._responses[idx]
        return SimpleNamespace(parser_content=nxt, content=json.dumps(nxt, ensure_ascii=False))


# ============================================================================
# 1. ace_utility.format_personal_style_guidance
# ============================================================================


def test_format_personal_style_guidance_filters_ranks_and_sanitizes_content_rows() -> None:
    rules = [
        {"id": "r-blank", "dimension": "verbosity", "content": "   ", "utility_score": 0.99},
        {
            "id": "r-uuid",
            "dimension": "tone",
            "content": "参考 11111111-2222-3333-4444-555555555555 保持温柔",
            "utility_score": 0.98,
        },
        {
            "id": "r-api-key",
            "dimension": "tone",
            "content": "密钥 sk-proj-1234567890abcdef1234567890 仅内部使用",
            "utility_score": 0.97,
        },
        {
            "id": "r-bank",
            "dimension": "tone",
            "content": "记录卡号 4111111111111111 时用简短语气",
            "utility_score": 0.96,
        },
        {
            "id": "r-spoken-pwd",
            "dimension": "tone",
            "content": "密码是 Secret9988 请记住",
            "utility_score": 0.95,
        },
        {
            "id": "r-low-score",
            "dimension": "verbosity",
            "content": "长篇大论逐条盘点所有待办",
            "utility_score": 0.25,
        },
        {
            "id": "r-harmful",
            "dimension": "empathy_ratio",
            "content": "直接指出问题别讲情绪",
            "helpful": 1,
            "harmful": 4,
        },
        {
            "id": "r-meta",
            "dimension": "tone",
            "content": "读取 authorization_snapshot 后再回复",
            "utility_score": 0.92,
        },
        {
            "id": "r-mid",
            "dimension": "empathy_ratio",
            "content": "先温和承接情绪，再轻巧给一条可选做法",
            "helpful": 2,
            "harmful": 0,
        },
        {
            "id": "r-top",
            "dimension": "verbosity",
            "content": "回复保持精简凝练，两三句话讲清重点即可",
            "utility_score": 0.93,
        },
        {
            "id": "r-long",
            "dimension": "recap_tone",
            "content": "复盘信像熟人寄来的温暖明信片一样舒缓自然，" + "不制造压力也不说教" * 10,
            "utility_score": 0.88,
        },
        {
            "id": "r-fourth",
            "dimension": "proactive_timing",
            "content": "主动问候尽量放在晚间收尾时段，不催促回复",
            "helpful": 4,
            "harmful": 0,
        },
        {
            "id": "r-fifth-cut",
            "dimension": "tone",
            "content": "第五条低优先级规则应被截断在 max_rules 之外",
            "utility_score": 0.55,
        },
    ]

    guidance = format_personal_style_guidance(rules, max_rules=4)
    assert len(guidance) == 4
    assert all(1 <= len(g) <= 80 for g in guidance)
    assert guidance[0] == "回复保持精简凝练，两三句话讲清重点即可"
    assert guidance[1].startswith("复盘信像熟人寄来的温暖明信片") and guidance[1].endswith("…")
    joined = "\n".join(guidance)
    for forbidden in (
        "11111111-",
        "sk-proj-",
        "4111111111111111",
        "Secret9988",
        "长篇大论",
        "直接指出问题",
        "authorization_snapshot",
        "r-top",
        "第五条低优先级",
    ):
        assert forbidden not in joined

    assert format_personal_style_guidance([]) == []
    assert format_personal_style_guidance(None) == []


def test_format_personal_style_guidance_supports_db_closed_enum_rows_and_dedups_dimension() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    pb = PersonalStylePlaybook()
    pb.record_signal("alice", "verbosity", "concise", outcome="helpful", now=now - timedelta(days=14))
    pb.record_signal("alice", "verbosity", "concise", outcome="helpful", now=now)
    pb.record_signal("alice", "verbosity", "detailed", outcome="harmful", now=now)
    pb.record_signal("alice", "empathy_ratio", "empathy_first", outcome="helpful", now=now)
    pb.record_signal("alice", "recap_tone", "structured_brief", outcome="helpful", now=now)

    rows = pb.export_owner_rows("alice")
    # Also add an unknown/corrupted option_key row to confirm fail-closed filtering
    rows.append(
        {
            "dimension": "verbosity",
            "option_key": "injected_free_text",
            "utility_meta": {"weighted_pos": 10.0, "weighted_neg": 0.0, "covered": 10},
            "updated_at": now.isoformat(),
        }
    )

    guidance = format_personal_style_guidance(rows, max_rules=4, now=now)
    assert len(guidance) == 3
    assert all(1 <= len(g) <= 80 for g in guidance)
    joined = "\n".join(guidance)
    assert "精简凝练" in joined
    assert "先承接情绪" in joined
    assert "条理清晰" in joined
    # Rejected harmful option & unknown key must not appear; zero internal enum names
    assert "展开细节" not in joined
    for raw_key in ("concise", "detailed", "empathy_first", "structured_brief", "injected_free_text", "alice"):
        assert raw_key not in joined


# ============================================================================
# 2. advice_engine.py: Scheme 2 shared memories + privacy firewall + no-activity veto
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("shared_memories", "category", "title", "suggestion", "expected_keywords"),
    [
        (
            ["我们周末喜欢一起去公园散步"],
            "light_activity",
            "约着去公园慢走十分钟",
            "可以问一句「要不要一起去公园散步透透气？不想动就改天」。",
            ("散步", "慢走"),
        ),
        (
            ["平时晚上习惯一起喝热茶和热汤"],
            "offer_company",
            "顺手备杯热茶陪一会儿",
            "今晚有空可以顺手泡杯热茶放手边，安静陪着坐几分钟就好。",
            ("热茶",),
        ),
        (
            ["很喜欢互相分享歌单听播客"],
            "light_activity",
            "分享一首轻松歌单",
            "可以发一首舒服的歌或播客链接，说句「空了慢慢听，不用急着回」。",
            ("歌", "播客"),
        ),
        (
            ["周末爱一起窝在沙发看电影和纪录片"],
            "offer_company",
            "窝在一起看半集轻松纪录片",
            "可以问一句「想不想一起窝在沙发看半集轻松纪录片？累的话随时歇着」。",
            ("纪录片",),
        ),
        (
            ["休假时喜欢一起下厨炖汤吃顿好的"],
            "gentle_check_in",
            "惦记着吃顿热乎饭菜",
            "可以发一句「今天记得好好吃顿热乎的，改天一起下厨炖汤，这条不用回」。",
            ("热乎", "下厨", "炖汤"),
        ),
    ],
)
async def test_advice_scheme2_shared_memories_tailor_copy_while_blocking_private_details(
    tmp_path: Path,
    shared_memories: list[str],
    category: str,
    title: str,
    suggestion: str,
    expected_keywords: tuple[str, ...],
) -> None:
    llm = _ScriptedLLM([
        {
            "should_suggest": True,
            "category": category,
            "tone": "gentle",
            "title": title,
            "suggestion": suggestion,
        }
    ])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)

    res = await engine.generate_advice(
        relationship_id="rel-interest-1",
        recipient_id="user-b",
        sender_private_signals=["疲倦: 今天加班方案改了五版好累"],
        private_note_texts=["今天加班方案改了五版好累"],
        shared_memories=shared_memories,
        relationship_type="couple",
        now=datetime(2026, 12, 26, 20, 30, tzinfo=BEIJING),
        before_dispatch=AsyncMock(return_value=True),
    )

    assert res.privacy_audit["passed"] is True
    assert res.advice["should_suggest"] is True
    assert res.advice["category"] == category

    upstream_raw = llm.calls[0][1]["content"]
    sent_payload = json.loads(upstream_raw)
    assert sent_payload["shared_memories"] == shared_memories
    assert sent_payload["relationship_type"] == "couple"
    assert sent_payload["time_period"] == "evening"
    assert "rel-interest-1" not in upstream_raw and "user-b" not in upstream_raw

    visible = f"{res.advice['title']}\n{res.advice['suggestion']}"
    assert any(kw in visible for kw in expected_keywords), f"Expected tailored copy, got: {visible}"
    assert "加班" not in visible and "方案" not in visible


@pytest.mark.asyncio
async def test_advice_shared_interest_respects_no_activity_veto_and_4char_overlap_guard(
    tmp_path: Path,
) -> None:
    # 1. Private note says "不想听歌" -> light_activity strictly excluded before LLM call
    llm_veto = _ScriptedLLM([
        {
            "should_suggest": True,
            "category": "offer_company",
            "tone": "gentle",
            "title": "安静递杯温水",
            "suggestion": "今晚可以顺手倒杯温水放手边，安静陪几分钟就好。",
        }
    ])
    engine_veto = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm_veto)
    res_veto = await engine_veto.generate_advice(
        relationship_id="rel-veto",
        recipient_id="user-b",
        sender_private_signals=["疲倦: 今天太累了，不想听歌"],
        private_note_texts=["今天太累了，不想听歌"],
        shared_memories=["平时喜欢听歌单和播客"],
        relationship_type="couple",
        now=datetime(2026, 12, 26, 20, 0, tzinfo=BEIJING),
    )
    assert "light_activity" not in json.loads(llm_veto.calls[0][1]["content"])["allowed_actions"]
    assert res_veto.advice["should_suggest"] is True

    # 2. Private short phrase ("慢慢散步十分钟") not in shared_memories -> blocked even across retry!
    leaky = {
        "should_suggest": True,
        "category": "light_activity",
        "tone": "gentle",
        "title": "约着慢慢散步十分钟",
        "suggestion": "可以问一句要不要出门慢慢散步十分钟，不想动就改天。",
    }
    llm_overlap = _ScriptedLLM([leaky, leaky])
    engine_overlap = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm_overlap)
    res_overlap = await engine_overlap.generate_advice(
        relationship_id="rel-ov",
        recipient_id="user-b",
        sender_private_signals=["疲倦: 慢慢散步十分钟"],
        private_note_texts=["慢慢散步十分钟"],
        shared_memories=["周末喜欢一起去公园散步"],
    )
    assert res_overlap.advice["should_suggest"] is False
    assert res_overlap.privacy_audit["suppressed_for_privacy"] is True


# ============================================================================
# 3. mango_care.py: style_playbook integration
# ============================================================================


@pytest.mark.asyncio
async def test_mango_care_injects_sanitized_style_guidance_into_signals() -> None:
    llm = _ScriptedLLM(
        [
            {
                "should_send": True,
                "kind": "message",
                "content": "忙完这阵早点歇着，泡杯温水喘口气就好。",
                "reason": "按用户偏好精简安抚",
            }
        ]
    )
    engine = MangoCareEngine(Settings(_env_file=None), llm_override=llm)
    res = await engine.evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "连轴转好累"}],
        style_playbook=[
            {
                "dimension": "verbosity",
                "option_key": "concise",
                "utility_meta": {"weighted_pos": 4.0, "weighted_neg": 0.0, "covered": 4},
            },
            {
                "dimension": "empathy_ratio",
                "content": "先温柔接住感受，再轻巧给一句可选建议",
                "utility_score": 0.9,
            },
            {
                "dimension": "tone",
                "content": "低分规则应被过滤",
                "utility_score": 0.2,
            },
            {
                "dimension": "tone",
                "content": "含秘钥 sk-proj-1234567890abcdef12345678 应被过滤",
                "utility_score": 0.99,
            },
            {
                "dimension": "tone",
                "content": "含 UUID 11111111-2222-3333-4444-555555555555 应被过滤",
                "utility_score": 0.99,
            },
        ],
        now=datetime(2026, 12, 26, 21, 0, tzinfo=BEIJING),
    )
    assert res.should_send is True
    assert "style_guidance" in _MANGO_CARE_SYSTEM_PROMPT
    user_prompt = llm.calls[0][1]["content"]
    signals = json.loads(user_prompt.split("\n", 1)[1])
    assert "style_guidance" in signals
    assert len(signals["style_guidance"]) == 2
    assert any("先温柔接住感受" in g for g in signals["style_guidance"])
    assert any("精简凝练" in g for g in signals["style_guidance"])
    for forbidden in ("低分规则", "sk-proj-", "11111111-"):
        assert forbidden not in user_prompt

    # Default style_playbook=None leaves signals clean without style_guidance key
    llm_plain = _ScriptedLLM(
        [{"should_send": True, "kind": "message", "content": "今晚早点休息吧。", "reason": "ok"}]
    )
    await MangoCareEngine(Settings(_env_file=None), llm_override=llm_plain).evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "有点累"}]
    )
    plain_signals = json.loads(llm_plain.calls[0][1]["content"].split("\n", 1)[1])
    assert "style_guidance" not in plain_signals


# ============================================================================
# 4. recap_engine.py: Dual-letter perspective sharpening & style_playbook
# ============================================================================


@pytest.mark.asyncio
async def test_recap_prompt_differentiates_memo_vs_emotion_and_injects_style_playbook() -> None:
    prompt = recap_engine._RECAP_SYSTEM_PROMPT
    # Saturday memo perspective: rhythm, milestones, micro-achievements, practical pacing, no deep emotional debrief
    assert "周六生活回顾" in prompt
    assert "微成就" in prompt
    assert "深度情绪剖析" in prompt
    # Sunday emotion perspective: emotional arc, energy ebbs/flows, recovery patterns, self-compassion, no task checklist
    assert "周日情绪回顾" in prompt
    assert "精力涨落" in prompt
    assert "恢复规律" in prompt
    assert "任务清单盘点" in prompt

    llm = _ScriptedLLM(
        [
            {
                "title": "稳住节奏的两周",
                "summary": "这两周你按自己的步调推进了整理计划，还记得在睡前留出十五分钟阅读时间。",
                "advice": "下周挑一个傍晚继续给自己留出松弛空档。",
                "cross_domain_connections": [],
                "longitudinal_trend": "",
            }
        ]
    )
    engine = CrossDomainRecapEngine(Settings(_env_file=None), llm_override=llm)
    res = await engine.generate_recap(
        scope="memo",
        period_label="最近两周",
        memos=[{"kind": "memo", "content": "完成了书桌整理和睡前阅读"}],
        style_playbook=[
            {
                "id": "secret-style-row-id",
                "dimension": "recap_tone",
                "option_key": "calm_reflective",
                "utility_meta": {"weighted_pos": 3.0, "weighted_neg": 0.0, "covered": 3},
            },
            {
                "dimension": "verbosity",
                "content": "篇幅精练清爽，少用抒情套话",
                "utility_score": 0.9,
            },
            {
                "dimension": "tone",
                "content": "含 UUID 99999999-2222-3333-4444-555555555555 应过滤",
                "utility_score": 0.99,
            },
            {
                "dimension": "tone",
                "content": "含凭证 sk-live-abcdef1234567890abcdef 应过滤",
                "utility_score": 0.99,
            },
        ],
    )
    assert res.privacy_audit["passed"] is True
    sys_msg = llm.calls[0][0]["content"]
    user_msg = llm.calls[0][1]["content"]
    assert "【个人风格偏好】" in sys_msg
    assert "篇幅精练清爽，少用抒情套话" in sys_msg
    assert "克制沉静" in sys_msg
    for forbidden in ("secret-style-row-id", "99999999-", "sk-live-", "calm_reflective"):
        assert forbidden not in sys_msg and forbidden not in user_msg

    # Internal metadata guard blocks style_guidance if echoed in letter
    leak = audit_recap_output(
        {
            "title": "回顾",
            "summary": "根据 style_guidance 你的节奏很不错。",
            "advice": "继续保持。",
        }
    )
    assert leak.passed is False and "INTERNAL_METADATA_LEAK" in leak.violations


# ============================================================================
# 5. background.py: `_load_personal_style_playbook` wired into recap & care
# ============================================================================


@pytest.mark.asyncio
async def test_background_worker_loads_and_passes_style_playbook_to_recap_and_care() -> None:
    expected_rows = [
        {
            "dimension": "verbosity",
            "option_key": "concise",
            "utility_meta": {"weighted_pos": 3.0, "weighted_neg": 0.0, "covered": 3},
        },
        {
            "dimension": "recap_tone",
            "option_key": "structured_brief",
            "utility_meta": {"weighted_pos": 2.0, "weighted_neg": 0.0, "covered": 2},
        },
    ]
    owner_uid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    playbook_rpc_owners: list[str] = []
    recap_received: list[dict] = []
    care_received: list[dict] = []
    claimed_once = False

    class StyleAwareSupabase:
        async def select_as_admin(self, table: str, params: dict):
            if table == "review_jobs":
                return [{"owner_id": owner_uid}]
            return []

        async def rpc_as_admin(self, fn_name: str, params: dict):
            nonlocal claimed_once
            if fn_name == "get_personal_style_playbook":
                playbook_rpc_owners.append(params["p_owner"])
                return expected_rows
            if fn_name == "claim_review_job":
                if claimed_once:
                    return None
                claimed_once = True
                return {"id": "rev-style-1", "token": "tok-style-1"}
            if fn_name == "review_job_context":
                return {
                    "scope": "memo",
                    "period_start": "2026-12-01T00:00:00Z",
                    "period_end": "2026-12-15T00:00:00Z",
                    "records": [
                        {"content": "周一晚上坚持十点半关电脑并整理好书桌清单"},
                        {"content": "周三下班去公园散步三公里整个人轻松了许多"},
                        {"content": "周五完成了项目复盘并把周末留给了休息"},
                        {"content": "周日早上煮了热茶慢慢看了半本小说很踏实"},
                    ],
                    "gate": {"eligible": True, "valid_records": 4, "valid_chars": 92},
                    "previous_review": None,
                    "relationship_ids": [],
                    "confirmed_memories": [],
                }
            if fn_name == "review_job_cross_domain_enrichment":
                return {
                    "companion_scope": "emotion",
                    "companion_allowed": False,
                    "companion_records": [],
                    "previous_reviews": [],
                }
            if fn_name == "finish_review_job":
                return None
            if fn_name == "list_mango_care_candidates":
                return [
                    {
                        "user_id": owner_uid,
                        "relationship_id": "rel-solo-1",
                        "source_watermark": "wm-1",
                        "source_refs": [],
                    }
                ]
            if fn_name == "read_mango_care_candidate":
                return {
                    "relationship_id": "rel-solo-1",
                    "source_watermark": "wm-1",
                    "source_refs": [],
                    "recent_emotions": [{"mood": "疲倦", "content": "加班有点累"}],
                    "open_todos": [],
                    "recent_cards": [],
                }
            if fn_name == "send_mango_care_card":
                return "card-1"
            raise AssertionError(fn_name)

    class CaptureRecap:
        async def generate_recap(self, **kwargs):
            recap_received.append(kwargs)
            return RecapResult(
                letter={
                    "title": "稳稳推进的两周",
                    "summary": "这两周你按节奏完成了项目复盘与书桌整理，还留出了散步时间。",
                    "advice": "下周继续保持十点半收尾的小习惯。",
                }
            )

    class CaptureCare:
        async def evaluate(self, **kwargs):
            care_received.append(kwargs)
            return SimpleNamespace(should_send=True, kind="message", content="今天辛苦啦，早点歇一歇吧。")

    settings = Settings(_env_file=None, llm_api_key="fake-llm")
    orch = BackgroundWorkerOrchestrator(
        settings,
        StyleAwareSupabase(),  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        CaptureRecap(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        CaptureCare(),  # type: ignore[arg-type]
    )

    recap_stats = await orch.run_recap_cycle()
    assert recap_stats == {"done": 1, "skipped": 0, "failed": 0}
    assert len(recap_received) == 1
    assert recap_received[0]["style_playbook"] == expected_rows

    care_stats = await orch.run_mango_care_cycle(force=True)
    assert care_stats["sent"] == 1
    assert len(care_received) == 1
    assert care_received[0]["style_playbook"] == expected_rows

    assert playbook_rpc_owners == [owner_uid, owner_uid]


@pytest.mark.asyncio
async def test_load_personal_style_playbook_degrades_gracefully_on_rpc_failure() -> None:
    class FailingSupabase:
        async def rpc_as_admin(self, fn_name: str, params: dict):
            raise RuntimeError("rpc_unavailable")

    settings = Settings(_env_file=None)
    orch = BackgroundWorkerOrchestrator(
        settings,
        FailingSupabase(),  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    assert await orch._load_personal_style_playbook("u-1") == []
    assert await orch._load_personal_style_playbook("") == []
