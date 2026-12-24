"""Zero-PII outbound enum signal extractor, outbound payload gate, and local advice renderer."""

from __future__ import annotations

import re
from typing import Any, AsyncIterator
import unicodedata

from openjiuwen.core.foundation.tool import Tool, ToolCard

ALLOWED_ACTIONS = frozenset({"offer_company", "give_space", "light_activity", "gentle_check_in"})
ALLOWED_NEEDS = frozenset({"company", "overload", "support"})
ALLOWED_TONES = frozenset({"gentle", "brief"})
ALLOWED_OUTBOUND_KEYS = frozenset({"need", "repeated", "allowed_actions", "prefer_brief"})

_COPY: dict[str, tuple[str, str, str]] = {
    "offer_company": (
        "留几分钟陪伴",
        "可以问一句「想一起待一会儿吗？」聊什么由对方选，安静坐坐也很好。",
        "问一句「想一起待会儿吗？」安静坐坐也很好。",
    ),
    "give_space": (
        "留一点余地",
        "可以把不着急的话题留到下次，先各自做点喜欢的事，等彼此都有空再聊。",
        "把不急的话题留一留，等彼此都有空再聊。",
    ),
    "light_activity": (
        "一起松口气",
        "可以提议各选一首喜欢的歌，一起听几分钟。今天没兴致就留到下次。",
        "可以约着一起听首歌，不方便就改天。",
    ),
    "gentle_check_in": (
        "一句轻轻的问候",
        "可以发一句「刚刚想起你，愿你今天过得舒服些」。不用问原因，也不用催着回复。",
        "发句「刚刚想起你，愿你今天顺心」，不用等回复。",
    ),
}

_CONCRETE_COPY: dict[str, tuple[str, str]] = {
    "offer_company": (
        "可以问一句「想一起坐五分钟吗？」对方点头了再陪一会儿，不必找话题。",
        "问句「一起坐五分钟吗？」不必找话题。",
    ),
    "give_space": (
        "下次想追问时，可以先把问题写进自己的备忘，等对方愿意聊时再提。",
        "先把想问的事记下来，等对方愿意聊。",
    ),
    "light_activity": (
        "可以挑一首三分钟左右的歌，问一句「想一起听听吗？」对方没兴趣就放一放。",
        "选一首三分钟的歌，问句「一起听吗？」",
    ),
    "gentle_check_in": (
        "可以只发一句「今天送你一朵小花，不用回复」，发完就先去忙自己的事。",
        "发句「送你一朵花，不用回」就好。",
    ),
}

_CLAUSES = re.compile(r"[，,。！？!?；;：:\n]+|但是|不过|可是|但")
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_DENY = r"(?:不要|(?<!特)别(?!人)|不想|不愿|不希望|不用|不必|无需|不需要|不允许|请勿|禁止|暂停|停止|关闭|取消)"
_QUIET = re.compile(
    r"免打扰|勿扰|请保密|不要外传|(?:想|让我)(?:自己|一个人)?(?:静静|静一静|安静|独处|单独待)"
    r"|想(?:自己|一个人)待一会"
    rf"|{_DENY}"
    r".{0,16}(?:打扰|联系|回应|安慰|关心|关怀|发卡|卡片|消息|建议|过问|问我|陪|找我|提醒|推送|私信)"
)
_WITHHOLD = re.compile(
    rf"{_DENY}"
    r".{0,16}(?:让.{0,6}担心|知道|知晓|看到|看见|告诉|透露|提起|告知|转告|转达|分享|通知|外传|说出去|说给|说这件事)"
)
_RESUME = re.compile(
    r"(?:我|现在|请|希望|可以|同意|允许){0,4}(?:恢复|重新允许|重新开启|继续)"
    r"(?:给|向)对方(?:发|发送|推送)(?:关怀|关系)?建议[。！!]*"
)
_RECOVERED = re.compile(
    r"好(?:很多|多|些)了|没事了|已经好了|恢复了|(?<!没)(?<!没有)缓过来"
    r"|(?:不(?:再|太|是|怎么|觉得)?|没(?:有)?)(?:那么|很)?(?:累|疲倦|疲惫|焦虑|紧张|担心|难过|生气|失眠)"
    r"|没(?:有)?压力|压力不大|心情(?:很好|不错|好转|平复)|问题解决了|已经解决"
)
_STRAIN = re.compile(
    r"好累|太累|有点累|很累|疲倦|疲惫|焦虑|失眠|睡不着|撑不住|压力大|压力好大|委屈|难过|崩溃|低落|担心|紧张"
)
_NO_ACTIVITY = re.compile(
    r"(?:(?<!特)别(?!人)|不想|不要|避免|不喜欢|拒绝|不愿意|没心情).{0,8}(?:邀请|活动|听.{0,3}歌|音乐|出门|约我)"
)
_OTHER_SUBJECT = re.compile(
    r"^(?:今天|最近|昨天)?(?:我的?|身边的)?(?:他|她|朋友|同事|同学|对方|家人|室友|伴侣|别人|男友|女友)"
)


def _compact(text: str) -> str:
    return re.sub(
        r"[\W_]",
        "",
        _NORMALIZE_RE.sub("", unicodedata.normalize("NFKC", text or "")).casefold(),
    )


def _is_quiet_note(text: str) -> bool:
    if _WITHHOLD.search(_compact(text)):
        return True
    carry = ""
    for part in _CLAUSES.split(text or ""):
        clause = carry + _compact(part)
        if _QUIET.search(clause):
            return True
        denial = re.search(_DENY + "$", clause)
        carry = denial[0] if denial else ""
    return False


def _extract_need(note: str) -> str | None:
    need: str | None = None
    for clause in _CLAUSES.split(note or ""):
        text = _compact(clause)
        if not text or _OTHER_SUBJECT.match(text):
            continue
        if _RECOVERED.search(text):
            need = None
        elif re.search(r"想(?:要|有)?(?:人|你|朋友)陪|希望有人陪", text):
            need = "company"
        elif re.search(r"cpu烧了|生气|愤怒|烦躁|透支", text):
            need = "overload"
        elif _STRAIN.search(text) or re.search(r"哭泣|纠结|做错事", text):
            need = "support"
    return need


def extract_safe_signals(notes: list[str], *, prefer_brief: bool = False) -> dict[str, Any]:
    """Locally distill private notes into closed-enum signals; raw text never leaves this function."""
    cleaned = [n.strip() for n in notes if isinstance(n, str) and n.strip()]
    if not cleaned:
        return {"eligible": False, "reason": "no_notes", "outbound_payload": None}

    active_notes = cleaned
    for idx in reversed(range(len(cleaned))):
        if _is_quiet_note(cleaned[idx]):
            return {"eligible": False, "reason": "quiet_or_withhold_detected", "outbound_payload": None}
        if _RESUME.fullmatch(re.sub(r"\s", "", cleaned[idx])):
            active_notes = cleaned[idx + 1 :]
            break

    if not active_notes:
        return {"eligible": False, "reason": "no_signals_after_resume", "outbound_payload": None}

    needs = [n for n in (_extract_need(note) for note in active_notes) if n is not None]
    if not needs:
        return {"eligible": False, "reason": "recovered_or_no_actionable_need", "outbound_payload": None}

    latest_need = needs[-1]
    repeated = len(needs) >= 2 and needs[-2] == latest_need
    allowed = ["offer_company", "give_space", "light_activity", "gentle_check_in"]
    if any(_NO_ACTIVITY.search(_compact(note)) for note in active_notes):
        allowed = [a for a in allowed if a != "light_activity"]

    return {
        "eligible": True,
        "reason": "ok",
        "outbound_payload": {
            "need": latest_need,
            "repeated": repeated,
            "allowed_actions": allowed,
            "prefer_brief": bool(prefer_brief),
        },
    }


def validate_outbound_payload(payload: Any) -> tuple[bool, list[str]]:
    """Enforce zero-free-text outbound policy: only whitelisted closed enums may leave the server."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return False, ["出站载荷必须是 JSON 对象。"]
    extra_keys = set(payload.keys()) - ALLOWED_OUTBOUND_KEYS
    if extra_keys:
        errors.append(f"禁止发送白名单之外的字段: {sorted(extra_keys)}")
    if payload.get("need") not in ALLOWED_NEEDS:
        errors.append("need 必须是 company / overload / support 之一。")
    if not isinstance(payload.get("repeated"), bool):
        errors.append("repeated 必须是布尔值。")
    if not isinstance(payload.get("prefer_brief", False), bool):
        errors.append("prefer_brief 必须是布尔值。")
    actions = payload.get("allowed_actions")
    if (
        not isinstance(actions, list)
        or not actions
        or any(not isinstance(a, str) or a not in ALLOWED_ACTIONS for a in actions)
    ):
        errors.append("allowed_actions 必须是非空的合法动作枚举数组。")
    return len(errors) == 0, errors


def has_source_collision(rendered_text: str, private_notes: list[str], min_overlap: int = 4) -> bool:
    """Suppress advice if local template text accidentally overlaps >=4 chars of a private note."""
    norm_out = _compact(rendered_text)
    if len(norm_out) < min_overlap:
        return False
    for note in private_notes:
        norm_note = _compact(note)
        if len(norm_note) < min_overlap:
            continue
        for pos in range(0, len(norm_note) - min_overlap + 1):
            if norm_note[pos : pos + min_overlap] in norm_out:
                return True
    return False


def render_local_advice(
    *,
    category: str,
    tone: str = "gentle",
    policies: list[str] | None = None,
    private_notes: list[str] | None = None,
) -> dict[str, Any]:
    """Render first-party local copy from a closed action choice and suppress any source collision."""
    if category == "none":
        return {"should_suggest": False, "category": "none", "reason": "model_declined"}
    if category not in ALLOWED_ACTIONS:
        return {"should_suggest": False, "category": "none", "reason": "invalid_action_enum"}

    policy_set = {str(p).strip().lower() for p in (policies or []) if isinstance(p, str)}
    use_brief = tone == "brief" or "brief" in policy_set
    title, gentle, brief = _COPY[category]
    if "concrete" in policy_set:
        gentle, brief = _CONCRETE_COPY[category]
    body = brief if use_brief else gentle
    if "timing" in policy_set:
        prefix = "先看看现在是否合适。" if ("改天" in body or "留到下次" in body) else "先看看现在是否方便，改天也行。"
        body = prefix + body

    notes = [n for n in (private_notes or []) if isinstance(n, str) and n.strip()]
    if notes and has_source_collision(f"{title}{body}", notes):
        return {
            "should_suggest": False,
            "category": "none",
            "suppressed": True,
            "reason": "local_copy_collided_with_private_note",
        }

    return {
        "should_suggest": True,
        "category": category,
        "tone": "brief" if use_brief else "gentle",
        "title": title,
        "suggestion": body,
        "suppressed": False,
    }


class ZeroLeakAdvisorTool(Tool):
    """openJiuwen Tool for zero-PII outbound signal distillation and local template rendering."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="zero_leak_advisor",
                name="zero_leak_advisor",
                description=(
                    "在本地把私密记录提炼成不含原文的闭合状态标签（自动识别免打扰与已恢复），"
                    "核验发给外部大模型的请求是否零自由文本，并根据模型选出的动作枚举在本地生成安全建议。"
                ),
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "extract_safe_signals",
                                "validate_outbound_payload",
                                "render_local_advice",
                            ],
                            "description": (
                                "要执行的动作：extract_safe_signals(本地提炼无原文状态标签)、"
                                "validate_outbound_payload(检查出站 JSON 是否只含闭合枚举)、"
                                "render_local_advice(按动作枚举与偏好在本地拼装建议并查原文碰撞)。"
                            ),
                        },
                        "notes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "本地私密记录列表（只在本地分析或做碰撞自检，不会发往外部）。",
                        },
                        "prefer_brief": {
                            "type": "boolean",
                            "description": "接收方是否偏好简短语气。",
                        },
                        "payload": {
                            "type": "object",
                            "description": "validate_outbound_payload 时传入准备发给外部模型的 JSON。",
                        },
                        "category": {
                            "type": "string",
                            "enum": [
                                "offer_company",
                                "give_space",
                                "light_activity",
                                "gentle_check_in",
                                "none",
                            ],
                            "description": "render_local_advice 时传入模型选出的动作枚举。",
                        },
                        "tone": {
                            "type": "string",
                            "enum": ["gentle", "brief"],
                            "description": "建议语气：gentle(温和) 或 brief(简短)。",
                        },
                        "policies": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "接收方本地策略标签列表，如 brief、concrete、timing。",
                        },
                    },
                    "required": ["action"],
                },
            )
        )

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        if not isinstance(inputs, dict):
            return {"success": False, "error": "输入参数必须是 JSON 对象。"}
        action = inputs.get("action")
        if not isinstance(action, str) or not action.strip():
            return {
                "success": False,
                "error": "请指定 action（extract_safe_signals / validate_outbound_payload / render_local_advice）。",
            }
        try:
            if action == "extract_safe_signals":
                raw_notes = inputs.get("notes")
                if not isinstance(raw_notes, list):
                    return {"success": False, "error": "notes 必须是字符串数组。"}
                result = extract_safe_signals(
                    raw_notes, prefer_brief=bool(inputs.get("prefer_brief", False))
                )
                return {"success": True, **result}

            if action == "validate_outbound_payload":
                passed, errors = validate_outbound_payload(inputs.get("payload"))
                return {"success": True, "passed": passed, "errors": errors}

            if action == "render_local_advice":
                category = str(inputs.get("category") or "none")
                tone = str(inputs.get("tone") or "gentle")
                raw_policies = inputs.get("policies")
                raw_notes = inputs.get("notes")
                advice = render_local_advice(
                    category=category,
                    tone=tone if tone in ALLOWED_TONES else "gentle",
                    policies=raw_policies if isinstance(raw_policies, list) else [],
                    private_notes=raw_notes if isinstance(raw_notes, list) else [],
                )
                return {"success": True, "advice": advice}

            return {"success": False, "error": f"不支持的 action: {action}"}
        except Exception as exc:
            return {"success": False, "error": f"执行失败: {exc}"}

    async def stream(self, inputs: dict[str, Any], **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield await self.invoke(inputs, **kwargs)
