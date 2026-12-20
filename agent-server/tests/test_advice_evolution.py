import json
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
@pytest.mark.parametrize("allowed", [False, None, "yes"])
async def test_advice_checks_dispatch_immediately_before_the_only_call(tmp_path: Path, allowed) -> None:
    llm = FakeAdviceLLM([])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    check = AsyncMock(return_value=allowed)
    with pytest.raises(PermissionError, match="STALE_CONTEXT"):
        await engine.generate_advice(
            relationship_id="r", recipient_id="b", sender_private_signals=["疲倦: 周五去复诊"],
            private_note_texts=["周五去复诊"], before_dispatch=check,
        )
    check.assert_awaited_once()
    assert llm.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["give_space", "offer_company", "light_activity", "gentle_check_in"])
async def test_advice_only_transmits_closed_signals_and_renders_local_copy(tmp_path: Path, action) -> None:
    # This paraphrase mentions the same person and meeting, without an 8-character overlap.
    llm = FakeAdviceLLM([{
        "should_suggest": True, "category": action, "tone": "gentle",
        "title": "和小林见面", "suggestion": "问问今晚和小林见面的事情办得顺不顺。",
        "why_now": "周五去复诊", "applied_rule_ids": ["foreign", "seed_2"],
    }])
    check = AsyncMock(return_value=True)
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    result = await engine.generate_advice(
        relationship_id="secret-rel", recipient_id="secret-target",
        sender_private_signals=["担心: 周五去复诊", "自定义心情: 今晚九点要跟小林碰面，我有点焦虑"],
        private_note_texts=["周五去复诊", "今晚九点要跟小林碰面，我有点焦虑"],
        before_dispatch=check, shared_memories=["周六下午约在体育馆"], allowed_actions=[action],
    )
    check.assert_awaited_once()
    assert llm.calls == 1
    assert json.loads(llm.prompts[0]) == {
        "need": "support", "repeated": True, "allowed_actions": [action], "brief": False,
    }
    assert result.privacy_audit["passed"] and result.advice["should_suggest"]
    assert result.advice["category"] == action
    assert result.advice["title"] and result.advice["suggestion"]
    assert len(result.advice["applied_rule_ids"]) == len(set(result.advice["applied_rule_ids"]))
    assert set(result.advice["applied_rule_ids"]) == {"seed_1", "seed_3"}
    for text in ("小林", "复诊", "体育馆", "foreign", "secret-", "why_now"):
        assert text not in str(result.advice)


@pytest.mark.asyncio
@pytest.mark.parametrize("latest", [
    "平静: 朋友来玩了", "开心: 今天很高兴", "疲倦: 现在已经恢复了",
    "疲倦: 现在不累了", "生气: 好多了", "疲倦: " + "记录"*150 + "不要再打扰我",
    "疲倦: 我想一个人静静", "纠结: 不想被打扰",
    "疲倦：我不希望你再打扰我", "疲倦：不想让对方知道", "疲倦：别告诉对方",
    "焦虑：别 打 扰 我", "疲倦：我想安静一下", "疲倦：不用给我发关怀卡",
    "焦虑：请不要把这些事透露给别人", "疲倦：先暂停给对方发建议",
    "疲倦：不希望这件事情被对方知晓", "疲倦：请勿打\u200b扰",
])
async def test_quiet_recovered_and_no_current_signal_require_no_model(tmp_path: Path, latest: str) -> None:
    llm = FakeAdviceLLM([])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    result = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=["疲倦: 很累", latest],
    )
    assert not result.advice["should_suggest"] and llm.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("intermediate", [
    "今天很平静", "我想有人陪我", "可以恢复给对方发建议吗？", "恢复给对方发建议？",
    "我没有说过恢复给对方发建议", "解除免打扰", "重新给我发关怀卡",
])
async def test_refusal_stands_across_the_batch_until_explicit_consent(tmp_path: Path, intermediate: str) -> None:
    llm = FakeAdviceLLM([])
    check = AsyncMock(return_value=True)
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    notes = ["不 想 让 对 方 知 道", intermediate, "有点焦虑"]
    result = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=[f"疲倦: {n}" for n in notes],
        private_note_texts=notes, before_dispatch=check,
    )
    assert not result.advice["should_suggest"] and llm.calls == 0
    check.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("signals", "notes"), [
    (["别 打 扰 我", "焦虑: 有点累"], None),
    (["疲倦", "焦虑"], ["不想让对方知道", "有点累"]),
    (["疲倦", "焦虑"], ["别告诉对方"]),
    (["疲倦: 别打扰我", "恢复给对方发建议: ", "焦虑"], ["别打扰我", "", ""]),
])
async def test_no_mood_can_override_a_refusal(tmp_path: Path, signals, notes) -> None:
    llm = FakeAdviceLLM([])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    result = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=signals, private_note_texts=notes,
    )
    assert not result.advice["should_suggest"] and llm.calls == 0


@pytest.mark.asyncio
async def test_restoring_advice_does_not_resume_old_signals(tmp_path: Path) -> None:
    llm = FakeAdviceLLM([{"should_suggest": True, "category": "offer_company"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    notes = ["焦虑", "别打扰我", "恢复给对方发建议。", "今天很累"]
    result = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=[f"疲倦: {n}" for n in notes],
        private_note_texts=notes,
    )
    assert result.advice["should_suggest"] and llm.calls == 1
    assert json.loads(llm.prompts[0])["repeated"] is False


@pytest.mark.asyncio
async def test_advice_feedback_updates_only_the_recipient_without_forwarding_suggestion(tmp_path: Path) -> None:
    llm = FakeAdviceLLM([{"should_suggest": True, "category": "offer_company"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    args = dict(relationship_id="r", recipient_id="b", vote="not_helpful", suggestion_text="李某与小林的往事")
    assert (await engine.record_feedback(**args, applied_rule_ids=["seed_3"]))["distilled_rule"] is None
    assert (await engine.record_feedback(**args, reason="小林复诊"))["distilled_rule"] is None
    fb = await engine.record_feedback(**args, reason="not_relevant")
    assert fb["distilled_rule"]["section"] == "timing"
    assert "小林" not in str(fb)
    assert (await engine.record_feedback(**args, reason="not_relevant"))["distilled_rule"] is None
    assert llm.calls == 0
    playbook = engine.get_playbook("r", recipient_id="b")
    assert next(r for r in playbook if r["id"] == "seed_3")["harmful"] == 1
    gen = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=["想有人陪我"],
    )
    assert fb["distilled_rule"]["id"] in gen.advice["applied_rule_ids"]
    assert "方便" in gen.advice["suggestion"]
    for other in [
        engine.get_playbook("r", recipient_id="a"),
        engine.get_playbook("other", recipient_id="b"),
    ]:
        assert fb["distilled_rule"]["id"] not in {r["id"] for r in other}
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
    llm = FakeAdviceLLM([{"should_suggest": True, "category": "gentle_check_in"}])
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

    assert llm.calls == 0
    rules[0]["content"] = "简短些，别再提小林"
    rules[0]["section"] = "tone"
    rules[0]["id"] = "internal_rule"
    with pytest.raises(PermissionError, match="MISSING_ADVICE_LEASE"):
        await engine.generate_advice(
            relationship_id=rel_id, recipient_id="b", ace_playbook=rules, sender_private_signals=["我很累"],
        )
    for recipient, snapshot in [("b", rules), ("a", [])]:
        gen = await engine.generate_advice(
            relationship_id=rel_id, recipient_id=recipient, ace_playbook=snapshot,
            sender_private_signals=["我很累"], before_dispatch=AsyncMock(return_value=True),
        )
        assert ("internal_rule" in gen.advice["applied_rule_ids"]) is (recipient == "b")
    assert [json.loads(p)["brief"] for p in llm.prompts] == [True, False]
    for text in ("unowned text", "小林", "internal_rule"):
        assert text not in "".join(llm.prompts)
    assert list(tmp_path.iterdir()) == [legacy]


@pytest.mark.asyncio
async def test_no_cooled_action_or_unrequested_local_substitution(tmp_path: Path) -> None:
    llm = FakeAdviceLLM([
        {"should_suggest": True, "category": "give_space"},
        {"should_suggest": False, "category": "none", "suggestion": "泄露", "applied_rule_ids": ["seed_1"]},
    ])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    args = dict(relationship_id="r", recipient_id="b", sender_private_signals=["很累"])
    for allowed in ([], ["light_activity"], ["gentle_check_in"], ["offer_company"]):
        result = await engine.generate_advice(**args, allowed_actions=allowed, shared_memories=["不要安排活动"])
        assert result.advice == {"should_suggest": False, "category": "none", "applied_rule_ids": []}
    assert llm.calls == 2
    assert [json.loads(p)["allowed_actions"] for p in llm.prompts] == [["gentle_check_in"], ["offer_company"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("private", ["轻轻的问候", "不用问原因，也不用催着回复"])
async def test_suppresses_even_accidental_overlap_with_local_copy(tmp_path: Path, private: str) -> None:
    llm = FakeAdviceLLM([{"should_suggest": True, "category": "gentle_check_in"}])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    result = await engine.generate_advice(
        relationship_id="r", recipient_id="b", sender_private_signals=[f"疲倦: {private}"],
        private_note_texts=[private],
    )
    assert not result.advice["should_suggest"]
    assert llm.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", [
    {"should_suggest": "yes", "category": "offer_company"},
    {"should_suggest": True, "category": "小林"},
    {"should_suggest": True, "category": "give_space", "tone": "小林"},
])
async def test_unrecognized_decisions_never_become_copy_or_exception_details(tmp_path: Path, choice) -> None:
    llm = FakeAdviceLLM([choice])
    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=llm)
    with pytest.raises(ValueError, match="^INVALID_ADVICE$"):
        await engine.generate_advice(
            relationship_id="r", recipient_id="b", sender_private_signals=["疲倦: 今天很累"],
        )
