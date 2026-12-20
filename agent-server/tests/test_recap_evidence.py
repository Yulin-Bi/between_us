"""Check what the recap model actually sees and what reaches the saved letter."""

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agents.recap_engine import (
    AssembleLongitudinalContextComponent, RecapLetter, SynthesizeRecapComponent, audit_recap_output,
)
from app.config import Settings


LETTER = dict(
    title="周末的片刻",
    summary="你在周末写下了整理桌面的计划，也记下了为自己留出时间的愿望。",
    advice="如果有空，可以先把手边的几本书放回书架。",
)


@pytest.mark.parametrize(("key", "bad"), [
    ("title", "  "), ("summary", "\n " * 16), ("advice", " " * 40),
    ("title", "很" * 41), ("advice", "很" * 181),
    ("cross_domain_connections", ["很" * 61]),
    ("longitudinal_trend", "很" * 81),
])
def test_malformed_letter_cannot_reach_worker_or_be_silently_truncated(key, bad):
    with pytest.raises(ValidationError) as error:
        RecapLetter.model_validate({**LETTER, key: bad})
    assert "input_value=" not in str(error.value)


@pytest.mark.parametrize("key", ["space_group", "updated_at", "completed_at", "due_at", "created_at"])
def test_internal_labels_in_a_letter_are_not_user_facing(key):
    audit = audit_recap_output({**LETTER, "cross_domain_connections": [f"请看{key}的记录"]})
    assert not audit.passed and "INTERNAL_METADATA_LEAK" in audit.violations


@pytest.mark.asyncio
async def test_late_task_completion_and_note_edit_keep_their_own_dates_when_sampling():
    old = dict(created_at="2026-11-06T12:01:00Z", updated_at="2026-12-12T16:00:50Z",
               content="稍后再确认" + "长记录" * 200 + "最新更正", id="internal-id")
    others = [dict(content=f"记录{i}", created_at="2026-12-12T16:00:01Z") for i in range(95)]
    result = await AssembleLongitudinalContextComponent(max_input_tokens=3600).invoke(
        dict(scope="memo",
             memos=[dict(old, kind="todo", completed=True, completed_at="2026-12-12T15:59:59Z",
                         due_at="2026-11-07"), *others],
             emotions=[dict(old, mood="平静", space="internal-a"),
                       dict(others[0], mood="疲倦", space="internal-b"),
                       dict(others[1], mood="疲倦", space="internal-a")]), None, None)
    raw = result["recap_prompt_json"]
    assert "internal-" not in raw and result["token_budget"]["used_tokens"] <= 3600
    data = json.loads(raw)
    task = data["memos"][-1]
    assert task["created_at"] == "2026-11-06 20:01" and task["due_at"] == "2026-11-07"
    assert task["completed"] and task["completed_at"] == "2026-12-12 23:59"
    assert task["updated_at"] == data["emotions"][-1]["updated_at"] == "2026-12-13 00:00"
    assert [e["space_group"] for e in data["emotions"]] == [2, 1, 1]
    assert task["content"].endswith("最新更正") and len(task["content"]) <= 240
    assert len(data["memos"]) < len(others)


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["memo", "emotion"])
async def test_another_domain_history_cannot_establish_a_trend(scope):
    other = "emotion" if scope == "memo" else "memo"
    baseline = dict(scope=scope, memos=[dict(content="整理桌面")], emotions=[dict(content="觉得平静")])
    trend = "和前一期相比，你在桌前留给自己的时间变多了。"
    link = "整理桌面的记录旁，也有一笔平静的心情。"

    class Model:
        async def invoke(self, messages, **kwargs):
            assert "updated_at" in messages[0].content and "completed_at" in messages[0].content
            assert "创建得早不代表拖延" in messages[0].content
            return SimpleNamespace(parser_content={
                **LETTER, "longitudinal_trend": trend, "cross_domain_connections": [link, " " + link],
            })

    assemble = AssembleLongitudinalContextComponent()
    synth = SynthesizeRecapComponent(Settings(_env_file=None), llm_override=Model())
    for history in ([other], [other, scope]):
        request = await assemble.invoke({
            **baseline, "previous_reviews": [dict(scope=s, summary=s+"旧信") for s in history],
        }, None, None)
        assert other+"旧信" not in request["recap_prompt_json"]
        output = await synth.invoke(request, None, None)
        assert output["letter"]["longitudinal_trend"] == (trend if scope in history else "")
        assert output["letter"]["cross_domain_connections"] == [link]


def test_recap_expands_only_dense_periods_and_retains_explicit_cap():
    def context(n):
        return dict(
            scope="memo",
            memos=[dict(kind="memo", content=f"第{i}笔 " + ("整理了资料，留待下一次再讨论。" * 20)[:150],
                        created_at=f"2026-12-{i:02d}T03:00:00Z") for i in range(1, n + 1)],
            emotions=[dict(mood="平静", content=f"第{i}笔 " + ("希望接下来继续加油，给自己一点空间。" * 20)[:150],
                           created_at=f"2026-12-{i:02d}T03:00:00Z") for i in range(1, n + 1, 2)],
        )

    usual = AssembleLongitudinalContextComponent()
    limited = AssembleLongitudinalContextComponent(max_input_tokens=3600)
    assert usual._assemble(context(4))["recap_prompt_json"] == limited._assemble(context(4))["recap_prompt_json"]
    dense = context(28)
    large = usual._assemble(dense)["token_budget"]
    small = limited._assemble(dense)["token_budget"]
    assert small["used_tokens"] <= 3600 < large["used_tokens"] <= 9600
    assert small["memo_count"] < large["memo_count"] == 28
    assert small["emotion_count"] < large["emotion_count"] == 14


def test_material_correction_in_middle_keeps_both_ends_and_per_record_cap():
    text = "安排爬山。" + "计划很久了。" * 40 + "更正：改成在家画画。" + "心情很平静。" * 40 + "等下次再说。"
    ctx = AssembleLongitudinalContextComponent()._assemble(dict(scope="memo", memos=[dict(content=text)]))
    visible = json.loads(ctx["recap_prompt_json"])["memos"][0]["content"]
    assert visible.startswith("安排爬山。") and visible.endswith("等下次再说。")
    assert "更正：改成在家画画。" in visible and len(visible) <= 240


@pytest.mark.asyncio
@pytest.mark.parametrize("present", [False, True])
async def test_recap_checks_title_and_body_against_current_written_evidence(present):
    detail = "周末和朋友在公园见面。"
    real = "你在家画了画，觉得安静下来，原先的紧张也缓和了。"
    title = "把周末还给自己"
    out = dict(title=title, summary=detail + "周末" + real,
               advice="下个周末如果愿意，也可以再留一点时间画画。",
               cross_domain_connections=[detail], longitudinal_trend="连续七天出差。")

    class Model:
        async def invoke(self, messages, **kwargs):
            assert "标题也要有依据" in messages[0].content
            return SimpleNamespace(parser_content=out)

    ctx = AssembleLongitudinalContextComponent()._assemble(dict(
        scope="memo", memos=[dict(content=(detail if present else "") + "在家画画。")],
        emotions=[dict(content="画画后安静下来，不再紧张。")],
        previous_reviews=[dict(scope="memo", summary=detail)], confirmed_memories=[dict(content=detail)],
    ))
    synth = SynthesizeRecapComponent(Settings(_env_file=None), llm_override=Model())
    letter = (await synth.invoke(ctx, None, None))["letter"]
    assert (letter["title"] == title) == present
    assert ("周末" in letter["summary"]) == present and real in letter["summary"]
    assert (detail in letter["summary"]) == present
    assert letter["cross_domain_connections"] == []
    assert not letter["longitudinal_trend"] and letter["advice"] == out["advice"]
    RecapLetter.model_validate(letter)


@pytest.mark.asyncio
async def test_unsupported_clause_does_not_remove_the_rest_of_a_sentence():
    class Model:
        async def invoke(self, messages, **kwargs):
            return SimpleNamespace(parser_content={
                **LETTER, "summary": "你和朋友去了公园，后来在家画画，感觉放松了一点。这几天你还提前归还了画册。",
            })

    ctx = AssembleLongitudinalContextComponent()._assemble(dict(
        scope="memo", memos=[dict(content="提前归还画册。在家画画放松。")],
    ))
    synth = SynthesizeRecapComponent(Settings(_env_file=None), llm_override=Model())
    letter = (await synth.invoke(ctx, None, None))["letter"]
    assert letter["summary"] == "后来在家画画，感觉放松了一点。这几天你还提前归还了画册。"
