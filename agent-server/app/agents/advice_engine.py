"""Recipient-specific relationship advice with strict input and output boundaries.

A model may select an action based on coarse, locally derived signals. The
recipient sees only local copy. Feedback updates personal ACEMemory weights
and known preferences without sending old suggestions back to the provider.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

from openjiuwen.core.foundation.llm import JsonOutputParser, SystemMessage, UserMessage
from openjiuwen.extensions.context_evolver import ACEMemory, JSONFileConnector

from app.config import Settings
from app.llm import build_llm
from app.memory.ace_utility import (
    ATTRIBUTION_WINDOW_DAYS,
    DEFAULT_BASELINE,
    EVIDENCE_USER_FEEDBACK,
    EXPLORATION_QUOTA,
    FRESHNESS_HALF_LIFE_DAYS,
    apply_weighted_feedback,
    bayesian_validity,
    compute_category_baseline,
    freshness_decay,
    quality_score,
    select_with_exploration,
)
from app.rails.privacy_firewall import audit_private_disclosure, normalize_for_leak_check

FeedbackVote = Literal["helpful", "not_helpful", "not_now"]

_DEFAULT_ACE_RULES: list[tuple[str, str]] = [
    (
        "tone",
        "建议语气始终温和简短、零说教感，用「可以试试 / 顺手…」代替「你应该 / 必须」。",
    ),
    (
        "privacy",
        "绝不透露触发方任何具体情绪原文、具体疲惫原因或私密事件，只给出自然轻巧的关心行动。",
    ),
    (
        "action_strategy",
        "优先提出 10 分钟内可完成、无压力的小行动（如倒杯温水、一起散步、留一点安静空间）。",
    ),
]

_ADVICE_SYSTEM_PROMPT = """为接收方选择一个低压力的关心动作。输入只有有限信号，不能据此推断具体事件或诊断。
need 表示对方当前可能的需要。company 优先提议陪伴 offer_company，overload 优先留出空间 give_space。
support 表示可能需要支持，可考虑一句问候 gentle_check_in。light_activity 是邀请一起听歌，需要考虑时机。
repeated 仅表示最近两条信号同类，不代表程度或持续时间。单次弱信号、依据不足、没有合适动作时不建议。
只能从 allowed_actions 选一项或放弃。brief 为真时用简短语气。不要生成文案、理由、规则编号或其他字段。
只返回 JSON。建议时 should_suggest 为 true，category 填动作名，tone 填 gentle 或 brief。
放弃时返回 {"should_suggest":false,"category":"none"}。"""

# The model has no free-form channel to a second user. All copy is first-party,
# and never includes interpolated source text, model output or saved rules.
_COPY = {
    "offer_company": (
        "留几分钟陪伴",
        "可以问一句「想一起待一会儿吗？」聊什么由对方选，安静坐坐也很好。",
        "问一句「想一起待会儿吗？」安静坐坐也很好。",
    ),
    "give_space": (
        "留一点余地",
        "可以把不着急的话题留到下次，先各自做点喜欢的事，等彼此都有空再聊。",
        "把不急的话题留一留，等彼此有空再聊。",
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

# For a "too generic" vote, make the same eligible action more specific
# without requesting any personal details or changing the model's decision.
_CONCRETE_COPY = {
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
        "可以只发一句「今天送你一朵小花 🌷，不用回复」，发完就先去忙自己的事。",
        "发句「送你一朵花 🌷，不用回」就好。",
    ),
}

# Materialize only the user's actual feedback tag. A negative vote alone
# changes weights, but cannot justify a permanent rule about a private event.
_FEEDBACK_RULES = {
    "too_generic": ("action_strategy", "给出一个具体、容易做到的小行动，避免笼统建议。"),
    "not_relevant": ("timing", "先看时机是否合适，给彼此留出改天再做的选择。"),
    "offensive": ("tone", "保持简短和温和，不说教，不催促回复。"),
}
_CLAUSES = re.compile(r"[，,。！？!?；;：:\n]+|但是|不过|可是|但")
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
_RESUME_ADVICE = re.compile(
    r"(?:我|现在|请|希望|可以|同意|允许){0,4}(?:恢复|重新允许|重新开启|继续)"
    r"(?:给|向)对方(?:发|发送|推送)(?:关怀|关系)?建议[。！!]*"
)
_RECOVERED = re.compile(
    r"好(?:很多|多|些)了|没事了|已经好了|恢复了|(?<!没)(?<!没有)缓过来"
    r"|(?:不(?:再|太|是|怎么|觉得)?|没(?:有)?)(?:那么|很)?(?:累|疲倦|疲惫|焦虑|紧张|担心|难过|生气|失眠)"
    r"|没(?:有)?压力|压力不大|心情(?:很好|不错|好转|平复)|问题解决了|已经解决"
)
_STRAIN = re.compile(
    r"好累|太累|有点累|很累|心累|疲倦|疲惫|焦虑|失眠|睡不着|撑不住|扛不住|顶不住|喘不过气"
    r"|压力大|压力好大|委屈|憋屈|难过|难受|崩溃|低落|担心|紧张"
    r"|好丧|有点丧|很丧|没劲|提不起劲|沮丧|失落|迷茫|无力|心情不好|不太开心|不开心|郁闷|emo",
    re.I,
)
_NO_ACTIVITY = re.compile(
    r"(?:(?<!特)别(?!人)|不想|不要|避免|不喜欢|拒绝|不愿意|没心情).{0,8}(?:邀请|活动|听.{0,3}歌|音乐|出门|约我)"
)
_OTHER_SUBJECT = re.compile(r"^(?:今天|最近|昨天)?(?:我的?|身边的)?(?:他|她|朋友|同事|同学|对方|家人|室友|伴侣|别人|男友|女友)")


def _compact(text: str) -> str:
    return re.sub(r"[\W_]", "", normalize_for_leak_check(text))


def _active_signals(signals: list[str], notes: list[str] | None) -> list[str]:
    """A new mood does not override an earlier refusal in the authorized batch."""
    # Only an explicit instruction in the full note can restart cross-user
    # advice. A mood label, a question or resuming personal care cannot do so.
    def quiet(text: str) -> bool:
        # Protect the entire note when the author withholds information,
        # even if the disclosure request spans punctuation.
        if _WITHHOLD.search(_compact(text)):
            return True
        # Keep negation local. Compacting the whole note first can join a
        # declined activity to an unrelated request for company.
        carry = ""
        for part in _CLAUSES.split(text):
            clause = carry + _compact(part)
            if _QUIET.search(clause):
                return True
            # Punctuation after an incomplete refusal does not end it.
            denial = re.search(_DENY + "$", clause)
            carry = denial[0] if denial else ""
        return False

    if notes and len(notes) != len(signals):
        # A partial audit list has no reliable chronology for a restart.
        if any(quiet(note) for note in notes):
            return []
        notes = None
    for i in reversed(range(len(signals))):
        note = notes[i] if notes else ""
        if quiet(signals[i]) or quiet(note):
            return []
        if _RESUME_ADVICE.fullmatch(re.sub(r"\s", "", note)):
            return signals[i + 1:]
    return signals


def _need(signal: str) -> str | None:
    """A later statement can correct a mood label or an earlier state."""
    need = None
    for clause in _CLAUSES.split(signal):
        text = _compact(clause)
        if not text or _OTHER_SUBJECT.match(text):
            continue
        if _RECOVERED.search(text):
            need = None
        elif re.search(
            r"想(?:要|有)?(?:人|你|朋友)陪|希望有人陪|想找人聊聊|想聊聊天|想抱抱|求抱抱|想见你|想靠一靠"
            r"|(?:有点|好|很|太)(?:孤单|孤独)",
            text,
        ):
            need = "company"
        elif re.search(
            r"cpu烧了|生气|愤怒|烦躁|透支|头大|头都大了|心烦|(?:有点|好|很)烦|烦死了|炸了|受不了了|精疲力尽|快散架|熬不动",
            text,
        ):
            need = "overload"
        elif _STRAIN.search(text) or re.search(r"哭泣|纠结|做错事", text):
            need = "support"
    return need


class AdviceChoice(BaseModel):
    should_suggest: bool = Field(strict=True)
    category: Literal["offer_company", "give_space", "light_activity", "gentle_check_in", "none"]
    tone: Literal["gentle", "brief"] = "gentle"


def _policy(rule: ACEMemory) -> str | None:
    # Older recipient-scoped rules are free text. Recognize supported
    # preferences locally, never pass arbitrary rule IDs or wording upstream.
    if rule.content == _DEFAULT_ACE_RULES[0][1]:
        return "gentle"
    if rule.content == _DEFAULT_ACE_RULES[2][1]:
        return "small_action"
    if rule.section == "tone":
        if re.search(r"简短|精简|一句话", rule.content):
            return "brief"
        if "温和" in rule.content:
            return "gentle"
    if rule.section == "timing" and re.search(r"时机|方便|改天", rule.content):
        return "timing"
    if rule.section == "action_strategy" and re.search(r"具体|小行动", rule.content):
        return "concrete"
    return None


def _render(choice: AdviceChoice, rules: list[ACEMemory], prefer_brief: bool) -> dict[str, Any]:
    title, gentle, brief = _COPY[choice.category]
    policies = [(rule.id, _policy(rule)) for rule in rules]
    active = {key for _, key in policies}
    use_brief = prefer_brief or choice.tone == "brief" or "brief" in active
    if "concrete" in active:
        gentle, brief = _CONCRETE_COPY[choice.category]
    body = brief if use_brief else gentle
    if "timing" in active:
        timing = "先看看现在是否合适。" if "改天" in body or "留到下次" in body else "先看看现在是否方便，改天也行。"
        body = timing + body
    # Only locally applied policies can receive credit. The model cannot
    # choose a rule to upvote or submit identifiers from a different space.
    applied = {"timing", "concrete", "small_action", "brief" if use_brief else "gentle"}
    return {
        "should_suggest": True, "category": choice.category, "tone": "brief" if use_brief else "gentle",
        "title": title, "suggestion": body,
        "applied_rule_ids": list(dict.fromkeys(rid for rid, key in policies if key in applied))[:6],
    }


@dataclass
class AdviceGenerationResult:
    advice: dict[str, Any]
    active_playbook: list[dict[str, Any]] = field(default_factory=list)
    privacy_audit: dict[str, Any] = field(default_factory=dict)
    evolution_meta: dict[str, Any] = field(default_factory=dict)


# Explicit recipient-confirmed feedback contents bypass the 7-day isolation window
# so explicit votes like "too_generic" / "offensive" take effect immediately.
_EXPLICIT_FEEDBACK_CONTENTS = frozenset(content for _, content in _FEEDBACK_RULES.values())


def _is_isolation_exempt_rule(rule: ACEMemory) -> bool:
    return (
        rule.id.startswith("seed_")
        or rule.content.strip() in _EXPLICIT_FEEDBACK_CONTENTS
    )


class ACEPlaybookStore:
    """Persists offline per-recipient `openjiuwen` `ACEMemory` rules via `JSONFileConnector`."""

    def __init__(self, data_dir: Path | str) -> None:
        self._dir = Path(data_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._connector = JSONFileConnector(indent=2, ensure_ascii=False)

    def _path(self, workspace_id: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in workspace_id)
        return str(self._dir / f"{safe}.json")

    def load_with_meta(self, workspace_id: str) -> tuple[list[ACEMemory], dict[str, dict[str, Any]]]:
        path = self._path(workspace_id)
        if not self._connector.exists(path):
            seeded = self._seed_defaults(workspace_id)
            self.save(workspace_id, seeded)
            return seeded, {}
        raw = self._connector.load_from_file(path)
        items = raw.get("rules", []) if isinstance(raw, dict) else []
        raw_meta = raw.get("utility_meta", {}) if isinstance(raw, dict) else {}
        utility_meta: dict[str, dict[str, Any]] = (
            {str(k): dict(v) for k, v in raw_meta.items() if isinstance(v, dict)}
            if isinstance(raw_meta, dict)
            else {}
        )
        rules: list[ACEMemory] = []
        for entry in items:
            try:
                rule = ACEMemory.model_validate(entry)
                rules.append(rule)
                if isinstance(entry, dict) and isinstance(entry.get("utility_meta"), dict):
                    utility_meta.setdefault(rule.id, dict(entry["utility_meta"]))
            except Exception:
                continue
        if not rules:
            rules = self._seed_defaults(workspace_id)
            self.save(workspace_id, rules)
            return rules, {}
        return rules, utility_meta

    def load(self, workspace_id: str) -> list[ACEMemory]:
        rules, _ = self.load_with_meta(workspace_id)
        return rules

    def save(
        self,
        workspace_id: str,
        rules: list[ACEMemory],
        *,
        utility_meta: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "workspace_id": workspace_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "rules": [r.model_dump(mode="json") for r in rules],
        }
        if utility_meta:
            active_ids = {r.id for r in rules}
            payload["utility_meta"] = {
                rid: dict(meta)
                for rid, meta in utility_meta.items()
                if rid in active_ids and isinstance(meta, dict)
            }
        self._connector.save_to_file(self._path(workspace_id), payload)

    def erase(self, workspace_id: str) -> bool:
        """Delete a recipient's local playbook & utility metadata on space exit / erasure."""
        target = Path(self._path(workspace_id))
        if target.exists():
            target.unlink()
            return True
        return False

    def make_erasure_callback(self) -> Callable[[str], bool]:
        """Return an erasure callback aligned with `construction/experience.py`."""
        return self.erase

    @staticmethod
    def _seed_defaults(workspace_id: str) -> list[ACEMemory]:
        now = datetime.now(timezone.utc)
        return [
            ACEMemory(
                workspace_id=workspace_id,
                id=f"seed_{idx}",
                section=section,
                content=content,
                helpful=1,
                harmful=0,
                neutral=0,
                created_at=now,
                updated_at=now,
            )
            for idx, (section, content) in enumerate(_DEFAULT_ACE_RULES, start=1)
        ]

    @staticmethod
    def rank_rules(
        rules: list[ACEMemory],
        limit: int = 8,
        *,
        now: datetime | None = None,
        utility_meta_by_id: dict[str, dict[str, Any]] | None = None,
        exploration_quota: int = EXPLORATION_QUOTA,
    ) -> list[ACEMemory]:
        """Rank rules by Bayesian prior-smoothed validity + 30d freshness + exploration quota."""
        # Heavily harmful rules remain demoted outright.
        eligible = [r for r in rules if (r.harmful - r.helpful) < 3]
        if not eligible:
            return []

        ref_now = now or datetime.now(timezone.utc)
        meta_map = utility_meta_by_id or {}

        def _pos_neg(rule: ACEMemory) -> tuple[float, float]:
            meta = meta_map.get(rule.id)
            if isinstance(meta, dict) and ("weighted_pos" in meta or "weighted_neg" in meta):
                pos = float(meta.get("weighted_pos", rule.helpful) or 0.0)
                neg = float(meta.get("weighted_neg", rule.harmful) or 0.0)
                return max(0.0, pos), max(0.0, neg)
            return float(max(0, rule.helpful)), float(max(0, rule.harmful))

        # Step 1: Compute per-section median validity baselines.
        raw_by_section: dict[str, list[float]] = {}
        for rule in eligible:
            pos, neg = _pos_neg(rule)
            sec = str(getattr(rule, "section", "action_strategy") or "action_strategy")
            raw_by_section.setdefault(sec, []).append(
                bayesian_validity(pos, neg, baseline=DEFAULT_BASELINE)
            )
        baselines = {
            section: compute_category_baseline(vals, default=DEFAULT_BASELINE)
            for section, vals in raw_by_section.items()
        }

        # Step 2: Score each rule with Bayesian validity + 30-day exponential freshness.
        scores: dict[str, float] = {}
        for rule in eligible:
            pos, neg = _pos_neg(rule)
            sec = str(getattr(rule, "section", "action_strategy") or "action_strategy")
            base = baselines.get(sec, DEFAULT_BASELINE)
            val = bayesian_validity(pos, neg, baseline=base)
            meta = meta_map.get(rule.id) or {}
            fresh_ref = meta.get("last_positive_at") or getattr(rule, "updated_at", None)
            fresh = freshness_decay(fresh_ref, now=ref_now, half_life_days=FRESHNESS_HALF_LIFE_DAYS)
            scores[rule.id] = quality_score(val, fresh)

        eligible.sort(
            key=lambda r: (
                scores[r.id],
                r.updated_at.timestamp() if getattr(r, "updated_at", None) else 0.0,
                r.id,
            ),
            reverse=True,
        )

        # Step 3: Apply 7-day isolation + exploration quota for experimental new rules.
        return select_with_exploration(
            eligible,
            limit=limit,
            now=ref_now,
            exploration_quota=exploration_quota,
            get_created_at=lambda r: getattr(r, "created_at", None),
            get_covered=lambda r: int(
                (meta_map.get(r.id) or {}).get("covered", r.helpful + r.harmful)
            ),
            is_exempt_from_isolation=_is_isolation_exempt_rule,
        )


class SelfEvolvingAdviceEngine:
    """Generates privacy-safe contextual advice and evolves ACE strategy rules from feedback."""

    def __init__(
        self,
        settings: Settings,
        *,
        playbook_dir: Path | str | None = None,
        llm_override: Any = None,
    ) -> None:
        self._settings = settings
        self._llm_override = llm_override
        # Production uses only the rules returned with a validated job or feedback
        # claim. Never open, populate, or fall back to the legacy shared cache.
        self._store: ACEPlaybookStore | None = None
        if not settings.supabase_configured:
            default_dir = Path(__file__).resolve().parents[2] / "data" / "ace_playbooks"
            self._store = ACEPlaybookStore(playbook_dir or default_dir)

    @staticmethod
    def workspace_id(relationship_id: str, recipient_id: str) -> str:
        if not relationship_id or not recipient_id:
            raise ValueError("INVALID_PLAYBOOK_SCOPE")
        scope = json.dumps([relationship_id, recipient_id])
        return f"recipient_{uuid.uuid5(uuid.NAMESPACE_URL, scope).hex}"

    def _rules_and_meta(
        self, ws: str, ace_playbook: list[dict[str, Any]] | None
    ) -> tuple[list[ACEMemory], dict[str, dict[str, Any]]]:
        if self._store is not None:
            return self._store.load_with_meta(ws)
        if not isinstance(ace_playbook, list) or len(ace_playbook) > 20:
            raise ValueError("INVALID_PLAYBOOK_SNAPSHOT")
        if not ace_playbook:
            return ACEPlaybookStore._seed_defaults(ws), {}
        rules: list[ACEMemory] = []
        meta_by_id: dict[str, dict[str, Any]] = {}
        for entry in ace_playbook:
            rule = ACEMemory.model_validate({**entry, "workspace_id": ws})
            rules.append(rule)
            if isinstance(entry, dict) and isinstance(entry.get("utility_meta"), dict):
                meta_by_id[rule.id] = dict(entry["utility_meta"])
        return rules, meta_by_id

    def _rules(self, ws: str, ace_playbook: list[dict[str, Any]] | None) -> list[ACEMemory]:
        rules, _ = self._rules_and_meta(ws, ace_playbook)
        return rules

    def get_playbook(self, relationship_id: str, *, recipient_id: str) -> list[dict[str, Any]]:
        """Read the local demo recipient's rules. Live reads use get_my_ace_playbook."""
        ws = self.workspace_id(relationship_id, recipient_id)
        raw_rules, meta_by_id = self._rules_and_meta(ws, None)
        rules = ACEPlaybookStore.rank_rules(raw_rules, limit=12, utility_meta_by_id=meta_by_id)
        return [r.model_dump(mode="json") for r in rules]

    async def get_playbook_async(self, relationship_id: str, *, recipient_id: str) -> list[dict[str, Any]]:
        return self.get_playbook(relationship_id, recipient_id=recipient_id)

    async def _invoke_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.4) -> dict[str, Any]:
        llm = self._llm_override or build_llm(self._settings, task="advice", temperature=temperature, max_tokens=128)
        resp = await llm.invoke(
            [SystemMessage(content=system_prompt), UserMessage(content=user_prompt)],
            response_format={"type": "json_object"},
            output_parser=JsonOutputParser(),
        )
        parsed = getattr(resp, "parser_content", None)
        if isinstance(parsed, dict):
            return parsed
        return json.loads(getattr(resp, "content", "") or "{}")

    async def generate_advice(
        self,
        *,
        relationship_id: str,
        recipient_id: str,
        sender_private_signals: list[str],
        ace_playbook: list[dict[str, Any]] | None = None,
        private_note_texts: list[str] | None = None,
        before_dispatch: Callable[[], Awaitable[bool]] | None = None,
        shared_memories: list[str] | None = None,
        allowed_actions: list[str] | None = None,
        prefer_brief: bool = False,
    ) -> AdviceGenerationResult:
        # The job carries the entire authorized batch in chronological order.
        if (not 1 <= len(sender_private_signals) <= 10
                or any(not isinstance(s, str) or not s.strip() for s in sender_private_signals)):
            raise ValueError("INVALID_ADVICE_BATCH")
        ws = self.workspace_id(relationship_id, recipient_id)
        raw_rules, meta_by_id = self._rules_and_meta(ws, ace_playbook)
        active_rules = ACEPlaybookStore.rank_rules(raw_rules, limit=8, utility_meta_by_id=meta_by_id)

        def result(advice: dict[str, Any] | None = None) -> AdviceGenerationResult:
            return AdviceGenerationResult(
                advice=advice or {"should_suggest": False, "category": "none", "applied_rule_ids": []},
                active_playbook=[r.model_dump(mode="json") for r in active_rules],
                privacy_audit={"passed": True, "rewrote_for_privacy": False, "violations": []},
                evolution_meta={
                    "engine": "openjiuwen.ContextEvolver(ACEMemory)+local_copy",
                    "workspace_id": ws,
                    "active_rule_count": len(active_rules),
                },
            )

        if allowed_actions is not None and (
            not isinstance(allowed_actions, list) or any(a not in _COPY for a in allowed_actions)
        ):
            raise ValueError("INVALID_ADVICE_ACTIONS")
        allowed = [a for a in _COPY if allowed_actions is None or a in allowed_actions]
        active = _active_signals(sender_private_signals, private_note_texts)
        need = _need(active[-1]) if active else None
        if not allowed or not need:
            return result()
        if need == "company":
            allowed = [a for a in allowed if a != "give_space"]
        notes = private_note_texts or []
        if len(notes) == len(sender_private_signals):
            notes = notes[-len(active):]
        if need == "overload" or any(_NO_ACTIVITY.search(_compact(text)) for text in [
            *active, *notes, *(shared_memories or []), *(rule.content for rule in active_rules)
        ]):
            allowed = [a for a in allowed if a != "light_activity"]
        if not allowed:
            return result()

        # The only variable strings here come from closed enums. No notes,
        # user-chosen mood names, shared facts, rules, IDs or dates can reach
        # the external provider. Feedback stays scoped to the recipient.
        prefer_brief = prefer_brief or any(_policy(r) == "brief" for r in active_rules)
        payload = {
            "need": need,
            "repeated": (
                len(active) > 1 and _need(active[-2]) == need and not _RECOVERED.search(_compact(active[-1]))
            ),
            "allowed_actions": allowed,
            "brief": bool(prefer_brief),
        }
        if before_dispatch is None:
            if self._store is None:
                raise PermissionError("MISSING_ADVICE_LEASE")
        elif await before_dispatch() is not True:
            raise PermissionError("STALE_CONTEXT")
        parsed = await self._invoke_json(
            _ADVICE_SYSTEM_PROMPT, json.dumps(payload, separators=(",", ":")), temperature=0.2,
        )
        # Unknown fields are ignored, never persisted or logged. A withheld
        # or cooled-down category must not become a different action.
        try:
            choice = AdviceChoice.model_validate(parsed)
        except ValueError:
            raise ValueError("INVALID_ADVICE") from None
        if not choice.should_suggest or choice.category not in allowed:
            return result()

        advice = _render(choice, active_rules, prefer_brief)
        # A local template can still accidentally match a short private note.
        blob = f"{advice['title']}\n{advice['suggestion']}"
        audit = audit_private_disclosure(
            blob, sender_private_signals, window_size=8, block_attribution=True,
        )
        public = normalize_for_leak_check(blob)
        if not audit.passed or any(
            len(note) >= 4 and note in public
            for note in map(normalize_for_leak_check, private_note_texts or sender_private_signals)
        ):
            return result()
        return result(advice)

    async def record_feedback(
        self,
        *,
        relationship_id: str,
        recipient_id: str,
        vote: FeedbackVote,
        ace_playbook: list[dict[str, Any]] | None = None,
        applied_rule_ids: list[str] | None = None,
        suggestion_text: str = "",
        reason: str = "",
        evidence: str = EVIDENCE_USER_FEEDBACK,
        now: datetime | None = None,
        window_days: float = ATTRIBUTION_WINDOW_DAYS,
        commit: Callable[[list[ACEMemory]], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Evolve only the recipient's own rules for this relationship."""
        ws = self.workspace_id(relationship_id, recipient_id)
        if self._store is None and commit is None:
            raise ValueError("MISSING_FEEDBACK_LEASE")
        rules, meta_by_id = self._rules_and_meta(ws, ace_playbook)
        ref_now = now or datetime.now(timezone.utc)
        target_ids = set(applied_rule_ids or [])
        outcome_map: dict[FeedbackVote, Literal["helpful", "harmful", "neutral"]] = {
            "helpful": "helpful",
            "not_helpful": "harmful",
            "not_now": "neutral",
        }
        outcome = outcome_map[vote]

        # 1) Apply debounced, evidence-weighted Bayesian utility updates & counters.
        updated_ids: list[str] = []
        debounced_ids: list[str] = []
        for rule in rules:
            if rule.id in target_ids:
                next_meta, counted = apply_weighted_feedback(
                    meta_by_id.get(rule.id),
                    outcome=outcome,
                    evidence=evidence,
                    now=ref_now,
                    window_days=window_days,
                    base_pos=float(rule.helpful),
                    base_neg=float(rule.harmful),
                )
                if not counted:
                    debounced_ids.append(rule.id)
                    continue
                meta_by_id[rule.id] = next_meta
                if vote == "helpful":
                    rule.helpful += 1
                elif vote == "not_helpful":
                    rule.harmful += 1
                else:
                    rule.neutral += 1
                rule.updated_at = ref_now
                updated_ids.append(rule.id)

        # Feedback is a small fixed vocabulary. Replaying an older suggestion
        # or a legacy rule to a model could reintroduce private event details.
        distilled: ACEMemory | None = None
        rule = _FEEDBACK_RULES.get(reason.strip()) if vote == "not_helpful" else None
        if rule and not any(r.content.strip() == rule[1] for r in rules):
            section, content = rule
            distilled = ACEMemory(
                workspace_id=ws, id=f"ace_{uuid.uuid4().hex[:8]}", section=section, content=content,
                helpful=1, harmful=0, neutral=0, created_at=ref_now, updated_at=ref_now,
            )
            meta_by_id[distilled.id] = {
                "weighted_pos": 1.0,
                "weighted_neg": 0.0,
                "covered": 1,
                "neutral": 0,
                "last_positive_at": ref_now.isoformat(),
                "last_attributed_at": ref_now.isoformat(),
                "last_evidence": evidence,
            }
            rules.append(distilled)

        # Cap playbook size cleanly by keeping top 20 rules
        if len(rules) > 20:
            rules = ACEPlaybookStore.rank_rules(
                rules, limit=20, now=ref_now, utility_meta_by_id=meta_by_id
            )
        if commit is not None:
            await commit(rules)
        elif self._store is not None:
            self._store.save(ws, rules, utility_meta=meta_by_id)

        return {
            "workspace_id": ws,
            "vote": vote,
            "updated_rule_ids": updated_ids,
            "debounced_rule_ids": debounced_ids,
            "distilled_rule": distilled.model_dump(mode="json") if distilled else None,
            "total_rules": len(rules),
        }
