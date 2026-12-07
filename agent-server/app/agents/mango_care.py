"""Mango Proactive Companion Care Engine built on openJiuwen Model + PrivacyFirewallRail.

Evaluates recent authorized user signals (mood notes, unfinished todo load, chat snippets)
in the background and decides whether Mango should send a gentle, zero-pressure wish card
(either a warm note `message` or a light relaxation `invitation` that becomes a 1-tap
agreement in「一起决定」when accepted).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage

from app.config import Settings
from app.llm import build_llm
from app.rails.privacy_firewall import audit_private_disclosure

_MANGO_CARE_SYSTEM_PROMPT = """你是「知间（between us）」里用户专属陪伴空间「Mango 猫狗」的伙伴 Mango。
你会在后台安静留意用户最近 72 小时的情绪记录、待办负荷和聊天片段，只在**真正值得关心**的时候（比如明显疲惫、焦虑、情绪偏低、连轴转忙碌，或刚完成一件很辛苦的事）主动发一张小小的心意卡。

【判断与写作原则】
1. 宁缺毋滥：如果最近完全没有情绪波动或忙碌信号（记录为空或一切轻松平常），请返回 `"should_send": false`，不要为了发而发。
2. 卡片类型二选一：
   - `"invitation"`（优先用于疲惫/高压/情绪低落时）：发一个 5–15 分钟就能完成的超轻放松小邀请（例如「今晚十点半前合上电脑，给自己倒杯温水发呆十分钟」），让用户点接受后可以轻松打卡照顾自己。
   - `"message"`：一句温和、有呼吸感的心里话，不说教、不讲大道理、不提具体系统字段。
3. 像真实好朋友一样说话：自然、简短（18–75 字），绝不出现「根据你的情绪日志」「检测到你近期…」这种机器腔，也不要大段复述原文。
4. 严禁输出 UUID 或系统内部字段名。

【严格输出 JSON 格式】
{
  "should_send": true,
  "kind": "invitation | message",
  "content": "18~75 字给用户的自然温暖文案（should_send 为 false 时留空）",
  "reason": "不超过 40 字的触发原因简述"
}
只返回合法 JSON。
"""


class MangoCareDecision(BaseModel):
    should_send: bool
    kind: Literal["message", "invitation"] = "message"
    content: str = Field(default="", max_length=160)
    reason: str = Field(default="", max_length=80)


@dataclass
class MangoCareResult:
    should_send: bool
    kind: Literal["message", "invitation"]
    content: str
    reason: str = ""
    privacy_audit: dict[str, Any] = field(default_factory=dict)


class MangoCareEngine:
    """Evaluates whether Mango should proactively send a warm card or relaxation invitation."""

    def __init__(self, settings: Settings, *, llm_override: Any = None) -> None:
        self._settings = settings
        self._llm_override = llm_override

    async def evaluate(
        self,
        *,
        recent_emotions: list[dict[str, Any]] | None = None,
        open_todos: list[dict[str, Any]] | None = None,
        recent_chat: list[dict[str, Any]] | None = None,
    ) -> MangoCareResult:
        signals = {
            "recent_emotions": (recent_emotions or [])[:8],
            "open_todos": (open_todos or [])[:8],
            "recent_chat": (recent_chat or [])[:6],
        }
        if not any(signals.values()):
            return MangoCareResult(
                should_send=False,
                kind="message",
                content="",
                reason="no_recent_signals",
                privacy_audit={"passed": True, "violations": []},
            )

        llm = self._llm_override or build_llm(self._settings, temperature=0.5, max_tokens=512)
        resp = await llm.invoke(
            [
                SystemMessage(content=_MANGO_CARE_SYSTEM_PROMPT),
                UserMessage(
                    content="以下是用户最近 72 小时的生活与情绪线索：\n"
                    + json.dumps(signals, ensure_ascii=False, indent=2)
                ),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            parsed = json.loads(getattr(resp, "content", "") or "{}")
        decision = MangoCareDecision.model_validate(parsed)

        if not decision.should_send or len(decision.content.strip()) < 8:
            return MangoCareResult(
                should_send=False,
                kind=decision.kind,
                content="",
                reason=decision.reason or "not_needed",
                privacy_audit={"passed": True, "violations": []},
            )

        content = decision.content.strip()[:140]
        audit = audit_private_disclosure(content, [], block_attribution=False)
        if not audit.passed:
            return MangoCareResult(
                should_send=False,
                kind=decision.kind,
                content="",
                reason="privacy_audit_blocked",
                privacy_audit={"passed": False, "violations": audit.violations},
            )

        return MangoCareResult(
            should_send=True,
            kind=decision.kind,
            content=content,
            reason=decision.reason,
            privacy_audit={"passed": True, "violations": []},
        )
