import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from openjiuwen.core.context_engine import TiktokenCounter

from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.recap_engine import AssembleLongitudinalContextComponent, CrossDomainRecapEngine
from app.config import Settings


class Responses:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.inputs = []
        self.systems = []

    async def invoke(self, messages, **kwargs):
        self.inputs.append(json.loads(messages[-1].content.split("\n", 1)[1]))
        self.systems.append(messages[0].content)
        return SimpleNamespace(parser_content=next(self.answers))


@pytest.mark.asyncio
async def test_mediator_only_passes_public_revision_and_rewrites_without_promoting_raw_feedback():
    feedback = "先去小河边的便利店买好蓝色雨衣"
    ok = dict(title="周末安排", summary="周末先确认天气，再商量出发时间。",
              reason="给计划留出缓冲，天气变化也能灵活调整。", steps=["下午确认。"])
    llm = Responses({**ok, "summary": feedback}, {**ok, "summary": "一方需要有人陪伴，另一方期待自由。"}, ok)
    result = await NeutralMediatorEngine(Settings(), llm_override=llm).generate_proposal(
        topic="雨天出行", previous_proposal={"title": "周日", "description": "上午集合", "owner_id": "hidden"},
        briefs=[{"approved_brief": "先确认", "communication_signals": ["write_first", "write_first", "unknown"]},
                {"approved_brief": "晚些再说"}],
        shared_facts=[{"content": " 上午有雨 "}, {"content": "上午有雨"}, {}],
        revision_feedback=feedback,
    )
    assert result.proposal == ok and result.privacy_audit["rewrote_for_privacy"]
    assert len(llm.inputs) == 3 and all(feedback not in s for s in llm.systems)
    data = llm.inputs[0]
    assert data["topic"] == "雨天出行"
    assert data["previous_proposal"] == {"title": "周日", "description": "上午集合"}
    assert data["shared_facts"] == ["上午有雨"]
    assert data["perspectives"][0]["communication_signals"] == ["先用文字沟通"]


@pytest.mark.asyncio
async def test_mediator_keeps_recent_copy_and_never_promotes_rank_to_recency():
    recent = ["共同约定（双方已完成）：查路线。", "心里话：上午有雨", "小邀请（待回应）：搭车"]
    older = ["小邀请（待回应）：搭车。", "共同约定（待完成）：查路线", "心里话：上午无雨"]
    facts = [{"content": text, "older": True, "id": "hidden", "score": .99} for text in older]
    facts += [{"content": text} for text in recent]
    ok = dict(title="周末出行", summary="出门前先看看天气，再决定交通方式。",
              reason="天气有变化，留出商量的余地。", steps=["查看当天预报"])
    llm = Responses(ok)
    out = await NeutralMediatorEngine(Settings(), llm_override=llm).generate_proposal(
        topic="周末出行", briefs=["当天再定"], shared_facts=facts)
    assert out.proposal == ok
    assert len(llm.inputs) == 1
    assert llm.inputs[0]["shared_facts"] == recent
    assert llm.inputs[0]["older_shared_facts"] == older[1:]
    assert "hidden" not in str(llm.inputs) and "score" not in str(llm.inputs)


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["memo", "emotion", "combined"])
async def test_recap_budget_is_serialized_size_with_temporal_coverage(scope):
    rows = [{"created_at": f"2026-12-{i:02d}T17:00:00Z", "content": f"第{i}天" + "天气" * 600 + "改到室内",
             "space": "internal-space", "id": "internal-id", "version": 85} for i in range(1, 21)]
    ctx = await AssembleLongitudinalContextComponent(max_input_tokens=3600).invoke(
        dict(scope=scope, memos=rows, emotions=[dict(r, mood="平静") for r in reversed(rows)],
             confirmed_memories=[dict(content="喜欢散步", id="internal-id")],
             previous_reviews=[dict(title="小事", summary="一起散步") for _ in range(4)]), None, None)
    raw = ctx["recap_prompt_json"]
    payload = json.loads(raw)
    assert "internal" not in raw and "version" not in raw
    assert ctx["token_budget"]["used_tokens"] == TiktokenCounter("gpt-4").count(raw) <= 3600
    assert len(payload["previous_reviews"]) == 4 and payload["personal_memories"]
    assert payload["emotions"][0]["space_group"] == 1
    for key in ("emotions", "memos"):
        assert payload[key][0]["created_at"] == "2026-12-02 01:00"
        assert payload[key][-1]["created_at"] == "2026-12-21 01:00"
        assert payload[key][-1]["content"].endswith("改到室内")


@pytest.mark.asyncio
async def test_recap_discards_unsupported_trends_and_cross_domain_claims():
    llm = Responses(dict(title="周末", summary="你周末去了书店，在书架之间慢慢找到了喜欢的书。",
                         advice="下次也可以试着预留一点阅读的时间。",
                         longitudinal_trend="比上个月更多了", cross_domain_connections=["阅读改善心情"]))
    result = await CrossDomainRecapEngine(Settings(), llm_override=llm).generate_recap(
        scope="memo", memos=[{"content": "书店"}])
    assert result.letter["cross_domain_connections"] == [] and not result.letter["longitudinal_trend"]
    assert "周末" not in result.letter["title"] + result.letter["summary"]


@pytest.mark.asyncio
async def test_care_drops_chat_metadata_and_old_card_text_and_blocks_repetition():
    old = "可以放下屏幕去花园里走走，给眼睛放个短假。"
    todo = "为周三下午三点的河岸音乐节准备说明书"
    llm = Responses(dict(should_send=True, content=old.replace("，", "！")),
                    dict(should_send=True, content=todo))
    engine = MangoCareEngine(Settings(), llm_override=llm)
    inputs = dict(recent_chat=[{"content": "hidden-chat"}], recent_emotions=[{"content": " "}],
                  recent_cards=[dict(kind="invitation", status="declined", content=old)],
                  now=datetime(2026, 12, 19, 12, tzinfo=timezone.utc))
    assert not (await engine.evaluate(**inputs)).should_send and not llm.inputs
    inputs["open_todos"] = [dict(content=todo, id="hidden-id", revision=2)]
    assert (await engine.evaluate(**inputs)).reason == "duplicate_card"
    assert not (await engine.evaluate(**inputs)).privacy_audit["passed"]
    data = llm.inputs[0]
    assert "hidden" not in str(data) and old not in str(data) and "revision" not in str(data)
    assert data["open_todo_count"] == 1 and todo not in str(data)
    assert data["beijing_time"] == "2026-12-19 20:00"
    assert data["recent_cards"] == [dict(kind="invitation", status="declined", themes=["散步", "放下屏幕"])]


@pytest.mark.asyncio
@pytest.mark.parametrize("card", [
    "熬到深夜赶完的事，现在终于可以放一放了。",
    "熬夜赶完事的那种累，是身体和脑子一起在喊停。",
    "报告交上去了吧？今天也该休息一会儿了。",
])
async def test_care_respects_latest_quiet_request_and_does_not_claim_an_outcome(card):
    llm = Responses(dict(should_send=True, content=card))
    engine = MangoCareEngine(Settings(), llm_override=llm)
    tired = {"content": "赶报告很累。"}
    quiet = {"content": "已经休息好了，不用再来关心我。"}
    skipped = await engine.evaluate(recent_emotions=[quiet, tired])
    assert not skipped.should_send and skipped.reason == "quiet_requested" and not llm.inputs
    blocked = await engine.evaluate(recent_emotions=[tired])
    assert not blocked.should_send and blocked.reason == "task_outcome" and not blocked.content
