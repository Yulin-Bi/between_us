"""Batch 1C regression tests: Negotiation Backend & Privacy Firewall UX fixes."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.agents.brief_alignment import (
    PRIVATE_ONLY_REPLY,
    align_brief,
    stream_align_brief,
)
from app.agents.negotiation_privacy import confidential, public_intent, withheld_clauses
from app.agents.neutral_mediator import (
    NeutralMediatorEngine,
    SanitizeBriefsComponent,
    _MEDIATOR_SYSTEM_PROMPT,
)
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.negotiation import negotiation_facts
from app.memory.pgvector_adapter import PGVectorBaseVectorStore
from app.rails.privacy_firewall import audit_private_disclosure


# ---------------------------------------------------------------------------
# 1. privacy_firewall.py: allowed_texts & symmetric conditional attribution
# ---------------------------------------------------------------------------


def test_audit_private_disclosure_skips_ngrams_in_allowed_texts_while_blocking_secrets() -> None:
    private_orig = "我最近加班到凌晨崩溃了，希望周六下午两点在滨江公园散步，人均预算不超过 150 元。"
    approved = "希望周六下午两点在滨江公园散步，人均预算不超过 150 元。"

    # Keeping concrete agreed time/place/budget from approved brief must pass.
    clean = "建议周六下午两点在滨江公园散步，人均预算不超过 150 元，节奏轻松一些。"
    ok = audit_private_disclosure(
        clean,
        [private_orig],
        allowed_texts=[approved],
        window_size=6,
        block_attribution=True,
    )
    assert ok.passed is True and ok.violations == []

    # Leaking the unapproved private part must still be strictly blocked.
    leaked = "因为最近加班到凌晨崩溃了，建议周六下午两点在滨江公园散步。"
    bad = audit_private_disclosure(
        leaked,
        [private_orig],
        allowed_texts=[approved],
        window_size=6,
        block_attribution=True,
    )
    assert bad.passed is False and "VERBATIM_QUOTE_LEAK" in bad.violations

    # Short (6-7 char) private clause allowed only when present in a single allowed text.
    short_ok = audit_private_disclosure(
        "周六下午两点见", ["周六下午两点"], allowed_texts=["周六下午两点见"], window_size=8
    )
    assert short_ok.passed is True
    short_split = audit_private_disclosure(
        "周六下午两点见", ["周六下午两点"], allowed_texts=["周六", "下午两点"], window_size=8
    )
    assert short_split.passed is False and "VERBATIM_QUOTE_LEAK" in short_split.violations


@pytest.mark.parametrize("rule_text", [
    "如果一方需要临时加班可顺延到次日。",
    "若有一方希望调整时间，提前两小时说明即可。",
    "当一方希望暂停沟通时，先各自安静半小时再继续。",
    "任何一方想要改期，都可以提前在群里说一声。",
    "哪一方不想出门，就改为在家里一起做饭。",
    "若一方临时需要调整安排，提前通知对方即可。",
    "如果对方提到周末有空，可以先确认集合时间。",
])
def test_block_attribution_exempts_symmetric_conditional_rules(rule_text: str) -> None:
    res = audit_private_disclosure(rule_text, [], block_attribution=True)
    assert res.passed is True, f"Unexpectedly blocked symmetric rule: {rule_text} -> {res.violations}"


@pytest.mark.parametrize("leaked_text", [
    "一方表示不想去聚会。",
    "一方认为这次预算太高。",
    "一方希望周六早点回家。",
    "一方想先冷静两天。",
    "一方坚持要在月底前搬家。",
    "一方拒绝线下见面。",
    "一方担心花销超出预期。",
    "一方不想参加聚餐。",
    "有一方表示无法接受这个安排。",
    "另一方希望周末见面。",
    "另一方坚持要外出旅行。",
    "如果另一方希望调整时间，可以延后。",
    "甲方和乙方可以先商量一下。",
    "乙方希望减少开支。",
    "视角1更看重安静休息。",
    "视角 2 倾向于周末出门。",
    "TA私下说最近工作压力很大。",
    "如果一方私下说压力大，可以延期。",
    "第1份确认稿提到了预算上限。",
    "第二份内容希望保留独处时间。",
])
def test_block_attribution_still_blocks_declarative_attribution(leaked_text: str) -> None:
    res = audit_private_disclosure(leaked_text, [], block_attribution=True)
    assert res.passed is False
    assert "PRIVATE_ATTRIBUTION_LEAK" in res.violations


# ---------------------------------------------------------------------------
# 2. negotiation_privacy.py: withheld_clauses, _PRIVATE, _local_secret, _requests
# ---------------------------------------------------------------------------


def test_withheld_clauses_splits_on_commas_and_preserves_number_commas() -> None:
    source = "我这周末不想去你爸妈家吃饭，因为我周五要去复诊，请保密。"
    allowed = "我这周末不想去你爸妈家吃饭。"
    clauses = withheld_clauses(source, allowed)
    assert clauses == ["因为我周五要去复诊", "请保密"]
    assert all("爸妈家" not in c for c in clauses)

    enum_src = "周六休息、周日见面，预算控制在 1,500 元以内，别告诉对方我降薪了。"
    enum_allowed = "周六休息、周日见面，预算控制在 1,500 元以内。"
    enum_clauses = withheld_clauses(enum_src, enum_allowed)
    assert enum_clauses == ["别告诉对方我降薪了"]


@pytest.mark.parametrize("meta_directive", [
    "别告诉对方我最近裁员了。",
    "不要写进建议里。",
    "不要把这件事写进草稿。",
    "这件事先保密。",
    "周五复诊，请保密。",
    "仅你知晓，我最近在看医生。",
    "只有你能看，我准备离职了。",
])
def test_private_detects_meta_confidentiality_directives(meta_directive: str) -> None:
    assert confidential(meta_directive) is True


@pytest.mark.parametrize("boundary_text", [
    "我不想再提起上次迟到的事。",
    "我希望你不要再跟别人说起我们吵架的事。",
    "不想让对方看到我生气。",
    "不想让他看见我难过哭的样子。",
    "我希望你不要再提以前那次争执了。",
    "我不想再跟别人说起家里这些矛盾。",
])
def test_private_allows_interpersonal_communication_boundaries(boundary_text: str) -> None:
    assert confidential(boundary_text) is False
    assert public_intent(boundary_text) == boundary_text


def test_local_secret_keeps_public_preference_with_trailing_please_keep_secret() -> None:
    text = "我这周末不想去你爸妈家吃饭，因为我周五要去复诊，请保密。"
    assert public_intent(text) == "我这周末不想去你爸妈家吃饭。"

    text2 = "我这周末不想去你爸妈家吃饭，周五要去复诊，帮我保密。"
    assert public_intent(text2) == "我这周末不想去你爸妈家吃饭。"

    # Pure secret with no public preference must still return empty.
    assert public_intent("周五我要去复诊，请保密。") == ""
    assert public_intent("我最多出两百，请保密。") == ""


def test_requests_keeps_natural_spoken_requests_and_unrelated_detail_categories() -> None:
    # Natural spoken request lacking "我想/我希望"
    assert public_intent("公司裁员的事别告诉对方。周末在家做饭吧。") == "周末在家做饭吧。"
    assert public_intent("周末在家做饭吧，因为我最近降薪了，请保密。") == "周末在家做饭吧。"
    assert public_intent("周末在家做饭吧，别告诉对方我最近降薪了。") == "周末在家做饭吧。"
    assert public_intent("公司最近在裁员别告诉对方，周末咱们就在家简单做饭吧。") == "周末咱们就在家简单做饭吧。"

    # Different _DETAILS category ("银行卡") vs confidential mental-health clause ("抑郁")
    assert (
        public_intent("我最近抑郁了别告诉对方。我希望咱们把银行卡分开管理。")
        == "我希望咱们把银行卡分开管理。"
    )
    assert (
        public_intent("我希望咱们把银行卡分开管理。我最近抑郁了别告诉对方。")
        == "我希望咱们把银行卡分开管理。"
    )

    # Same _DETAILS category ("看病" vs "住院") must still be withheld
    assert public_intent("我需要请假，因为去看病。住院的事请保密。") == ""


# ---------------------------------------------------------------------------
# 3. brief_alignment.py: allowed_texts, no false PRIVATE_ONLY_REPLY,
#    _BACKREF_WITHDRAW, split_stream_fragment
# ---------------------------------------------------------------------------


class _InvokeModel:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0

    async def invoke(self, messages, **kwargs):
        out = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return SimpleNamespace(parser_content=out)


@pytest.mark.asyncio
async def test_brief_alignment_handles_mixed_comma_trailing_secret_and_cross_category_requests() -> None:
    # 1. Comma-joined preference + trailing "请保密" does NOT short-circuit to PRIVATE_ONLY_REPLY.
    m1 = _InvokeModel({
        "reply": "放心，复诊的事不会写进草稿里，先帮你把这周末的安排说清楚。",
        "draft": "这周末我想先不去你爸妈家吃饭，改天方便时再去。",
    })
    r1 = await align_brief(
        Settings(_env_file=None),
        topic="周末安排",
        brief="我这周末不想去你爸妈家吃饭，因为我周五要去复诊，请保密。",
        llm_override=m1,
    )
    assert m1.calls == 1
    assert r1.get("needsPublicRequest") is not True
    assert "爸妈家" in r1["draft"] and "复诊" not in r1["draft"]

    # 2. Natural spoken request + confidential clause goes to LLM cleanly.
    m2 = _InvokeModel({
        "reply": "好的，保密部分已经去掉，只留了周末在家做饭的提议。",
        "draft": "这周末我们就在家一起做饭吧。",
    })
    r2 = await align_brief(
        Settings(_env_file=None),
        topic="周末吃饭",
        brief="公司最近裁员了别告诉对方。周末在家做饭吧。",
        llm_override=m2,
    )
    assert m2.calls == 1 and r2["draft"] == "这周末我们就在家一起做饭吧。"

    # 3. Cross-category public request ("银行卡") passes while mental-health leak ("心理咨询") is blocked & retried.
    m3 = _InvokeModel(
        {"reply": "先拟一版。", "draft": "我最近在看心理咨询，希望咱们把银行卡分开管理。"},
        {"reply": "已去掉隐私细节，保留分开管理银行卡的诉求。", "draft": "我希望咱们把银行卡分开管理。"},
    )
    r3 = await align_brief(
        Settings(_env_file=None),
        topic="财务分工",
        brief="我最近抑郁了别告诉对方。我希望咱们把银行卡分开管理。",
        llm_override=m3,
    )
    assert m3.calls == 2
    assert r3["draft"] == "我希望咱们把银行卡分开管理。"

    # 4. Interpersonal boundary is NOT treated as confidential and does NOT short-circuit.
    m4 = _InvokeModel({
        "reply": "帮你整理得更平和直接了。",
        "draft": "我希望我们以后沟通时，不要再反复提起上次迟到的事。",
    })
    r4 = await align_brief(
        Settings(_env_file=None),
        topic="沟通边界",
        brief="我不想再提起上次迟到的事。",
        llm_override=m4,
    )
    assert m4.calls == 1 and r4["draft"] == "我希望我们以后沟通时，不要再反复提起上次迟到的事。"


@pytest.mark.asyncio
async def test_brief_alignment_multiturn_style_tweak_does_not_wipe_public_parts() -> None:
    model = _InvokeModel({
        "reply": "好呀，去掉生硬的词，语气放柔和了一些。",
        "draft": "这次续租我希望房租能维持现在的水平，咱们一起看看怎么安排更合适。",
    })
    res = await align_brief(
        Settings(_env_file=None),
        topic="续租",
        brief="我希望房租维持现状不要涨价。",
        messages=[
            {"role": "user", "content": "我希望房租维持现状不要涨价。"},
            {"role": "assistant", "content": "帮你拟了一版：我明确要求房租维持现状。"},
            {"role": "user", "content": "前面那版太生硬了，别提那个词"},
        ],
        llm_override=model,
    )
    assert model.calls == 1
    assert res.get("needsPublicRequest") is not True
    assert res["reply"] != PRIVATE_ONLY_REPLY
    assert "房租" in res["draft"]


@pytest.mark.asyncio
async def test_stream_align_brief_streams_short_replies_immediately_and_flushes_tail_on_reply_done() -> None:
    class _ChunkedStreamModel:
        def __init__(self, chunks: list[str]) -> None:
            self._chunks = chunks

        async def stream(self, messages, **kwargs):
            for ch in self._chunks:
                yield SimpleNamespace(content=ch)

    # Short reply (< 32 chars) ending in identifier-like token 'a1' whose closing '"' arrives in the next chunk.
    model = _ChunkedStreamModel([
        '{"reply": "好呀，',
        '已按方案 a1',
        '", "draft": "周六下午两点在滨江公园散步。"}',
    ])
    events = [
        ev
        async for ev in stream_align_brief(
            Settings(_env_file=None),
            topic="散步",
            brief="周六下午两点在滨江公园散步。",
            llm_override=model,
        )
    ]
    deltas = [ev["text"] for ev in events if ev["type"] == "delta"]
    assert len(deltas) >= 2
    assert "".join(deltas) == "好呀，已按方案 a1"
    assert events[-1] == {
        "type": "done",
        "reply": "好呀，已按方案 a1",
        "draft": "周六下午两点在滨江公园散步。",
    }


@pytest.mark.asyncio
async def test_stream_align_brief_buffers_split_internal_identifier_and_retries_cleanly() -> None:
    class _SplitIdStreamModel:
        def __init__(self) -> None:
            self.calls = 0

        async def stream(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                chunks = [
                    '{"reply": "先整理一版，参考 auth',
                    'orization_snapshot 内容。", "draft": "周末在家休息。"}',
                ]
            else:
                chunks = ['{"reply": "帮你整理好了。", "draft": "周末想在家安静休息。"}']
            for ch in chunks:
                yield SimpleNamespace(content=ch)

    model = _SplitIdStreamModel()
    events = [
        ev
        async for ev in stream_align_brief(
            Settings(_env_file=None),
            topic="周末",
            brief="周末想在家安静休息。",
            llm_override=model,
        )
    ]
    all_deltas = "".join(ev["text"] for ev in events if ev["type"] == "delta")
    assert "authorization_snapshot" not in all_deltas
    assert any(ev["type"] == "reset" for ev in events)
    assert events[-1]["type"] == "done"
    assert events[-1]["draft"] == "周末想在家安静休息。"
    assert model.calls == 2


# ---------------------------------------------------------------------------
# 4. neutral_mediator.py: main-flow 422 fix, _call_mediator retries/fences/tokens,
#    _rewrite_focus for WITHHELD_DETAIL, SanitizeBriefsComponent & prompt docs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mediator_no_longer_self_blocks_422_when_polished_brief_keeps_agreed_details() -> None:
    # Default user flow: user edited/adopted Mango's polished brief; share_original is False.
    original = "这周加班到凌晨快崩溃了，希望周六下午两点在滨江公园散步，人均预算不超过 150 元。"
    approved = "希望周六下午两点在滨江公园散步，人均预算不超过 150 元。"
    proposal = {
        "title": "周六滨江公园轻松散步",
        "summary": "周六下午两点在滨江公园散步透气，人均预算不超过 150 元，节奏放慢不赶场。",
        "reason": "保留具体约定时间、地点和预算边界，同时保持轻松舒服的节奏。",
        "steps": [
            "周六下午两点在滨江公园入口碰头散步。",
            "人均预算控制在 150 元以内。",
        ],
    }

    class _Model:
        def __init__(self) -> None:
            self.calls = 0

        async def invoke(self, messages, **kwargs):
            self.calls += 1
            return SimpleNamespace(parser_content=proposal)

    llm = _Model()
    out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        topic="周末约会",
        briefs=[
            {"approved_brief": approved, "original_brief": original, "share_with_peer": True, "share_original": False},
            {"approved_brief": "同意周六下午两点在滨江公园散步，150 元内可以。"},
        ],
    )
    assert llm.calls == 1
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is False
    assert "滨江公园" in out.proposal["summary"] and "150" in out.proposal["summary"]


@pytest.mark.asyncio
async def test_mediator_strips_markdown_fences_and_retries_json_and_truncation_errors(monkeypatch) -> None:
    valid = {
        "title": "周末轻松散步安排",
        "summary": "周六下午留出两小时一起散步聊天，节奏舒缓不安排额外赶场。",
        "reason": "兼顾休息和陪伴，彼此都更轻松自在。",
        "steps": ["周六下午两点碰头散步。", "结束后自由安排各自休息时间。"],
    }

    # 1. Markdown fenced JSON in raw `content` succeeds on 1st call.
    fenced_llm = SimpleNamespace(
        invoke=AsyncMock(return_value=SimpleNamespace(
            parser_content=None,
            content=f"```json\n{json.dumps(valid, ensure_ascii=False)}\n```",
        ))
    )
    out_fenced = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=fenced_llm).generate_proposal(
        topic="周末", briefs=["周六下午散步。", "不想赶行程。"]
    )
    assert out_fenced.proposal == valid and fenced_llm.invoke.await_count == 1

    # 2. Transient malformed JSON + MODEL_OUTPUT_TRUNCATED recover cleanly inside the 3-attempt loop.
    flaky_llm = SimpleNamespace(
        invoke=AsyncMock(side_effect=[
            RuntimeError("MODEL_OUTPUT_TRUNCATED"),
            SimpleNamespace(parser_content=None, content="{not valid json"),
            SimpleNamespace(parser_content=valid, content=""),
        ])
    )
    out_flaky = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=flaky_llm).generate_proposal(
        topic="周末", briefs=["周六下午散步。", "不想赶行程。"]
    )
    assert out_flaky.proposal == valid and flaky_llm.invoke.await_count == 3
    assert out_flaky.privacy_audit["rewrote_for_privacy"] is False

    # 3. Verify default build_llm uses max_tokens=2200.
    captured_kwargs = {}

    def fake_build_llm(settings, **kwargs):
        captured_kwargs.update(kwargs)
        return SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=valid, content="")))

    monkeypatch.setattr("app.agents.neutral_mediator.build_llm", fake_build_llm)
    await NeutralMediatorEngine(Settings(_env_file=None)).generate_proposal(
        topic="周末", briefs=["周六下午散步。", "不想赶行程。"]
    )
    assert captured_kwargs["max_tokens"] == 2200


@pytest.mark.asyncio
async def test_mediator_rewrite_focus_fires_for_withheld_detail_6gram_only() -> None:
    # 6-char leak ("那只紫色风筝") triggers 6-gram WITHHELD_DETAIL but NOT 8-gram VERBATIM_QUOTE_LEAK.
    seen_systems: list[str] = []
    leaked = {
        "title": "周末见面安排",
        "summary": "先确认周六下午见面时间，节奏轻松。",
        "reason": "提前确认好时间地点，避免临时赶场。",
        "steps": ["提前带上那只紫色风筝。"],
    }
    clean = {
        "title": "周末见面安排",
        "summary": "先确认周六下午见面时间，节奏轻松。",
        "reason": "提前确认好时间地点，避免临时赶场。",
        "steps": ["周六下午轻松碰面吃顿饭。"],
    }

    class _Model:
        async def invoke(self, messages, **kwargs):
            seen_systems.append(messages[0].content)
            return SimpleNamespace(parser_content=leaked if len(seen_systems) == 1 else clean)

    out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=_Model()).generate_proposal(
        topic="见面",
        briefs=[
            {"approved_brief": "我希望周六见面。"},
            {"approved_brief": "我也想见面。", "original_brief": "另外准备了那只紫色风筝。"},
        ],
    )
    assert len(seen_systems) == 2 and out.privacy_audit["rewrote_for_privacy"] is True
    assert "第2份原稿" in seen_systems[1]
    assert "紫色风筝" not in seen_systems[1]


@pytest.mark.asyncio
async def test_sanitize_briefs_omits_duplicate_needs_summary_and_supports_previous_tasks_or_steps() -> None:
    assert "communication_signals" in _MEDIATOR_SYSTEM_PROMPT
    assert "needs_summary" in _MEDIATOR_SYSTEM_PROMPT

    res = await SanitizeBriefsComponent().invoke(
        {
            "topic": "周末安排",
            "briefs": [
                {"approved_brief": "周六下午散步。", "communication_signals": ["gentle"]},
                {"approved_brief": "周五要复诊，请保密。希望周日见面。"},
            ],
            "previous_proposal": {
                "title": "上一版方案",
                "description": "周六上午集合",
                "tasks": [
                    {"title": "周六上午九点出发", "id": "secret-task-id"},
                    {"title": "自带水杯"},
                ],
                "owner_id": "secret-owner",
            },
        },
        None,
        None,
    )
    payload = json.loads(res["mediator_prompt_json"])
    side1, side2 = payload["perspectives"]
    assert "needs_summary" not in side1
    assert side2["needs_summary"] == "希望周日见面。"
    assert payload["previous_proposal"] == {
        "title": "上一版方案",
        "description": "周六上午集合",
        "steps": ["周六上午九点出发", "自带水杯"],
    }
    assert "secret-task-id" not in res["mediator_prompt_json"]
    assert "secret-owner" not in res["mediator_prompt_json"]

    # Also supports `steps` directly in `previous_proposal`.
    res_steps = await SanitizeBriefsComponent().invoke(
        {
            "topic": "周末安排",
            "briefs": ["周六下午散步。"],
            "previous_proposal": {
                "title": "旧方案",
                "description": "说明",
                "steps": ["步骤一", "步骤二"],
            },
        },
        None,
        None,
    )
    payload_steps = json.loads(res_steps["mediator_prompt_json"])
    assert payload_steps["previous_proposal"]["steps"] == ["步骤一", "步骤二"]


# ---------------------------------------------------------------------------
# 5. memory/negotiation.py: 2-3 char Chinese topics work via semantic_query
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("short_topic", ["租房", "养猫", "过年", "家务", "晚饭", "见家长"])
async def test_negotiation_facts_recalls_older_facts_for_2_to_3_char_chinese_topics(short_topic: str) -> None:
    db = AsyncMock()
    settings = Settings(_env_file=None, embedding_api_key="test", embedding_model="text-embedding-v3")
    memory = DualDomainMemoryService(settings, supabase=db)
    memory._vector_backend = "pgvector"
    memory._vector_store = Mock(spec=PGVectorBaseVectorStore)
    memory._embedder = AsyncMock()
    memory._embedder.embed_query.return_value = [1.0, 0.0]

    scope = {"relationship_id": "space", "exclude": ["ledger:1", "ledger:2", "ledger:3"]}
    lease = {"actor": "me", "nid": "negotiation", "version": 1, "request_id": "req"}
    recent = [{"content": f"近期事实-{i}"} for i in range(1, 4)]
    hit = {"id": "old-fact", "version": 1, "content_sha256": "b" * 64}
    memory.vector_store.rank_scope_hints.return_value = [
        {**hit, "scope_id": "shared:space", "score": 0.88}
    ]
    db.rpc_as_admin.side_effect = [scope, [{"content": f"关于{short_topic}的历史约定"}]]

    result = await negotiation_facts(memory, db, settings, lease, topic=short_topic, recent=recent)
    assert result[0] == {"content": f"关于{short_topic}的历史约定", "older": True}
    assert result[1:] == recent
    memory._embedder.embed_query.assert_awaited_once_with(short_topic)
