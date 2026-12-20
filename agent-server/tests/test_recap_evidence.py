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
    result = await AssembleLongitudinalContextComponent().invoke(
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
