"""Run the installed openJiuwen SDK, including its workflow start/end/error logs."""
import logging
from types import SimpleNamespace

import pytest
from openjiuwen.core.common.exception.errors import ExecutionError
from openjiuwen.core.common.logging import llm_logger

from app.agents.neutral_mediator import NeutralMediatorEngine
from app.config import Settings


@pytest.mark.asyncio
async def test_sdk_logs_exclude_workflow_input_output_and_errors(caplog):
    private = "协商私密摘要测试内容"
    older = "较早召回的特殊标记"
    public = "公开草案文本测试标记"
    failure = "模型异常携带的特殊标记"

    class Model:
        mode = "ok"

        async def invoke(self, messages, **kwargs):
            if self.mode == "error":
                raise RuntimeError(failure)
            return SimpleNamespace(parser_content={
                "title": public,
                "summary": "共同选择双方都能接受的安排。",
                "reason": "留些余地，方便随时调整。",
                "steps": [private if self.mode == "blocked" else "先看天气"],
            })

    model = Model()
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=model)
    inputs = dict(
        briefs=[{"approved_brief": "想约周末见面。", "original_brief": private}],
        shared_facts=[{"content": older, "older": True}],
    )
    with caplog.at_level(logging.INFO):
        assert (await engine.generate_proposal(**inputs)).proposal["title"] == public
        model.mode = "blocked"
        with pytest.raises(PermissionError):
            await engine.generate_proposal(**inputs)
        model.mode = "error"
        with pytest.raises(ExecutionError):
            await engine.generate_proposal(**inputs)
        try:
            raise ValueError(failure)
        except ValueError:
            llm_logger.exception(failure)
        logging.getLogger("app.control").info("app logging still enabled")

    assert "app logging still enabled" in caplog.text
    assert "workflow_execute_error" in caplog.text
    assert any(r.name == "llm" and r.levelno == logging.ERROR for r in caplog.records)
    assert all(token not in caplog.text for token in (private, older, public, failure))
