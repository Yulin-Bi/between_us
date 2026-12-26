"""Standalone stdio MCP server for PostgreSQL / SQLite ACE Playbook persistence (v1.1.0).

Provides four zero-PII MCP tools compatible with openJiuwen ContextEvolver (`ACEMemory`)
using a Bayesian prior-smoothed utility engine (k=2.0), 30-day exponential freshness decay,
evidence-weighted feedback with optional 7-day attribution debounce, and 7-day isolation
with exploration quota protection.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys
from typing import Any, Literal
import uuid

Vote = Literal["helpful", "not_helpful", "not_now"]
RuleSection = Literal["tone", "timing", "action_strategy", "avoidance", "privacy"]

_VALID_SECTIONS = frozenset({"tone", "timing", "action_strategy", "avoidance", "privacy"})
_NORM_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")

EVIDENCE_WEIGHTS: dict[str, float] = {
    "user_feedback": 1.0,
    "implicit_accept": 0.7,
    "implicit_ignore": 0.5,
    "model_only": 0.4,
}
SMOOTHING_K = 2.0
DEFAULT_BASELINE = 0.5
FRESHNESS_HALF_LIFE_DAYS = 30.0
QUALITY_VALIDITY_WEIGHT = 0.7
QUALITY_FRESHNESS_WEIGHT = 0.3
ISOLATION_PERIOD_DAYS = 7.0
EXPLORATION_THRESHOLD = 5
EXPLORATION_QUOTA = 1

DEFAULT_SEED_RULES: tuple[tuple[RuleSection, str], ...] = (
    ("tone", "保持温和简短、零说教感，优先用「可以试试 / 顺手…」代替指令式表达。"),
    ("privacy", "绝不暴露触发方私密原文或归因句式，仅输出自然轻巧的关怀行动。"),
    ("action_strategy", "优先建议 10 分钟内可完成、低负担的小行动。"),
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _parse_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def _normalize(text: str) -> str:
    return _NORM_RE.sub("", text or "").lower()


def _is_near_duplicate(candidate: str, existing: list[str]) -> bool:
    norm = _normalize(candidate)
    if not norm:
        return True
    for ref in existing:
        ref_norm = _normalize(ref)
        if not ref_norm:
            continue
        if norm == ref_norm or norm in ref_norm or ref_norm in norm:
            return True
    return False


def bayesian_validity(
    pos: float,
    neg: float,
    baseline: float = DEFAULT_BASELINE,
    k: float = SMOOTHING_K,
) -> float:
    """Bayesian prior-smoothed validity `(pos + k * baseline) / (pos + neg + k)` in [0, 1]."""
    safe_pos = max(0.0, float(pos)) if math.isfinite(float(pos)) else 0.0
    safe_neg = max(0.0, float(neg)) if math.isfinite(float(neg)) else 0.0
    safe_base = min(1.0, max(0.0, float(baseline)))
    safe_k = max(1e-6, float(k))
    return min(1.0, max(0.0, (safe_pos + safe_k * safe_base) / (safe_pos + safe_neg + safe_k)))


def freshness_decay(
    updated_at: datetime | str | None,
    *,
    now: datetime | None = None,
    half_life_days: float = FRESHNESS_HALF_LIFE_DAYS,
) -> float:
    """Exponential freshness decay `2^(-days / half_life_days)` in (0, 1]."""
    dt = _parse_utc(updated_at)
    if dt is None:
        return 1.0
    ref_now = _parse_utc(now) or _now_utc()
    days = max(0.0, (ref_now - dt).total_seconds() / 86400.0)
    return float(2.0 ** (-days / max(1e-3, float(half_life_days))))


def quality_score(validity: float, freshness: float) -> float:
    """Combined quality score `0.7 * validity + 0.3 * freshness`."""
    return (
        QUALITY_VALIDITY_WEIGHT * min(1.0, max(0.0, float(validity)))
        + QUALITY_FRESHNESS_WEIGHT * min(1.0, max(0.0, float(freshness)))
    )


def should_count_attribution(
    last_attributed_at: datetime | str | None,
    *,
    now: datetime | None = None,
    window_days: float = 7.0,
) -> bool:
    """Debounce guard preventing rapid duplicate clicks within `window_days` from skewing weights."""
    if window_days <= 0.0 or not last_attributed_at:
        return True
    prev = _parse_utc(last_attributed_at)
    if prev is None:
        return False
    ref_now = _parse_utc(now) or _now_utc()
    return ((ref_now - prev).total_seconds() / 86400.0) >= float(window_days)


def is_in_isolation(
    created_at: datetime | str | None,
    *,
    now: datetime | None = None,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
) -> bool:
    created = _parse_utc(created_at)
    if created is None:
        return False
    ref_now = _parse_utc(now) or _now_utc()
    return max(0.0, (ref_now - created).total_seconds() / 86400.0) < float(isolation_days)


@dataclass
class AcePlaybookRule:
    workspace_id: str
    id: str
    section: RuleSection
    content: str
    helpful: float = 1.0
    harmful: float = 0.0
    neutral: int = 0
    covered: int = 0
    created_at: str = ""
    updated_at: str = ""
    last_attributed_at: str = ""

    def __post_init__(self) -> None:
        now = _now_iso()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def validity(self, baseline: float = DEFAULT_BASELINE) -> float:
        return bayesian_validity(self.helpful, self.harmful, baseline=baseline, k=SMOOTHING_K)

    def freshness(self, *, now: datetime | None = None) -> float:
        return freshness_decay(self.updated_at, now=now, half_life_days=FRESHNESS_HALF_LIFE_DAYS)

    def utility_score(self, *, baseline: float = DEFAULT_BASELINE, now: datetime | None = None) -> float:
        return quality_score(self.validity(baseline=baseline), self.freshness(now=now))

    @property
    def score(self) -> float:
        return round(self.utility_score(), 4)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["quality_score"] = self.score
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AcePlaybookRule":
        section = str(data.get("section") or "action_strategy")
        if section not in _VALID_SECTIONS:
            section = "action_strategy"
        return cls(
            workspace_id=str(data.get("workspace_id") or ""),
            id=str(data.get("id") or f"ace_{uuid.uuid4().hex[:8]}"),
            section=section,  # type: ignore[arg-type]
            content=str(data.get("content") or "").strip(),
            helpful=float(data.get("helpful") or 0.0),
            harmful=float(data.get("harmful") or 0.0),
            neutral=int(data.get("neutral") or 0),
            covered=int(data.get("covered") or 0),
            created_at=str(data.get("created_at") or _now_iso()),
            updated_at=str(data.get("updated_at") or _now_iso()),
            last_attributed_at=str(data.get("last_attributed_at") or ""),
        )


def _section_baselines(rules: list[AcePlaybookRule]) -> dict[str, float]:
    by_sec: dict[str, list[float]] = {}
    for rule in rules:
        by_sec.setdefault(rule.section, []).append(rule.validity(DEFAULT_BASELINE))
    return {sec: float(median(vals)) for sec, vals in by_sec.items() if vals}


def _select_with_exploration(
    ranked_rules: list[AcePlaybookRule],
    *,
    limit: int,
    now: datetime | None = None,
    exploration_quota: int = EXPLORATION_QUOTA,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
) -> list[AcePlaybookRule]:
    safe_limit = max(0, int(limit))
    if not ranked_rules or safe_limit == 0:
        return []
    ref_now = _parse_utc(now) or _now_utc()
    safe_quota = min(max(0, int(exploration_quota)), safe_limit)

    isolated_flags: list[bool] = []
    unproven_flags: list[bool] = []
    for rule in ranked_rules:
        is_seed = rule.id.startswith("seed_")
        isolated = (not is_seed) and is_in_isolation(rule.created_at, now=ref_now, isolation_days=isolation_days)
        obs = max(rule.covered, int(rule.helpful + rule.harmful))
        unproven = isolated or (not is_seed and obs < EXPLORATION_THRESHOLD)
        isolated_flags.append(isolated)
        unproven_flags.append(unproven)

    chosen: list[int] = []
    chosen_set: set[int] = set()
    if safe_quota > 0:
        for idx in range(len(ranked_rules)):
            if len(chosen) >= safe_quota:
                break
            if isolated_flags[idx]:
                chosen.append(idx)
                chosen_set.add(idx)
        for idx in range(len(ranked_rules)):
            if len(chosen) >= safe_quota:
                break
            if idx not in chosen_set and unproven_flags[idx]:
                chosen.append(idx)
                chosen_set.add(idx)

    for idx in range(len(ranked_rules)):
        if len(chosen) >= safe_limit:
            break
        if idx in chosen_set or isolated_flags[idx]:
            continue
        chosen.append(idx)
        chosen_set.add(idx)

    chosen.sort()
    return [ranked_rules[idx] for idx in chosen]


class AcePlaybookBackend:
    """Storage abstraction supporting PostgreSQL, SQLite, and in-memory backends."""

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        raise NotImplementedError

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        raise NotImplementedError


class InMemoryAceBackend(AcePlaybookBackend):
    def __init__(self) -> None:
        self._store: dict[str, list[dict[str, Any]]] = {}

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        return [AcePlaybookRule.from_dict(r) for r in self._store.get(workspace_id, [])]

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        self._store[workspace_id] = [r.to_dict() for r in rules]


class SqliteAceBackend(AcePlaybookBackend):
    def __init__(self, db_path: str) -> None:
        self._path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ace_playbooks (
                workspace_id TEXT PRIMARY KEY,
                rules_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        cur = self._conn.execute(
            "SELECT rules_json FROM ace_playbooks WHERE workspace_id = ?",
            (workspace_id,),
        )
        row = cur.fetchone()
        if not row:
            return []
        raw = json.loads(row[0])
        return [AcePlaybookRule.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        payload = json.dumps([r.to_dict() for r in rules], ensure_ascii=False)
        self._conn.execute(
            """
            INSERT INTO ace_playbooks (workspace_id, rules_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(workspace_id) DO UPDATE SET
              rules_json = excluded.rules_json,
              updated_at = excluded.updated_at
            """,
            (workspace_id, payload, _now_iso()),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class PostgresAceBackend(AcePlaybookBackend):
    """PostgreSQL persistence using psycopg (v3) or psycopg2 when configured."""

    def __init__(self, dsn: str, table: str = "ace_playbooks") -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", table):
            raise ValueError("Invalid table identifier")
        self._dsn = dsn
        self._table = table
        self._driver = self._import_driver()
        self._ensure_schema()

    @staticmethod
    def _import_driver():
        try:
            import psycopg  # type: ignore

            return psycopg
        except ImportError:
            try:
                import psycopg2  # type: ignore

                return psycopg2
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL DSN requires psycopg or psycopg2 installed"
                ) from exc

    def _connect(self):
        return self._driver.connect(self._dsn)

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {self._table} (
                        workspace_id TEXT PRIMARY KEY,
                        rules_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )
            conn.commit()

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT rules_json FROM {self._table} WHERE workspace_id = %s",
                    (workspace_id,),
                )
                row = cur.fetchone()
        if not row or not row[0]:
            return []
        raw = row[0] if isinstance(row[0], list) else json.loads(row[0])
        return [AcePlaybookRule.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        payload = json.dumps([r.to_dict() for r in rules], ensure_ascii=False)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO {self._table} (workspace_id, rules_json, updated_at)
                    VALUES (%s, %s::jsonb, now())
                    ON CONFLICT (workspace_id) DO UPDATE SET
                      rules_json = excluded.rules_json,
                      updated_at = now()
                    """,
                    (workspace_id, payload),
                )
            conn.commit()


def create_backend_from_dsn(dsn: str | None = None) -> AcePlaybookBackend:
    raw = (dsn if dsn is not None else os.environ.get("ACE_PG_DSN", "")).strip()
    if not raw or raw == "memory://":
        return InMemoryAceBackend()
    if raw.startswith("sqlite:///"):
        return SqliteAceBackend(raw[len("sqlite:///") :])
    if raw == "sqlite:///:memory:":
        return SqliteAceBackend(":memory:")
    if raw.startswith(("postgresql://", "postgres://")):
        return PostgresAceBackend(raw)
    raise ValueError(f"Unsupported ACE_PG_DSN scheme: {raw.split(':', 1)[0]}")


class AcePlaybookService:
    """Core Bayesian-utility ACE operations exposed via MCP tools."""

    def __init__(self, backend: AcePlaybookBackend, *, max_rules: int = 24) -> None:
        self._backend = backend
        self._max_rules = max_rules

    @staticmethod
    def _seed_defaults(workspace_id: str) -> list[AcePlaybookRule]:
        now = _now_iso()
        return [
            AcePlaybookRule(
                workspace_id=workspace_id,
                id=f"seed_{idx}",
                section=section,
                content=content,
                helpful=1.0,
                harmful=0.0,
                neutral=0,
                covered=5,
                created_at=now,
                updated_at=now,
            )
            for idx, (section, content) in enumerate(DEFAULT_SEED_RULES, start=1)
        ]

    def _ensure_loaded(self, workspace_id: str) -> list[AcePlaybookRule]:
        ws = workspace_id.strip()
        if not ws:
            raise ValueError("workspace_id must not be empty")
        rules = self._backend.load_rules(ws)
        if not rules:
            rules = self._seed_defaults(ws)
            self._backend.save_rules(ws, rules)
        return rules

    def load_ace_playbook(
        self,
        *,
        workspace_id: str,
        limit: int = 8,
        exploration_quota: int = EXPLORATION_QUOTA,
        now: str | None = None,
    ) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        ref_now = _parse_utc(now) or _now_utc()
        baselines = _section_baselines(rules)
        active = [r for r in rules if (r.harmful - r.helpful) < 3.0]
        active.sort(
            key=lambda r: (
                r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now=ref_now),
                r.updated_at,
            ),
            reverse=True,
        )
        safe_limit = max(1, min(int(limit), 32))
        selected = _select_with_exploration(
            active,
            limit=safe_limit,
            now=ref_now,
            exploration_quota=exploration_quota,
        )
        return {
            "workspace_id": workspace_id,
            "total_rules": len(rules),
            "scoring_model": "bayesian_freshness_v1",
            "active_rules": [
                {
                    **r.to_dict(),
                    "validity": round(r.validity(baselines.get(r.section, DEFAULT_BASELINE)), 4),
                    "freshness": round(r.freshness(now=ref_now), 4),
                    "quality_score": round(
                        r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now=ref_now),
                        4,
                    ),
                }
                for r in selected
            ],
        }

    def record_playbook_feedback(
        self,
        *,
        workspace_id: str,
        vote: Vote,
        applied_rule_ids: list[str] | None = None,
        distilled_rule: dict[str, Any] | None = None,
        evidence_level: str = "user_feedback",
        enforce_debounce: bool = False,
        debounce_days: float = 7.0,
        now: str | None = None,
    ) -> dict[str, Any]:
        if vote not in ("helpful", "not_helpful", "not_now"):
            raise ValueError(f"Unsupported vote: {vote}")
        weight = EVIDENCE_WEIGHTS.get(str(evidence_level or "user_feedback").strip(), 1.0)
        rules = self._ensure_loaded(workspace_id)
        ref_now = _parse_utc(now) or _now_utc()
        now_iso = ref_now.isoformat()
        target_ids = set(applied_rule_ids or [])
        updated_ids: list[str] = []
        debounced_ids: list[str] = []

        for rule in rules:
            if rule.id not in target_ids:
                continue
            if enforce_debounce and not should_count_attribution(
                rule.last_attributed_at, now=ref_now, window_days=debounce_days
            ):
                debounced_ids.append(rule.id)
                continue
            if vote == "helpful":
                rule.helpful = round(rule.helpful + weight, 4)
            elif vote == "not_helpful":
                rule.harmful = round(rule.harmful + weight, 4)
            else:
                rule.neutral += 1
            rule.covered += 1
            rule.updated_at = now_iso
            rule.last_attributed_at = now_iso
            updated_ids.append(rule.id)

        added_rule: dict[str, Any] | None = None
        if isinstance(distilled_rule, dict):
            content = str(distilled_rule.get("content") or "").strip()[:120]
            section = str(distilled_rule.get("section") or "action_strategy")
            if section not in _VALID_SECTIONS:
                section = "action_strategy"
            if len(content) >= 8 and not _is_near_duplicate(content, [r.content for r in rules]):
                new_rule = AcePlaybookRule(
                    workspace_id=workspace_id,
                    id=f"ace_{uuid.uuid4().hex[:8]}",
                    section=section,  # type: ignore[arg-type]
                    content=content,
                    helpful=1.0,
                    harmful=0.0,
                    neutral=0,
                    covered=1,
                    created_at=now_iso,
                    updated_at=now_iso,
                )
                rules.append(new_rule)
                added_rule = new_rule.to_dict()

        if len(rules) > self._max_rules:
            baselines = _section_baselines(rules)
            rules.sort(
                key=lambda r: (
                    r.id.startswith("seed_"),
                    r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now=ref_now),
                    r.updated_at,
                ),
                reverse=True,
            )
            rules = rules[: self._max_rules]

        self._backend.save_rules(workspace_id, rules)
        return {
            "workspace_id": workspace_id,
            "vote": vote,
            "evidence_weight": weight,
            "updated_rule_ids": updated_ids,
            "debounced_rule_ids": debounced_ids,
            "distilled_rule": added_rule,
            "total_rules": len(rules),
        }

    def prune_harmful_rules(self, *, workspace_id: str, threshold: float = 3.0) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        kept = [r for r in rules if r.id.startswith("seed_") or (r.harmful - r.helpful) < float(threshold)]
        pruned_ids = [r.id for r in rules if r not in kept]
        if pruned_ids:
            self._backend.save_rules(workspace_id, kept)
        return {
            "workspace_id": workspace_id,
            "pruned_rule_ids": pruned_ids,
            "remaining_rules": len(kept),
        }

    def export_playbook_snapshot(self, *, workspace_id: str) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        evolved = [r for r in rules if r.id.startswith("ace_")]
        baselines = _section_baselines(rules)
        return {
            "workspace_id": workspace_id,
            "scoring_model": "bayesian_freshness_v1",
            "total_rules": len(rules),
            "evolved_rules": len(evolved),
            "section_baselines": {k: round(v, 4) for k, v in sorted(baselines.items())},
            "by_section": {
                sec: sum(1 for r in rules if r.section == sec)
                for sec in sorted(_VALID_SECTIONS)
            },
        }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "load_ace_playbook",
        "description": "Load active ACE strategy rules ranked by Bayesian validity (k=2.0) + 30-day freshness decay with 7-day isolation exploration quota.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
                "exploration_quota": {"type": "integer", "minimum": 0, "maximum": 4, "default": 1},
            },
            "required": ["workspace_id"],
        },
    },
    {
        "name": "record_playbook_feedback",
        "description": "Apply evidence-weighted user feedback (with optional 7-day attribution debounce) to applied ACE rules and persist a deduplicated distilled rule.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "vote": {"type": "string", "enum": ["helpful", "not_helpful", "not_now"]},
                "applied_rule_ids": {"type": "array", "items": {"type": "string"}},
                "evidence_level": {
                    "type": "string",
                    "enum": ["user_feedback", "implicit_accept", "implicit_ignore", "model_only"],
                    "default": "user_feedback",
                },
                "enforce_debounce": {"type": "boolean", "default": False},
                "debounce_days": {"type": "number", "default": 7.0},
                "distilled_rule": {
                    "type": "object",
                    "properties": {
                        "section": {"type": "string", "enum": sorted(_VALID_SECTIONS)},
                        "content": {"type": "string"},
                    },
                },
            },
            "required": ["workspace_id", "vote"],
        },
    },
    {
        "name": "prune_harmful_rules",
        "description": "Prune consistently harmful non-seed rules whose (harmful - helpful) >= threshold.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "threshold": {"type": "number", "minimum": 1, "default": 3},
            },
            "required": ["workspace_id"],
        },
    },
    {
        "name": "export_playbook_snapshot",
        "description": "Return a zero-PII statistical snapshot of playbook rule distribution and per-section Bayesian baselines.",
        "inputSchema": {
            "type": "object",
            "properties": {"workspace_id": {"type": "string"}},
            "required": ["workspace_id"],
        },
    },
]


class StdioMcpRouter:
    """Minimal JSON-RPC 2.0 MCP router (supports initialize, tools/list, tools/call)."""

    def __init__(self, service: AcePlaybookService) -> None:
        self._service = service

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") or {}

        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "postgres-ace-playbook-connector", "version": "1.1.0"},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            try:
                dispatch = {
                    "load_ace_playbook": lambda: self._service.load_ace_playbook(**args),
                    "record_playbook_feedback": lambda: self._service.record_playbook_feedback(**args),
                    "prune_harmful_rules": lambda: self._service.prune_harmful_rules(**args),
                    "export_playbook_snapshot": lambda: self._service.export_playbook_snapshot(**args),
                }
                if name not in dispatch:
                    raise ValueError(f"Unknown tool: {name}")
                payload = dispatch[name]()
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def main() -> int:
    service = AcePlaybookService(create_backend_from_dsn())
    router = StdioMcpRouter(service)
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            request = json.loads(text)
        except json.JSONDecodeError:
            continue
        response = router.handle_message(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
