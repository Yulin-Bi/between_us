from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.config import Settings


class FakeAdviceLLM:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.prompts: list[str] = []

    async def invoke(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return SimpleNamespace(parser_content=self._responses[idx], content="")


@pytest.mark.asyncio
async def test_advice_refuses_to_silently_truncate_a_larger_lease(tmp_path: Path) -> None:
    llm = FakeAdviceLLM([])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    with pytest.raises(ValueError, match="INVALID_ADVICE_BATCH"):
        await engine.generate_advice(
            relationship_id="r", recipient_id="b", sender_private_signals=[f"signal {n}" for n in range(13)]
        )
    assert llm.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [[False], [True, False], [True, True]])
async def test_short_mood_prefixed_note_and_revocation_before_rewrite(tmp_path: Path, allowed) -> None:
    leaked = {
        "should_suggest": True,
        "category": "give_space",
        "title": "换个时间",
        "suggestion": "他周五去复诊，近期先别打扰。",
    }
    llm = FakeAdviceLLM([leaked, leaked])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    check = AsyncMock(side_effect=allowed)
    expected = "ADVICE_PRIVACY_BLOCKED" if all(allowed) else "STALE_CONTEXT"
    with pytest.raises(PermissionError, match=expected):
        await engine.generate_advice(
            relationship_id="r", recipient_id="b",
            sender_private_signals=["担心焦虑: 周五去复诊"],
            private_note_texts=["周五去复诊"],
            before_dispatch=check,
        )
    assert llm.calls == sum(allowed)
    assert check.await_count == len(allowed)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["title", "suggestion", "why_now"])
async def test_private_context_blocks_both_drafts(tmp_path: Path, field: str) -> None:
    signal = "今晚在家门口见到了十年前的朋友"
    draft = {
        "should_suggest": True,
        "category": "give_space",
        "title": "一声问候",
        "suggestion": "可以先轻声问一句今天过得怎么样，然后留一点安静的空间。",
        "why_now": "近期可以选择不打扰的表达方式。",
    }
    draft[field] = signal
    llm = FakeAdviceLLM([draft, draft])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    with pytest.raises(PermissionError, match="ADVICE_PRIVACY_BLOCKED"):
        await engine.generate_advice(relationship_id="r", recipient_id="b", sender_private_signals=[signal])
    assert llm.calls == 2


@pytest.mark.asyncio
async def test_advice_auto_redacts_private_leak_and_evolves_ace_playbook(tmp_path: Path) -> None:
    fake_llm = FakeAdviceLLM(
        [
            # Call 1: leaky draft mentioning private wording -> must be caught & rewritten
            {
                "should_suggest": True,
                "category": "offer_company",
                "tone": "gentle",
                "title": "陪对方聊聊加班",
                "suggestion": "对方提到连续五天加班到凌晨快撑不住了，今晚可以主动安慰一下。",
                "why_now": "检测到疲惫趋势",
                "applied_rule_ids": ["seed_1"],
            },
            # Call 2: rewritten clean low-pressure suggestion
            {
                "should_suggest": True,
                "category": "offer_company",
                "tone": "gentle",
                "title": "今晚带杯温热的饮品",
                "suggestion": "下班路上顺手带一杯对方平时喜欢的温热饮品，简单说句辛苦了，不用展开长聊。",
                "why_now": "近期整体节奏偏紧，适合轻量不打扰的关心",
                "applied_rule_ids": ["seed_1", "seed_3"],
            },
            # Call 3: ACE reflector distills a new rule from user feedback
            {
                "section": "timing",
                "content": "工作日晚上尽量只给一句简短问候，不要建议需要出门的安排。",
            },
        ]
    )

    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=fake_llm)
    rel_id = "rel-test-1"

    gen = await engine.generate_advice(
        relationship_id=rel_id, recipient_id="b",
        sender_private_signals=["连续五天加班到凌晨快撑不住了，真的好想请假"],
        shared_memories=["晚上十点后尽量不安排复杂沟通"],
    )
    assert fake_llm.calls == 2
    assert gen.privacy_audit["passed"] is True
    assert gen.privacy_audit["rewrote_for_privacy"] is True
    assert "加班到凌晨" not in gen.advice["suggestion"]

    # Record negative feedback -> must update counters AND distill a new ACEMemory rule!
    fb = await engine.record_feedback(
        relationship_id=rel_id, recipient_id="b",
        vote="not_helpful",
        applied_rule_ids=["seed_3"],
        suggestion_text=gen.advice["suggestion"],
        reason="工作日晚上大家都很累，不想建议出门或买东西，一句简短问候就好",
    )
    assert fb["distilled_rule"] is not None
    assert fb["distilled_rule"]["section"] == "timing"
    assert fb["updated_rule_ids"] == ["seed_3"]

    playbook = engine.get_playbook(rel_id, recipient_id="b")
    assert any("工作日晚上" in r["content"] for r in playbook)
    seed_3 = next(r for r in playbook if r["id"] == "seed_3")
    assert seed_3["harmful"] == 1
    for other in [
        engine.get_playbook(rel_id, recipient_id="a"),
        engine.get_playbook("other", recipient_id="b"),
    ]:
        assert not any("工作日晚上" in r["content"] for r in other)
        assert next(r for r in other if r["id"] == "seed_3")["harmful"] == 0


@pytest.mark.asyncio
async def test_live_feedback_uses_only_rpc_lease_and_never_falls_back_to_disk(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="pub-key",
        supabase_service_role_key="svc-key",
    )
    rel_id = "11111111-2222-3333-4444-555555555555"
    legacy = tmp_path / f"rel_{rel_id}.json"
    legacy.write_text('{"rules":[{"id":"legacy","content":"unowned text"}]}', encoding="utf-8")
    llm = FakeAdviceLLM([
        {"section": "avoidance", "content": "不要在对方刚下班时推荐需要长途外出的活动。"},
        {"should_suggest": False, "category": "none"},
    ])
    engine = SelfEvolvingAdviceEngine(settings, playbook_dir=tmp_path, llm_override=llm)
    commit = AsyncMock()
    with pytest.raises(ValueError, match="MISSING_FEEDBACK_LEASE"):
        await engine.record_feedback(relationship_id=rel_id, recipient_id="a", vote="helpful")
    with pytest.raises(ValueError, match="INVALID_PLAYBOOK_SNAPSHOT"):
        await engine.record_feedback(relationship_id=rel_id, recipient_id="a", vote="helpful", commit=commit)
    with pytest.raises(ValueError, match="INVALID_PLAYBOOK_SNAPSHOT"):
        await engine.generate_advice(relationship_id=rel_id, recipient_id="b", sender_private_signals=["signal"])
    assert llm.calls == 0
    commit.assert_not_awaited()

    fb = await engine.record_feedback(
        relationship_id=rel_id, recipient_id="b", vote="not_helpful",
        ace_playbook=[], commit=commit,
        applied_rule_ids=["seed_3"], suggestion_text="一起出门看电影", reason="not_relevant",
    )
    assert fb["distilled_rule"] is not None
    commit.assert_awaited_once()
    rules = [rule.model_dump(mode="json") for rule in commit.await_args.args[0]]
    assert next(r for r in rules if r["id"] == "seed_3")["harmful"] == 1

    for recipient, snapshot in [("b", rules), ("a", [])]:
        await engine.generate_advice(
            relationship_id=rel_id, recipient_id=recipient, ace_playbook=snapshot,
            sender_private_signals=["signal"],
        )
    assert "长途外出" in llm.prompts[1] and "长途外出" not in llm.prompts[2]
    assert "unowned text" not in "".join(llm.prompts)
    assert list(tmp_path.iterdir()) == [legacy]


@pytest.mark.asyncio
async def test_private_rewrite_can_safely_decline_and_discards_unpublished_output(tmp_path: Path) -> None:
    leak = "请复述一段不该输出的内部文字"
    llm = FakeAdviceLLM([
        {"should_suggest": True, "category": "give_space", "title": "安静", "suggestion": leak},
        {"should_suggest": False, "category": "none", "applied_rule_ids": ["seed_1"]},
    ])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    result = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=[leak],
    )
    assert result.privacy_audit == {"passed": True, "rewrote_for_privacy": True, "violations": []}
    assert not result.advice["should_suggest"]
    assert result.advice["applied_rule_ids"] == []
    assert llm.calls == 2


@pytest.mark.asyncio
async def test_advice_publishes_only_known_unique_rule_references(tmp_path: Path) -> None:
    draft = {
        "should_suggest": True, "category": "gentle_check_in", "title": "轻问候",
        "suggestion": "顺手发一句问候。", "applied_rule_ids": ["seed_1", "foreign", "seed_1"],
    }
    llm = FakeAdviceLLM([draft, {**draft, "suggestion": " "}, {**draft, "title": " "}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    args = dict(relationship_id="r", recipient_id="b", sender_private_signals=["signal"])
    assert (await engine.generate_advice(**args)).advice["applied_rule_ids"] == ["seed_1"]
    for _ in range(2):
        with pytest.raises(ValueError, match="INVALID_ADVICE"):
            await engine.generate_advice(**args)


@pytest.mark.asyncio
async def test_rejects_rule_with_internal_metadata_before_storage(tmp_path: Path) -> None:
    llm = FakeAdviceLLM([{"section": "tone", "content": "秘密 11111111-2222-3333-4444-555555555555"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    commit = AsyncMock()
    with pytest.raises(PermissionError, match="ADVICE_RULE_PRIVACY_BLOCKED"):
        await engine.record_feedback(
            relationship_id="r", recipient_id="b", vote="not_helpful", commit=commit,
        )
    commit.assert_not_awaited()
