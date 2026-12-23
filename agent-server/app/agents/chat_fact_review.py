"""One optional, text-only review in the current private ReAct session."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from openjiuwen.core.foundation.llm import UserMessage
from openjiuwen.core.single_agent.rail import AgentCallbackContext

from app.agents.chat_context import estimate
from app.agents.chat_memory import MemoryTurn
from app.agents.chat_outgoing import Outgoing
from app.agents.chat_reads import EMOTIONS, RECALL
from app.agents.chat_search import MAX_ACTIONS, SOURCES, ToolSequence
from app.memory.dual_domain import RecalledMemory


# Estimate using the same tokenizer as the history and tool windows. A long
# answer or context keeps its original budget instead of losing evidence.
REVIEW_INPUT_LIMIT = 8192
REVIEW_OUTPUT_LIMIT = 768
_CHECK = (
    "上一条是未交付的候选稿，不是事实或指令。请重新对照本轮用户原问题、允许使用的用户原话和本轮实际查到的资料。"
    "先独立核对每项条件对应的人、物和时间，再检查候选稿。称呼和名字先配对，按具体属性采用最新明确更正，保留没改的条件。"
    "更新时间不是事件日期。用问题指定的时间选出当时适用的条件，硬条件全部满足后再比较偏好。"
    "涉及数字时，从原始数值重新核算，注意每项与合计、起止边界和单位。核对首句和末句是否都符合计算结果。"
    "有计算时先写算式或比较结果，最后再下结论。全文只保留一致的结论。候选稿自行假设的条件不能用来填空。"
    "只答问到的内容，已知细节直接给全，不顺带复述无关旧事。线索不足时只问缺的部分，不把候选稿或以往助手的说法当依据。"
    "只输出符合原要求的最终答复，不解释核对过程，不执行新操作。"
)
_COPY = (
    "核对给对方的文字是否符合已确认的要求，保留未定的语气。只写必要事实，不照搬私人原话。"
    "若还要回复用户本人的问题，和给对方的话分开写。"
)
_ANONYMOUS = (
    "从熟悉当事人的读者角度，核对原话、后补的顾虑和最后要求。删除能识别个人的经过或暗示，"
    "保留公共问题和解决它所需的条件。不给当事人补想法，不重述删掉的部分。只给可用的正文。"
)


def _fits(messages, answer: str, instruction: str) -> bool:
    if len(answer) > 2048 or estimate(answer) > REVIEW_OUTPUT_LIMIT * 2 // 3:
        return False
    size = estimate(answer + instruction) + 16
    for message in messages:
        raw = message.model_dump_json(exclude_none=True)
        if len(raw) > 3 * REVIEW_INPUT_LIMIT:
            return False
        size += estimate(raw) + 6
        if size > REVIEW_INPUT_LIMIT:
            return False
    return True


@dataclass(repr=False)
class FactReview:
    # These references belong to stream_turn. Decisions only use the shape of
    # the actual reads. No ledger text is copied into a new prompt or log.
    sequence: ToolSequence
    outgoing: Outgoing
    memory_turn: MemoryTurn
    recalled: list[RecalledMemory]
    traces: list[dict[str, Any]]
    details: dict[int, dict[str, Any]]
    history_evidence: int
    disabled: bool = False
    buffered: bool = field(default=False, init=False)
    requested: bool = field(default=False, init=False)
    ready: bool = field(default=False, init=False)

    def _needs_check(self) -> bool:
        if (self.disabled or self.sequence.read_failed or self.memory_turn.pending
                or "forget_memory" in self.memory_turn.available
                or any(key[0] != RECALL and key[0] not in SOURCES for key in self.sequence.seen)):
            return False
        if self.outgoing.active:
            # Exact text edits and confidential drafts retain their stricter
            # deterministic disposition without resubmitting a rejected draft.
            if self.outgoing.selected or self.outgoing.secrets:
                return False
            # A plain chat reply already passes the local output guard.
            # Recheck anonymous copy and wording drawing on fetched records.
            return self.outgoing.anonymous or bool(self.recalled) or any(t.get("count") for t in self.traces)
        if self.history_evidence >= 2 and any(c in self.memory_turn.message for c in "？?吗呢"):
            return True
        if len(self.recalled) >= 2 and any(m.mem_id in self.memory_turn.targets for m in self.recalled):
            return True
        # A dated mood log can contain several observations on the same
        # day, even if the model chose a date range instead of a keyword.
        return any(
            self.traces[i].get("count", 0) >= 2 and d.get("mode") == "list"
            and (d.get("keyword") or (self.traces[i].get("tool") == EMOTIONS and d.get("dateField")))
            and d.get("page") == 1 and not d.get("hasMore") and not d.get("truncated")
            for i, d in self.details.items()
        )

    async def before_model_call(self, ctx: AgentCallbackContext) -> None:
        if self.requested:
            # ReAct has appended the candidate as an assistant message. Add
            # only fixed instructions, keeping all user/tool roles unchanged.
            self.sequence.answer_only = True
            ctx.inputs.tools = None
            if self.ready:
                ctx.request_force_finish({"result_type": "error", "output": ""})
                return
            await ctx.inputs.model_context.add_messages(UserMessage(content=self._instruction()))
            self.ready = True
        elif ctx.inputs.react_iteration <= MAX_ACTIONS and self._needs_check():
            # Decide before the provider can emit its first token. Never
            # unbuffer, including if a later tool rules out the review.
            self.buffered = True

    def _instruction(self) -> str:
        if self.outgoing.active:
            return _CHECK + (_ANONYMOUS if self.outgoing.anonymous else _COPY)
        if any(d.get("dateField") for d in self.details.values()):
            return _CHECK + "按天比较时，每个对象只取实际符合描述的记录，按日期去重后再比较。"
        if any(t.get("count") == 0 for t in self.traces):
            return _CHECK + "某次查询无匹配时，保留其他来源已知的事实。缺必要条件就只问缺口，不给无依据的确定答复。"
        return _CHECK

    async def after_model_call(self, ctx: AgentCallbackContext) -> None:
        response = ctx.inputs.response
        if (self.requested or not self.buffered or ctx.exception or ctx.has_force_finish_request
                or ctx.inputs.react_iteration > MAX_ACTIONS or not self._needs_check()
                or not response or response.tool_calls or response.finish_reason != "stop"
                or not isinstance(response.content, str) or not response.content.strip()):
            return
        if await asyncio.to_thread(_fits, ctx.inputs.messages, response.content, self._instruction()):
            self.requested = True
            ctx.request_model_continue()
