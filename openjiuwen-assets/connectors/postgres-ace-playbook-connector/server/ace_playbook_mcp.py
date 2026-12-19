"""Standalone stdio MCP server for PostgreSQL / SQLite ACE Playbook persistence.

Provides four zero-PII MCP tools compatible with openJiuwen ContextEvolver
(`ACEMemory` schema) so multi-worker production agents can share, evolve, and
prune per-workspace strategy rules without relying on local JSON files.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

Vote = Literal["helpful", "not_helpful", "not_now"]
RuleSection = Literal["tone", "timing", "action_strategy", "avoidance", "privacy"]

_VALID_SECTIONS = frozenset({"tone", "timing", "action_strategy", "avoidance", "privacy"})
_NORM_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")

DEFAULT_SEED_RULES: tuple[tuple[RuleSection, str], ...] = (
    ("tone", "保持温和简短、零说教感，优先用「可以试试 / 顺手…」代替指令式表达。"),
    ("privacy", "绝不暴露触发方私密原文或归因句式，仅输出自然轻巧的关怀行动。"),
    ("action_strategy", "优先建议 10 分钟内可完成、低负担的小行动。"),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


@dataclass
class AcePlaybookRule:
    workspace_id: str
    id: str
    section: RuleSection
    content: str
    helpful: int = 1
    harmful: int = 0
    neutral: int = 0
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self) -> None:
        now = _now_iso()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    @property
    def score(self) -> float:
        return self.helpful - 1.5 * self.harmful

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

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
            helpful=int(data.get("helpful") or 0),
            harmful=int(data.get("harmful") or 0),
            neutral=int(data.get("neutral") or 0),
            created_at=str(data.get("created_at") or _now_iso()),
            updated_at=str(data.get("updated_at") or _now_iso()),
        )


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
    """Core operations exposed via MCP tools."""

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
                helpful=1,
                harmful=0,
                neutral=0,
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

    def load_ace_playbook(self, *, workspace_id: str, limit: int = 8) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        active = [r for r in rules if (r.harmful - r.helpful) < 3]
        active.sort(key=lambda r: (r.score, r.updated_at), reverse=True)
        return {
            "workspace_id": workspace_id,
            "total_rules": len(rules),
            "active_rules": [r.to_dict() for r in active[: max(1, min(int(limit), 32))]],
        }

    def record_playbook_feedback(
        self,
        *,
        workspace_id: str,
        vote: Vote,
        applied_rule_ids: list[str] | None = None,
        distilled_rule: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if vote not in ("helpful", "not_helpful", "not_now"):
            raise ValueError(f"Unsupported vote: {vote}")
        rules = self._ensure_loaded(workspace_id)
        now = _now_iso()
        target_ids = set(applied_rule_ids or [])
        updated_ids: list[str] = []

        for rule in rules:
            if rule.id not in target_ids:
                continue
            if vote == "helpful":
                rule.helpful += 1
            elif vote == "not_helpful":
                rule.harmful += 1
            else:
                rule.neutral += 1
            rule.updated_at = now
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
                    helpful=1,
                    harmful=0,
                    neutral=0,
                    created_at=now,
                    updated_at=now,
                )
                rules.append(new_rule)
                added_rule = new_rule.to_dict()

        if len(rules) > self._max_rules:
            rules.sort(key=lambda r: (r.id.startswith("seed_"), r.score, r.updated_at), reverse=True)
            rules = rules[: self._max_rules]

        self._backend.save_rules(workspace_id, rules)
        return {
            "workspace_id": workspace_id,
            "vote": vote,
            "updated_rule_ids": updated_ids,
            "distilled_rule": added_rule,
            "total_rules": len(rules),
        }

    def prune_harmful_rules(self, *, workspace_id: str, threshold: int = 3) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        kept = [r for r in rules if r.id.startswith("seed_") or (r.harmful - r.helpful) < threshold]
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
        return {
            "workspace_id": workspace_id,
            "total_rules": len(rules),
            "evolved_rules": len(evolved),
            "by_section": {
                sec: sum(1 for r in rules if r.section == sec)
                for sec in sorted(_VALID_SECTIONS)
            },
        }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "load_ace_playbook",
        "description": "Load active ranked ACE strategy rules for a workspace (auto-seeding baseline rules on first access).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
            },
            "required": ["workspace_id"],
        },
    },
    {
        "name": "record_playbook_feedback",
        "description": "Apply user feedback votes (helpful/not_helpful/not_now) to applied ACE rules and persist a deduplicated distilled rule.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "vote": {"type": "string", "enum": ["helpful", "not_helpful", "not_now"]},
                "applied_rule_ids": {"type": "array", "items": {"type": "string"}},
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
                "threshold": {"type": "integer", "minimum": 1, "default": 3},
            },
            "required": ["workspace_id"],
        },
    },
    {
        "name": "export_playbook_snapshot",
        "description": "Return a zero-PII statistical snapshot of playbook rule distribution by section.",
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
                    "serverInfo": {"name": "postgres-ace-playbook-connector", "version": "1.0.0"},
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
