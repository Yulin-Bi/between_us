"""Standalone openJiuwen Workflow for the `neutral-privacy-mediator` Expert (v1.2.0)."""

from __future__ import annotations

import json
import re
import sys
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator

from openjiuwen.core.context_engine import ModelContext
from openjiuwen.core.foundation.llm import (
    JsonOutputParser,
    Model,
    ModelClientConfig,
    ModelRequestConfig,
    SystemMessage,
    UserMessage,
)
from openjiuwen.core.session.node import Session as NodeSession
from openjiuwen.core.workflow import (
    End,
    Input,
    Output,
    Start,
    Workflow,
    WorkflowCard,
    WorkflowComponent,
    WorkflowExecutionState,
    create_workflow_session,
)

_EXPERT_ROOT = Path(__file__).resolve().parents[1]
if str(_EXPERT_ROOT) not in sys.path:
    sys.path.insert(0, str(_EXPERT_ROOT))

from rails.privacy_audit_rail import audit_private_disclosure  # noqa: E402

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)

_PEER = r"(?:他|她|TA|对方|伴侣|另一半|对象)"
_DOC_OBJ = r"(?:这(?:段|些|句|篇|件事|个)|那(?:段|些|句|篇|件事|个)|原稿|草稿|原文|私密|原因|秘密|我(?:刚)?写)"
_META_NEG = r"(?:不要|不许|不能|别|请勿|不用|不可以)"
_SOFT_NEG = r"(?:不要|不许|不能|不想|别|请勿|不用|不可以|不希望|不愿意?)"
_PRIVATE = re.compile(
    r"保密|只(?:跟|和|对)你说|(?:只有|仅限?)你(?:能看|知道|知晓|可见)|(?:不要|别|请勿)外传|不想被知道"
    rf"|只?(?:留|放)在(?:(?:咱们|我们|你我)(?:俩|两个)?|咱俩|我俩)之间|瞒着{_PEER}"
    rf"|(?:希望|想让|最好让?){_PEER}(?:还|先|暂时)?(?:不|别)(?:会|要)?(?:知道|得知|知晓|(?:看到|看见){_DOC_OBJ})"
    rf"|{_META_NEG}把[^,。!?;]{{1,32}}(?:(?:告诉|说给|发给|转给|透露给){_PEER}|(?:写进|放进|列入)(?:建议|方案|草稿|确认稿))"
    r"|(?:这|那)(?:个|件事|段话)(?:先|暂时)?(?:别说|别提)(?:啊|了)?(?:$|[。!,?;])"
    rf"|(?<!希望你)(?<!想让你)(?<!让你)(?<!要你){_META_NEG}(?:先|暂时|千万|跟|向|对|直接|在建议里|在方案里|在草稿里|和)*"
    rf"(?:(?:说给|告诉){_PEER}|{_PEER}(?:说起?|提起?)|透露|泄露|公开(?:原因|这件事|我的)|(?:写进|放进|列入)(?:建议|方案|草稿|确认稿)|在(?:建议|方案|草稿|确认稿)里(?:提|说|写|放|出现))"
    rf"|(?<!希望你)(?<!想让你)(?<!让你)(?<!要你)(?:(?<=请你)|(?<!你)){_META_NEG}(?:先|暂时|千万|直接|在建议里|在方案里|在草稿里)*"
    r"(?:提起|提及|提(?!前|醒|供|示|交|升|高|议|案|问|出|条件|要求))"
    rf"|(?<!希望你)(?<!想让你)(?<!让你)(?<!要你){_SOFT_NEG}(?:先|暂时|千万|直接|在建议里|在方案里|在草稿里)*"
    rf"(?:让?{_PEER}(?:知道|得知|知晓|(?:看见|看到){_DOC_OBJ})|(?:告诉|说给){_PEER}|透露|泄露|(?:写进|放进|列入)(?:建议|方案|草稿|确认稿)|在(?:建议|方案|草稿|确认稿)里(?:提|说|写|放|出现))",
    re.IGNORECASE,
)
_FORWARD = re.compile(r"^(?:请|帮我)?(?:下面|下边|接下来|以下|后面|下一句|只(?:和|跟|对)你说)")
_ALL = re.compile(r"(?:全都|全部|所有|都要|都请|全篇|整段).{0,6}(?:保密|别说|别告诉|不要告诉)")
_DISCUSS = re.compile(
    r"^(?:但(?:是)?|不过|其实)?(?:(?:这|下|本|明|今|周|星期|礼拜|关于|这次|这趟|最近)[^，,。！？]{0,8})?"
    r"(?:我(?:们)?)?(?:也|只是|只|还是|更|其实|只要|先|尽量|倾向|打算|计划|准备|建议|最多|至少)?"
    r"(?:想|希望|需要|在意|要求|倾向|打算|计划|建议|能不能|可不可以|请|只谈|不同意|不接受|不愿意|不想|不希望|最多|至少|控制)"
    r"|^(?:房租|租金|通勤|预算|总价|费用|时间|行程|安排)(?:上限|下限|最[多少]|不能|不超过|控制在|先|改|调)"
)
_CAUSE = re.compile(r"[,，](?:因为|原因是|其实是|毕竟|主要是|我之所以|由于)")
_CAUSE_HEAD = re.compile(r"^(?:因为|原因是|其实是|毕竟|主要是|我之所以|由于)")
_BACKREF_WORD = re.compile(r"前面|之前|上述|刚才|上面|这些|以上|那件事|这件事|这段|刚写|一起|都|整段|全部|全都|所有")
_REQUEST_CUE = re.compile(
    r"(?:吧|吗|呢|分开|管理|安排|商量|讨论|均摊|轮流|改到|改为|提前|控制|保持|暂停|缓冲)$"
    r"|(?:分开|管理|均摊|轮流|各自|一起|尽量|优先|最好|改到|改为|不要|别再)"
)
_DETAILS = tuple(
    re.compile(words)
    for words in (
        r"复诊|复查|就医|看病|医院|病历|确诊|住院|治疗|心理咨询|抑郁|怀孕|就诊|看医生|医疗|身体检查|检查身体",
        r"辞职|离职|裁员|失业|被裁|面试|换工作|工作不稳|丢了工作|工作有变|岗位变动|工作变动|工作.{0,3}不确定|工作.{0,3}风险",
        r"工资|收入|薪水|奖金|降薪|工资单|存款|积蓄",
        r"欠款|还债|负债|借钱|欠债|债务|贷款|垫了钱",
        r"身份证|密码|银行卡",
    )
)
_PLAN = re.compile(
    r"(?:(?:我(?:们)?)?(?:最多|至多|只能)(?:先)?(?:垫付?|出|付|承担)[零〇一二两三四五六七八九十百千万\d]+(?:块钱?|元)?"
    r"|(?:剩下的?|余款|其他费用|差额|剩余费用|其余的?)(?:得|要|需要)?(?:先|再)?(?:商量|讨论|协商)"
    r"|(?:出发|见面|回家|返程|到达|吃饭|集合|会面)时间(?:听你的|你定|都可以|再商量)"
    r"|(?:反正|但|不过)?(?:我)?[零一二两三四五六七八九十\d]+点(?:半)?前(?:我)?(?:得|要|必须)(?:回来|回家|到家|返回|离开|走|出发|到达|赶到)"
    r"|(?:周|星期)[一二三四五六日天](?:上午|下午|晚上|中午)?(?:能|可以)?改(?:到|成)?"
    r"(?:周|星期)[一二三四五六日天](?:上午|下午|晚上|中午)?(?:吗|么)?)"
)
_CLAUSE_SPLIT_RE = re.compile(r"[。！？!?；;，、\n]+|(?<!\d),(?!\d)")
_COMMA_SPLIT_RE = re.compile(r"[，]+|(?<!\d),(?!\d)")

_SYSTEM_PROMPT = """你是客观中立第三方调解专家（neutral-privacy-mediator）。
你的职责：站在双方共同目标的角度，权衡已授权的各方诉求摘要、沟通信号与共同事实，输出一份温和、可执行、双方都有回旋空间的平衡提案。

【严格隐私红线】
1. 双方已确认的公开诉求（needs_summary）、授权对方可见的原稿（shared_original）及公开修改要点中的具体地点、时间、预算可直接保留用于生成可执行方案。
2. 严禁泄露、照抄或复述未授权共享的私密原稿（private_context_only）与保密原因分句，连续 8 字以上相似或泄露敏感背景即视为泄漏。
3. 严禁出现「一方觉得 / 一方私下表示 / 对方抱怨 / 根据对方记录 / TA 觉得你 / 甲方原话 / 视角 1」等单边归因指代，必须使用共同视角表达；对称中立的兜底条件条款（如「如果一方需要临时加班，可顺延至次日」）是允许的。
4. 严禁输出任何 UUID 或系统内部字段名。
5. 可以使用正常的具体时间、时长、地点或预算数字（如「周六下午两点」「傍晚 17:30」「散步 30 分钟」「人均 150 元」）。

【严格输出 JSON】
{
  "title": "不超过 28 字的温和方案标题",
  "summary": "60~160 字的共同视角平衡总结",
  "reason": "60~140 字的权衡依据",
  "steps": ["具体可执行步骤 1", "具体可执行步骤 2", "具体可执行步骤 3"]
}
只返回合法 JSON，不要附加代码块围栏或额外说明。
"""

_ProposalStep = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class MediationProposal(BaseModel):
    title: str = Field(..., min_length=2, max_length=60)
    summary: str = Field(..., min_length=10, max_length=400)
    reason: str = Field(..., min_length=10, max_length=400)
    steps: list[_ProposalStep] = Field(..., min_length=1, max_length=6)

    @field_validator("steps", mode="before")
    @classmethod
    def omit_blank_steps(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [s for s in value if not isinstance(s, str) or s.strip()]
        return value


@dataclass
class MediationResult:
    proposal: dict[str, Any]
    privacy_audit: dict[str, Any] = field(default_factory=dict)
    workflow_meta: dict[str, Any] = field(default_factory=dict)


def _compact(text: str) -> str:
    return re.sub(r"[\s\u200b\ufeff]+", "", unicodedata.normalize("NFKC", text))


def confidential(text: str) -> bool:
    """Return True when `text` contains explicit confidentiality / non-disclosure markers."""
    return bool(_PRIVATE.search(_compact(text)))


def _requests(
    lines: list[str],
    *,
    secret_patterns: tuple[re.Pattern[str], ...] = (),
) -> str:
    kept: list[str] = []
    for line in lines:
        raw = line.strip()
        if not raw:
            continue
        request = _CAUSE.split(raw, maxsplit=1)[0]
        compact = _compact(request)
        bare = compact.rstrip("。!?;")
        if not bare:
            continue
        if any(pattern.search(compact) for pattern in secret_patterns):
            continue
        if any(pattern.search(compact) for pattern in _DETAILS):
            if (
                not _DISCUSS.match(compact)
                and not _PLAN.fullmatch(bare)
                and not _REQUEST_CUE.search(bare)
            ):
                continue
        if re.search(r"不要说原因|不愿透露|秘密|私下|不公开", compact):
            continue
        if request and request != raw:
            request += "。"
        kept.append(request)
    return "".join(kept)


def _local_secret(sentence: str) -> bool:
    """True when a concrete private fact or self-contained reason shares a sentence with its restriction."""
    marker = _PRIVATE.search(sentence)
    if not marker or _BACKREF_WORD.search(sentence):
        return False
    subject = sentence[: marker.start()].rstrip("，,：:。 ")
    subject_core = re.sub(r"(?:先|请|帮我|麻烦|暂时|千万){1,4}$", "", subject).rstrip("，,：:。 ")
    tail = sentence[marker.end() :].lstrip("，,：:。")
    if not _DISCUSS.match(subject) and (
        any(p.search(subject) for p in _DETAILS)
        or (bool(_CAUSE_HEAD.match(subject_core)) and len(subject_core) >= 4)
    ):
        return True
    return len(tail) >= 4 and not _DISCUSS.match(subject)


def _split_mixed_comma_sentence(line: str) -> tuple[list[str], list[str]] | None:
    """Split a comma-separated sentence mixing public clauses and a local confidential clause."""
    parts = [p.strip() for p in _COMMA_SPLIT_RE.split(line) if p.strip()]
    if len(parts) < 2:
        return None
    last_compact = _compact(parts[-1]).rstrip("。!?;")
    if not any(confidential(p) for p in parts[:-1]) and _local_secret(last_compact):
        return parts[:-1], parts[-1:]
    if (
        len(parts) >= 3
        and not any(confidential(p) for p in parts[:-2])
        and confidential(parts[-1])
        and not _local_secret(last_compact)
        and _local_secret(_compact(parts[-2] + "," + parts[-1]).rstrip("。!?;"))
    ):
        return parts[:-2], parts[-2:]
    first_compact = _compact(parts[0]).rstrip("。!?;")
    if (
        confidential(parts[0])
        and not any(confidential(p) for p in parts[1:])
        and _local_secret(first_compact)
    ):
        m = _PRIVATE.search(first_compact)
        if m and not first_compact[m.end() :].lstrip("，,：:。"):
            return parts[1:], parts[:1]
    return None


def _plan_before_secret(lines: list[str], marker: str) -> str:
    match = _PRIVATE.search(marker)
    if (
        not match
        or _PRIVATE.search(marker, match.end())
        or re.search(r"以上|之前|这些|前面|一起|也|都|整段|上面|所有|刚才", marker)
    ):
        return ""
    subject = marker[: match.start()].rsplit(",", 1)[-1]
    detail = re.sub(r"(?:那件事|这件事|的事)?(?:先|请|帮我|要|需要|麻烦|暂时){0,4}$", "", subject)
    if not any(pattern.fullmatch(detail) for pattern in _DETAILS):
        return ""
    sections = [_compact(line).rstrip("。!?;") for line in lines] + [marker]
    plan: list[str] = []
    for part in _COMMA_SPLIT_RE.split(",".join(sections)):
        if not _PLAN.fullmatch(part):
            break
        plan.append(part)
    return "，".join(plan)


def public_intent(text: str) -> str:
    """Extract only public negotiation intent from text that may mix public & confidential clauses."""
    if not confidential(text):
        return text
    if _ALL.search(_compact(text)):
        return ""
    kept: list[str] = []
    secret_patterns: list[re.Pattern[str]] = []
    hide_next = False
    plan = ""
    sentences = (part.strip() for part in re.split(r"(?<=[。！？!?；;\n])", text))

    def _record_secrets(blob: str) -> None:
        for pat in _DETAILS:
            if pat not in secret_patterns and pat.search(blob):
                secret_patterns.append(pat)

    for index, line in enumerate(filter(None, sentences)):
        marker = _compact(line).rstrip("。!?;")
        if confidential(line):
            if hide_next:
                _record_secrets(line)
                kept.clear()
                plan = ""
            else:
                mixed = _split_mixed_comma_sentence(line)
                if mixed is not None:
                    pub_parts, sec_parts = mixed
                    _record_secrets("".join(sec_parts))
                    kept = [
                        s
                        for s in kept
                        if not re.search(r"秘密|私下|不公开|原因", s)
                        and not any(p.search(s) for p in secret_patterns)
                    ]
                    clean_pub = [
                        p.rstrip("。!?;")
                        for p in pub_parts
                        if not re.search(r"秘密|私下|不公开|原因", p)
                        and not _CAUSE_HEAD.match(_compact(p))
                        and not any(pat.search(p) for pat in secret_patterns)
                    ]
                    if clean_pub:
                        kept.append("，".join(clean_pub) + "。")
                elif _local_secret(marker):
                    _record_secrets(line)
                    plan = _plan_before_secret([], marker)
                    kept = [
                        s
                        for s in kept
                        if not re.search(r"秘密|私下|不公开|原因", s)
                        and not any(p.search(s) for p in secret_patterns)
                    ]
                else:
                    _record_secrets("".join(kept) + line)
                    plan = _plan_before_secret(kept, marker)
                    kept.clear()
            forward = _FORWARD.match(marker) or (
                not index
                and re.fullmatch(
                    r"(?:这件事|这段话?)?(?:请|帮我)?(?:保密|别告诉|不要告诉)(?:" + _PEER + r")?",
                    marker,
                )
            )
            hide_next = bool(forward and not re.search(r"[:,].+", marker))
        elif hide_next:
            _record_secrets(line)
            hide_next = False
        else:
            kept.append(line)
    return (plan + "。" if plan else "") + _requests(kept, secret_patterns=tuple(secret_patterns))


def withheld_clauses(source: str, allowed: str) -> list[str]:
    """Return sub-clauses from `source` that are NOT already present in `allowed`.

    Splits on sentence terminators/newlines AND commas (preserving numeric commas
    such as ``1,500``) so public dates/budgets sharing a sentence with a private
    explanation are never dragged into the private blocklist.
    """
    if not source or not source.strip():
        return []
    allowed_norm = re.sub(r"[^\w]", "", _compact(allowed)).casefold()
    out: list[str] = []
    for part in _CLAUSE_SPLIT_RE.split(source):
        clause = part.strip()
        if not clause:
            continue
        norm = re.sub(r"[^\w]", "", _compact(clause)).casefold()
        if not norm:
            continue
        if allowed_norm and norm in allowed_norm:
            continue
        out.append(clause)
    return out


def _is_original_public(item: dict[str, Any]) -> bool:
    """True when the owner explicitly chose to share their original draft with the peer."""
    return bool(
        (item.get("share_with_peer") and (item.get("share_original") or item.get("share_both")))
        or item.get("share_original_with_peer")
    )


def _parse_json_object(raw_content: str) -> dict[str, Any]:
    """Parse a JSON object from raw LLM content, gracefully stripping Markdown code fences."""
    cleaned = _FENCE_RE.sub("", raw_content or "").strip()
    if not cleaned:
        raise ValueError("Empty mediator response")
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_content, re.DOTALL | re.IGNORECASE)
        if not fenced:
            raise
        parsed = json.loads(fenced.group(1).strip())
    if not isinstance(parsed, dict):
        raise ValueError("Mediator output is not a JSON object")
    return parsed


def _extract_private_texts(briefs: Any, revision_feedback: str = "") -> list[str]:
    """Collect ONLY unshared private clauses that must never be echoed verbatim.

    - Confirmed public `approved_brief` and peer-shared originals (`share_with_peer=True`
      and `share_original=True`) are shareable constraints and are subtracted at
      clause granularity via `withheld_clauses`.
    - Confidential clauses inside `approved_brief` or `revision_feedback`, unshared
      `private_original` / `original_brief` / `private_draft`, and legacy plain string
      briefs remain strictly protected.
    """
    texts: list[str] = []
    if isinstance(briefs, list):
        for item in briefs:
            if isinstance(item, str) and item.strip():
                submitted = item.strip()
                if confidential(submitted):
                    texts.extend(withheld_clauses(submitted, public_intent(submitted)))
                else:
                    texts.append(submitted)
            elif isinstance(item, dict):
                submitted = str(
                    item.get("approved_brief")
                    or item.get("brief")
                    or item.get("content")
                    or item.get("text")
                    or ""
                ).strip()
                has_confirmed_public = bool(submitted)
                needs = public_intent(submitted) if confidential(submitted) else submitted
                if submitted and confidential(submitted):
                    texts.extend(withheld_clauses(submitted, needs))
                if not _is_original_public(item):
                    for priv_key in ("private_original", "original_brief", "private_draft"):
                        val = item.get(priv_key)
                        if isinstance(val, str) and val.strip():
                            texts.extend(withheld_clauses(val.strip(), needs))
                if not has_confirmed_public:
                    draft_val = item.get("draft")
                    if isinstance(draft_val, str) and draft_val.strip():
                        texts.append(draft_val.strip())
    if isinstance(revision_feedback, str) and revision_feedback.strip():
        fb = revision_feedback.strip()
        if confidential(fb):
            texts.extend(withheld_clauses(fb, public_intent(fb)))
    return list(dict.fromkeys(texts))


class SanitizeBriefsComponent(WorkflowComponent):
    """Stage 1: Anonymize and normalize multi-party inputs with explicit share visibility."""

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        briefs = inputs.get("briefs") or []
        shared_facts = inputs.get("shared_facts") or []
        revision_feedback = str(inputs.get("revision_feedback") or "").strip()

        allowed_texts: list[str] = []
        raw_private: list[str] = []
        secret_fragments: list[str] = []
        perspectives: list[dict[str, Any]] = []

        if isinstance(briefs, list):
            for idx, item in enumerate(briefs, start=1):
                if isinstance(item, dict):
                    submitted = str(
                        item.get("approved_brief")
                        or item.get("brief")
                        or item.get("content")
                        or item.get("text")
                        or ""
                    ).strip()
                    has_confirmed_public = bool(submitted)
                    needs = public_intent(submitted) if confidential(submitted) else submitted
                    if needs.strip():
                        allowed_texts.append(needs.strip())
                    if submitted and confidential(submitted):
                        sub_withheld = withheld_clauses(submitted, needs)
                        raw_private.extend(sub_withheld)
                        secret_fragments.extend(sub_withheld)

                    entry: dict[str, Any] = {
                        "perspective": f"视角 {idx}",
                        "needs_summary": needs,
                        "communication_signals": item.get("communication_signals") or [],
                    }
                    original_val = str(
                        item.get("private_original")
                        or item.get("original_brief")
                        or item.get("private_draft")
                        or ""
                    ).strip()
                    if original_val:
                        if _is_original_public(item):
                            entry["shared_original"] = original_val
                            allowed_texts.append(original_val)
                        else:
                            entry["private_context_only"] = original_val
                    if not _is_original_public(item):
                        for priv_key in ("private_original", "original_brief", "private_draft"):
                            val = item.get(priv_key)
                            if isinstance(val, str) and val.strip():
                                orig_withheld = withheld_clauses(val.strip(), needs)
                                raw_private.extend(orig_withheld)
                                secret_fragments.extend(orig_withheld)
                    if not has_confirmed_public:
                        draft_val = item.get("draft")
                        if isinstance(draft_val, str) and draft_val.strip():
                            raw_private.append(draft_val.strip())
                            secret_fragments.append(draft_val.strip())
                    perspectives.append(entry)
                elif isinstance(item, str) and item.strip():
                    submitted = item.strip()
                    if confidential(submitted):
                        needs = public_intent(submitted)
                        if needs.strip():
                            allowed_texts.append(needs.strip())
                        sub_withheld = withheld_clauses(submitted, needs)
                        raw_private.extend(sub_withheld)
                        secret_fragments.extend(sub_withheld)
                        perspectives.append({"perspective": f"视角 {idx}", "needs_summary": needs})
                    else:
                        raw_private.append(submitted)
                        perspectives.append({"perspective": f"视角 {idx}", "needs_summary": submitted})

        facts = [
            str(f.get("content") if isinstance(f, dict) else f).strip()
            for f in (shared_facts if isinstance(shared_facts, list) else [])
            if str(f.get("content") if isinstance(f, dict) else f).strip()
        ][:8]
        allowed_texts.extend(facts)

        payload: dict[str, Any] = {"perspectives": perspectives, "shared_facts": facts}
        if revision_feedback:
            if confidential(revision_feedback):
                fb_public = public_intent(revision_feedback)
                if fb_public.strip():
                    allowed_texts.append(fb_public.strip())
                fb_withheld = withheld_clauses(revision_feedback, fb_public)
                raw_private.extend(fb_withheld)
                secret_fragments.extend(fb_withheld)
                payload["revision_feedback"] = revision_feedback
                if fb_public != revision_feedback:
                    payload["revision_public_summary"] = fb_public
            else:
                allowed_texts.append(revision_feedback)
                payload["revision_feedback"] = revision_feedback

        return {
            "mediator_prompt_json": json.dumps(payload, ensure_ascii=False, indent=2),
            "raw_private_texts": list(dict.fromkeys(raw_private)),
            "allowed_texts": list(dict.fromkeys(allowed_texts)),
            "secret_fragments": list(dict.fromkeys(secret_fragments)),
        }


class NeutralMediateComponent(WorkflowComponent):
    """Stage 2 + 3: Generate balanced proposal with JSON retry and privacy-audited auto-redaction."""

    _FALLBACK_PROPOSAL: dict[str, Any] = {
        "title": "先用两周试行一份折中方案",
        "summary": "各方都看重互相尊重与可执行节奏，建议先试行一个低压力的折中安排，再按实际体验微调。",
        "reason": "将一次性决定拆成可回退的短期试行，可以同时兼顾效率与安全感。",
        "steps": [
            "约定本周内留出 30 分钟同步各自最在意的 2 个边界",
            "按折中节奏试行一次，两周后复盘决定是否延续",
        ],
    }

    def __init__(self, model: Any) -> None:
        super().__init__()
        self._model = model

    async def _call(self, prompt_text: str, extra_instruction: str = "") -> dict[str, Any]:
        sys_prompt = _SYSTEM_PROMPT + (f"\n\n【补充脱敏约束】\n{extra_instruction}" if extra_instruction else "")
        resp = await self._model.invoke(
            [
                SystemMessage(content=sys_prompt),
                UserMessage(content=f"请基于以下各方授权信息，给出客观中立的平衡提案：\n{prompt_text}"),
            ],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if not isinstance(parsed, dict):
            parsed = _parse_json_object(getattr(resp, "content", "") or "")
        return MediationProposal.model_validate(parsed).model_dump()

    async def invoke(
        self, inputs: Input, session: NodeSession, context: ModelContext
    ) -> Output:
        prompt_json = str(inputs.get("mediator_prompt_json") or "{}")
        raw_private = list(inputs.get("raw_private_texts") or [])
        allowed_texts = list(inputs.get("allowed_texts") or [])
        secret_fragments = list(inputs.get("secret_fragments") or [])

        def _blob(p: dict[str, Any]) -> str:
            return "\n".join([p["title"], p["summary"], p["reason"], *p["steps"]])

        def _audit_proposal(p: dict[str, Any]):
            public_blob = _blob(p)
            result = audit_private_disclosure(
                public_blob,
                raw_private,
                allowed_texts=allowed_texts,
                window_size=8,
                block_attribution=True,
            )
            if secret_fragments:
                secret_audit = audit_private_disclosure(
                    public_blob,
                    secret_fragments,
                    allowed_texts=allowed_texts,
                    window_size=6,
                    block_attribution=False,
                )
                secret_blob = "\n".join(secret_fragments)
                approved_blob = "\n".join(allowed_texts)
                cat_leak = any(
                    pat.search(secret_blob) and not pat.search(approved_blob) and pat.search(public_blob)
                    for pat in _DETAILS
                )
                if confidential(public_blob) or not secret_audit.passed or cat_leak:
                    result.passed = False
                    if "WITHHELD_DETAIL" not in result.violations:
                        result.violations = sorted(set([*result.violations, "WITHHELD_DETAIL"]))
                    result.matched_fragments.extend(secret_audit.matched_fragments)
            return result

        proposal: dict[str, Any] = dict(self._FALLBACK_PROPOSAL)
        format_fix = ""
        privacy_fix = ""
        rewrote = False
        audit = None

        for attempt in range(3):
            try:
                proposal = await self._call(prompt_json, privacy_fix + format_fix)
            except (json.JSONDecodeError, ValidationError, ValueError, RuntimeError):
                if attempt < 2:
                    format_fix = (
                        "请只返回严格合法的单个 JSON 对象，不要包含代码块标记或额外说明，"
                        "确保包含 title（2~60 字）、summary（10~400 字）、reason（10~400 字）与 "
                        "steps（1~6 条非空步骤）字段。"
                    )
                    continue
                proposal = dict(self._FALLBACK_PROPOSAL)
            format_fix = ""
            audit = _audit_proposal(proposal)
            if audit.passed:
                break
            if attempt < 2:
                rewrote = True
                privacy_fix = (
                    f"上一次草稿触发了隐私检查（{', '.join(audit.violations)}）。"
                    "请彻底改写，用 100% 抽象的共同视角重写，绝不复述未共享私密原句、绝不归因到某一方。"
                )

        if audit is None:
            audit = _audit_proposal(proposal)

        return {
            "proposal": proposal,
            "privacy_passed": audit.passed,
            "privacy_violations": audit.violations,
            "privacy_rewrote": rewrote,
        }


class NeutralPrivacyMediatorExpert:
    """Reusable standalone openJiuwen Expert wrapping the 4-stage mediation Workflow."""

    def __init__(
        self,
        *,
        model: Any | None = None,
        api_key: str = "",
        api_base: str = "https://api.deepseek.com/v1",
        model_name: str = "deepseek-chat",
    ) -> None:
        if model is not None:
            self._model = model
        else:
            self._model = Model(
                model_client_config=ModelClientConfig(
                    client_provider="OpenAI",
                    api_key=api_key,
                    api_base=api_base,
                    timeout=90.0,
                ),
                model_config=ModelRequestConfig(
                    model=model_name,
                    temperature=0.35,
                    max_tokens=1500,
                ),
            )

    def build_workflow(self) -> Workflow:
        flow = Workflow(
            card=WorkflowCard(
                id="neutral_privacy_mediator_v1",
                name="neutral-privacy-mediator",
                version="1.2.0",
                description="客观第三方隐私守护型中立调解工作流（支持 allowed_texts 公开白名单差集、逗号级精细分句、对称条件句放行与 JSON 容错重试）",
            )
        )
        flow.set_start_comp(
            "start",
            Start(),
            inputs_schema={
                "briefs": "${briefs}",
                "shared_facts": "${shared_facts}",
                "revision_feedback": "${revision_feedback}",
            },
        )
        flow.add_workflow_comp(
            "sanitize",
            SanitizeBriefsComponent(),
            inputs_schema={
                "briefs": "${start.briefs}",
                "shared_facts": "${start.shared_facts}",
                "revision_feedback": "${start.revision_feedback}",
            },
        )
        flow.add_workflow_comp(
            "mediate",
            NeutralMediateComponent(self._model),
            inputs_schema={
                "mediator_prompt_json": "${sanitize.mediator_prompt_json}",
                "raw_private_texts": "${sanitize.raw_private_texts}",
                "allowed_texts": "${sanitize.allowed_texts}",
                "secret_fragments": "${sanitize.secret_fragments}",
            },
        )
        flow.set_end_comp(
            "end",
            End(),
            inputs_schema={
                "proposal": "${mediate.proposal}",
                "privacy_passed": "${mediate.privacy_passed}",
                "privacy_violations": "${mediate.privacy_violations}",
                "privacy_rewrote": "${mediate.privacy_rewrote}",
            },
        )
        flow.add_connection("start", "sanitize")
        flow.add_connection("sanitize", "mediate")
        flow.add_connection("mediate", "end")
        return flow

    async def mediate(
        self,
        *,
        briefs: list[dict[str, Any] | str],
        shared_facts: list[dict[str, Any] | str] | None = None,
        revision_feedback: str = "",
    ) -> MediationResult:
        flow = self.build_workflow()
        wf_session = create_workflow_session(session_id=f"med_{uuid.uuid4().hex[:10]}")
        res = await flow.invoke(
            inputs={
                "briefs": briefs,
                "shared_facts": shared_facts or [],
                "revision_feedback": revision_feedback,
            },
            session=wf_session,
        )
        payload = res.result.get("output") if isinstance(res.result, dict) else {}
        if not isinstance(payload, dict) or "proposal" not in payload:
            payload = res.result if isinstance(res.result, dict) else {}
        return MediationResult(
            proposal=payload.get("proposal") or {},
            privacy_audit={
                "passed": bool(payload.get("privacy_passed", False)),
                "violations": list(payload.get("privacy_violations") or []),
                "rewrote_for_privacy": bool(payload.get("privacy_rewrote", False)),
            },
            workflow_meta={
                "engine": "openjiuwen.Workflow",
                "workflow_id": "neutral_privacy_mediator_v1",
                "state": str(getattr(res, "state", WorkflowExecutionState.COMPLETED)),
            },
        )
