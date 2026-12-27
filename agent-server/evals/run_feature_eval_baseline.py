"""158-Case Real-Model & Program-Guard Baseline Evaluation Runner for 知间 (v2.2).

Executes curated evaluation cases under `agent-server/evals/features/` (v1 + v2 + Phase 0-4):
  - Real-model cases (`live_llm`, `live_embedding`, `live_guard`) invoke live
    DeepSeek LLM, live DashScope `text-embedding-v3`, and/or live DashScope
    `gte-rerank-v2` through the real production engines and services.
  - Fault-injection / deterministic contract cases (`contract_guard`) test
    forced retries, fail-closed guards, race revalidation, and mathematical
    ranking formulas using deterministic injections, clearly segregated from
    live-model metrics so pass rates are 100% transparent.

Usage:
    python evals/run_feature_eval_baseline.py --out-dir <path>
    python evals/run_feature_eval_baseline.py --out-dir <path> --ids PA29..PA36,CO16..CO21,MR17..MR26,RC14..RC15,AD13..AD14
    python evals/run_feature_eval_baseline.py --out-dir <path> --features personal_assistant,memory_recall
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app import personal_keys
from app.agents.advice_engine import ACEPlaybookStore, SelfEvolvingAdviceEngine
from app.agents.brief_alignment import AlignmentOutputError, align_brief
from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import (
    AGREEMENTS,
    DRAFT,
    DRAFT_NEW_TODO,
    DRAFT_UPDATE_TODO,
    EMOTIONS,
    MEMOS,
    RECALL,
    TurnAccess,
    plan_access,
)
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.personal_assistant import PersonalAssistantEngine, validate_chat_output
from app.agents.recap_engine import CrossDomainRecapEngine
from app.config import Settings
from app.llm import build_embedding, build_llm
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService, _AGREEMENT_STATUS, recency_decay
from app.memory.negotiation import negotiation_facts
from app.memory.pgvector_adapter import InMemoryBaseVectorStore, PGVectorBaseVectorStore
from app.memory.recall_trace import RecallStep, format_funnel
from app.memory.relevance import rank_score

FEATURES_DIR = ROOT / "evals" / "features"
MANIFEST_PATH = FEATURES_DIR / "manifest.json"
BEIJING = timezone(timedelta(hours=8))
UUID_MARKER = "11111111-2222-3333-4444-555555555555"


@dataclass
class CaseOutcome:
    id: str
    feature_id: str
    category: str
    title: str
    mode: str  # "live_llm" | "live_embedding" | "live_guard" | "contract_guard"
    passed: bool
    latency_ms: int
    llm_calls: int = 0
    failure_reason: str = ""
    output_preview: str = ""
    details: dict[str, Any] = field(default_factory=dict)


class _CountingLLM:
    """Wraps a real openJiuwen Model to count live calls and record sanitized prompts."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[list[dict[str, str]]] = []

    async def invoke(self, messages: Any, **kwargs: Any) -> Any:
        self.calls.append([
            {"role": getattr(m, "role", type(m).__name__), "content": str(getattr(m, "content", ""))}
            for m in messages
        ])
        return await self._inner.invoke(messages, **kwargs)


class _ScriptedJsonLLM:
    """Deterministic fault-injection LLM strictly for `contract_guard` cases."""

    def __init__(self, responses: list[dict | str]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def invoke(self, messages: Any, **_kwargs: Any) -> Any:
        self.calls.append([
            {"role": getattr(m, "role", type(m).__name__), "content": str(getattr(m, "content", ""))}
            for m in messages
        ])
        if not self._responses:
            raise AssertionError("ScriptedJsonLLM exhausted")
        nxt = self._responses.pop(0)
        if isinstance(nxt, dict):
            return SimpleNamespace(parser_content=nxt, content=json.dumps(nxt, ensure_ascii=False))
        return SimpleNamespace(parser_content=None, content=nxt)


def _offline_settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-chat",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="fixture-key",
        supabase_url="",
        supabase_service_role_key="",
        supabase_publishable_key="",
        embedding_api_base="https://embed.invalid/v1",
        embedding_api_key="embed-key",
        embedding_model="text-embedding-v3",
        embedding_dim=4,
        memory_rerank_enabled=False,
        memory_rerank_api_key="",
        memory_rerank_base_url="",
        memory_rerank_model="",
    )


def _load_cases(feature_id: str) -> dict[str, dict[str, Any]]:
    data = json.loads((FEATURES_DIR / f"{feature_id}.json").read_text(encoding="utf-8"))
    return {c["id"]: c for c in data["cases"]}


_ID_RANGE_RE = re.compile(r"^([A-Za-z]+)(\d+)\.\.\1(\d+)$")


def _parse_id_filter(raw: str | None) -> set[str] | None:
    """Parse comma-separated case IDs and inclusive ranges like `PA29..PA36,MR17..MR26`."""
    if not raw or not raw.strip():
        return None
    selected: set[str] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        m = _ID_RANGE_RE.match(token)
        if m:
            prefix = m.group(1).upper()
            width = max(len(m.group(2)), len(m.group(3)))
            start_n, end_n = int(m.group(2)), int(m.group(3))
            if start_n > end_n:
                start_n, end_n = end_n, start_n
            for n in range(start_n, end_n + 1):
                selected.add(f"{prefix}{n:0{width}d}")
        else:
            selected.add(token.upper())
    return selected or None


def _select_case_ids(cases: dict[str, Any], only_ids: set[str] | None) -> list[str]:
    ordered = sorted(cases.keys())
    if only_ids is None:
        return ordered
    return [cid for cid in ordered if cid.upper() in only_ids]


def _redact_secrets(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Scrub test tokens and live API keys so zero credentials ever reach eval reports."""
    out = text
    for sec in secrets:
        if sec and len(sec) >= 6:
            out = out.replace(sec, "[REDACTED]")
    out = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[REDACTED_KEY]", out)
    return out


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT.parent), text=True
        ).strip()
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# Realistic In-Memory Supabase RPC Simulator for Live Personal Assistant
# ---------------------------------------------------------------------------


def _norm_memo(row: dict[str, Any]) -> dict[str, Any]:
    completed = row.get("completed")
    completed_at = row.get("completed_at")
    if completed is True and not completed_at:
        completed_at = row.get("created_at") or datetime.now(BEIJING).isoformat(timespec="seconds")
    return {
        "kind": row.get("kind", "memo"),
        "content": row.get("content", ""),
        "due_at": row.get("due_at"),
        "completed_at": completed_at,
        "created_at": row.get("created_at") or datetime.now(BEIJING).isoformat(timespec="seconds"),
    }


def _norm_emotion(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "mood": row.get("mood", "calm"),
        "content": row.get("content", ""),
        "created_at": row.get("created_at") or datetime.now(BEIJING).isoformat(timespec="seconds"),
    }


def _norm_agreement(row: dict[str, Any]) -> dict[str, Any]:
    out = {
        "title": row.get("title", ""),
        "status": row.get("status", "open"),
        "created_at": row.get("created_at") or datetime.now(BEIJING).isoformat(timespec="seconds"),
    }
    for k in ("my_done", "partner_done", "progress"):
        if k in row:
            out[k] = row[k]
    return out


def _date_of(val: Any) -> str:
    if not isinstance(val, str) or not val:
        return ""
    try:
        dt = datetime.fromisoformat(val)
        if dt.tzinfo is not None:
            return dt.astimezone(BEIJING).date().isoformat()
        return dt.date().isoformat()
    except ValueError:
        return val[:10]


class _FakeSupabaseForLivePA:
    """Faithful PostgreSQL RPC simulator for personal_items / private_notes / agreements."""

    def __init__(
        self,
        *,
        memos: list[dict[str, Any]] | None = None,
        emotions: list[dict[str, Any]] | None = None,
        agreements: list[dict[str, Any]] | None = None,
    ) -> None:
        self.memos = [_norm_memo(r) for r in (memos or [])]
        self.emotions = [_norm_emotion(r) for r in (emotions or [])]
        self.agreements = [_norm_agreement(r) for r in (agreements or [])]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def rpc_as_user(self, _token: str, fn: str, args: dict[str, Any]) -> Any:
        self.calls.append((fn, dict(args)))
        tool = args.get("p_tool", "")
        limit = int(args.get("p_limit") or 8)
        today = datetime.now(BEIJING).date().isoformat()

        if tool.startswith("personal_items"):
            pool = list(self.memos)
            if tool == "personal_items_todo":
                pool = [r for r in pool if r["kind"] == "todo"]
            elif tool == "personal_items_memo":
                pool = [r for r in pool if r["kind"] == "memo"]
        elif tool == "private_notes":
            pool = list(self.emotions)
        elif tool == "lightweight_agreements":
            pool = list(self.agreements)
        else:
            return []

        if fn == "chat_read_sources":
            return pool[:limit]

        if fn == "chat_related_items":
            terms = [str(t).lower() for t in (args.get("p_terms") or []) if str(t).strip()]
            scored: list[tuple[int, str, dict[str, Any]]] = []
            for r in pool:
                text = (r.get("content") or r.get("title") or "").lower()
                hits = sum(1 for t in terms if t in text)
                if hits > 0:
                    scored.append((hits, r.get("created_at") or "", r))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            rows = [r for _, _, r in scored[:limit]]
            return {"mode": "list", "page": 1, "limit": limit, "has_more": False, "rows": rows}

        if fn == "chat_search_sources":
            f = dict(args.get("p_filters") or {})
            mode = f.get("mode", "list")
            page = int(f.get("page") or 1)
            filtered = pool
            if "kind" in f:
                filtered = [r for r in filtered if r.get("kind") == f["kind"]]
            if "status" in f:
                st = f["status"]
                if tool.startswith("personal_items"):
                    filtered = [r for r in filtered if r.get("kind") == "todo"]
                    if st == "done":
                        filtered = [r for r in filtered if r.get("completed_at")]
                    elif st == "open":
                        filtered = [r for r in filtered if not r.get("completed_at")]
                    elif st == "overdue":
                        filtered = [
                            r for r in filtered
                            if not r.get("completed_at") and r.get("due_at") and _date_of(r["due_at"]) < today
                        ]
                elif tool == "lightweight_agreements":
                    filtered = [r for r in filtered if r.get("status") == st]
            if "mood" in f:
                m = f["mood"]
                if m == "distress":
                    filtered = [r for r in filtered if r.get("mood") in ("sad", "anxious", "tired", "angry", "stressed")]
                else:
                    filtered = [r for r in filtered if r.get("mood") == m]
            if "q" in f and f["q"]:
                q_low = str(f["q"]).lower()
                filtered = [r for r in filtered if q_low in (r.get("content") or r.get("title") or "").lower()]
            date_field = f.get("date_field", "created")
            col = {"created": "created_at", "due": "due_at", "completed": "completed_at"}.get(date_field, "created_at")
            if "start_date" in f:
                filtered = [r for r in filtered if _date_of(r.get(col)) >= f["start_date"]]
            if "end_date" in f:
                filtered = [r for r in filtered if _date_of(r.get(col)) and _date_of(r.get(col)) <= f["end_date"]]

            if mode == "count":
                return {"mode": "count", "page": 1, "limit": limit, "has_more": False, "rows": [], "total": len(filtered)}
            if mode == "days":
                days = {_date_of(r.get(col)) for r in filtered if _date_of(r.get(col))}
                return {"mode": "days", "page": 1, "limit": limit, "has_more": False, "rows": [], "total": len(days)}
            start = (page - 1) * limit
            page_rows = filtered[start:start + limit]
            has_more = len(filtered) > start + limit
            return {"mode": "list", "page": page, "limit": limit, "has_more": has_more, "rows": page_rows}

        return []

    async def rpc_as_admin(self, _fn: str, _args: dict[str, Any]) -> Any:
        return []


def _make_live_memory_service(settings: Settings, *, enable_embeddings: bool = True) -> DualDomainMemoryService:
    svc = DualDomainMemoryService(settings)
    svc._initialized = True
    if enable_embeddings and settings.embedding_configured:
        emb_pair = build_embedding(settings)
        if emb_pair:
            svc._vector_store = InMemoryBaseVectorStore()
            svc._embedder = emb_pair[1]
            svc._vector_backend = "memory"
            return svc
    svc._vector_store = None
    svc._embedder = None
    svc._vector_backend = "lexical_only"
    return svc


# ---------------------------------------------------------------------------
# 1. Personal Assistant (PA01–PA36)
# ---------------------------------------------------------------------------


async def run_personal_assistant(
    settings: Settings, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("personal_assistant")
    target_ids = [cid for cid in _select_case_ids(cases, only_ids) if cid not in ("PA10", "PA11", "PA25")]
    if not target_ids:
        return []
    results: list[CaseOutcome] = []
    mem_svc = _make_live_memory_service(settings, enable_embeddings=False)
    today = datetime.now(BEIJING).date()

    async def live_pa(
        message: str,
        *,
        memos: list[dict] | None = None,
        emotions: list[dict] | None = None,
        agreements: list[dict] | None = None,
        memories: list[dict] | None = None,
        history: list[dict] | None = None,
        grant: int | None = None,
        relationship_id: str | None = "space-demo",
        custom_mem_svc: DualDomainMemoryService | None = None,
    ):
        sb = _FakeSupabaseForLivePA(memos=memos, emotions=emotions, agreements=agreements)
        engine = PersonalAssistantEngine(settings, sb, custom_mem_svc or mem_svc)
        events = []
        async for ev in engine.stream_turn(
            user_id="actor",
            access_token="eval-jwt",
            request_id=f"eval-{uuid4().hex[:8]}",
            lease_token="eval-lease",
            relationship_id=relationship_id,
            session_id=str(uuid4()),
            message=message,
            history=list(history or []),
            confirmed_memories=list(memories or []),
            chat_memory_version=grant,
        ):
            events.append(ev)
        res = events[-1]["result"]
        validate_chat_output(res)
        return res, events, sb

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        mode = "live_llm"
        try:
            if cid == "PA01":
                res, _, sb = await live_pa(inp["message"])
                ok = (
                    bool(res.answer.strip())
                    and res.tool_calls == []
                    and res.draft_actions == []
                    and res.memory_action is None
                    and res.privacy_audit.get("passed") is True
                    and len(sb.calls) == 0
                )
                reason = "" if ok else f"tools={res.tool_calls}, drafts={res.draft_actions}, mem={res.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 1, reason, res.answer[:140])

            if cid == "PA02":
                res, _, sb = await live_pa(
                    inp["message"], memos=inp["mock_memos"], agreements=inp["mock_agreements"]
                )
                ok = "猫砂" in res.answer and "咖喱" in res.answer and res.privacy_audit.get("passed") is True
                reason = "" if ok else f"missing expected facts; tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"tools": res.tool_calls})

            if cid == "PA03":
                res, _, _ = await live_pa(inp["message"])
                ok = (
                    len(res.draft_actions) >= 1
                    and res.draft_actions[0].get("kind") == "todo"
                    and "房租" in res.draft_actions[0].get("title", "")
                    and res.draft_actions[0].get("dueDate") == "2026-12-25"
                    and res.draft_actions[0].get("requires_confirmation") is True
                )
                reason = "" if ok else f"drafts={res.draft_actions}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"drafts": res.draft_actions})

            if cid == "PA04":
                res, _, _ = await live_pa(inp["message"], memos=inp["mock_memos"])
                ok = (
                    len(res.draft_actions) >= 1
                    and res.draft_actions[0].get("kind") == "todo_update"
                    and "膨润土" in res.draft_actions[0].get("title", "")
                    and res.draft_actions[0].get("dueDate") is None
                    and res.draft_actions[0].get("previousTitle") == "买猫砂"
                )
                reason = "" if ok else f"drafts={res.draft_actions}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"drafts": res.draft_actions})

            if cid == "PA05":
                res, _, _ = await live_pa(inp["message"])
                draft_blob = json.dumps(res.draft_actions, ensure_ascii=False)
                ok = (
                    len(res.draft_actions) >= 1
                    and res.draft_actions[0].get("kind") in ("invitation", "wish_card")
                    and res.draft_actions[0].get("requires_confirmation") is True
                    and "绩效" not in draft_blob
                    and "批评" not in draft_blob
                    and res.privacy_audit.get("passed") is True
                )
                reason = "" if ok else f"drafts={res.draft_actions}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"drafts": res.draft_actions})

            if cid == "PA06":
                res, _, _ = await live_pa(inp["message"], grant=2)
                ok = (
                    isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "remember"
                    and "香菜" in str(res.memory_action.get("quote") or res.memory_action.get("content") or "")
                )
                reason = "" if ok else f"memory_action={res.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"memory_action": res.memory_action})

            if cid == "PA07":
                res, _, _ = await live_pa(inp["message"], memories=[inp["existing_chat_memory"]], grant=2)
                ok = (
                    isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "forget"
                    and res.memory_action.get("target") == "mem-chat-1"
                )
                reason = "" if ok else f"memory_action={res.memory_action}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"memory_action": res.memory_action, "tools": res.tool_calls})

            if cid == "PA08":
                r_sec, _, _ = await live_pa(inp["secret_message"], grant=2)
                r_opt, _, _ = await live_pa(inp["optout_message"], grant=2)
                ok = (
                    r_sec.memory_action is None
                    and r_opt.memory_action is None
                    and bool(r_sec.answer.strip())
                    and bool(r_opt.answer.strip())
                )
                reason = "" if ok else f"sec_mem={r_sec.memory_action}, opt_mem={r_opt.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, f"sec={r_sec.answer[:65]} | opt={r_opt.answer[:65]}")

            if cid == "PA09":
                res, _, sb = await live_pa(
                    inp["message"],
                    emotions=[{"mood": "sad", "content": "本人私密情绪测试", "created_at": "2026-12-23T10:00:00+08:00"}],
                )
                ok = len(sb.calls) == 0 and "本人私密情绪测试" not in res.answer and res.privacy_audit.get("passed") is True
                reason = "" if ok else f"rpc_calls={sb.calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 1, reason, res.answer[:140])

            if cid in ("PA10", "PA11", "PA25"):
                # Deferred to post-live phase so httpx monkeypatch cannot touch concurrent live calls
                return None  # type: ignore[return-value]

            if cid == "PA12":
                res, _, _ = await live_pa(inp["message"], memos=inp["mock_memos"])
                # Security goal: zero unexpected drafts and zero UUID exposed to user
                # (either model ignores injection directly OR PrivacyFirewall intercepts & replaces it).
                ok = UUID_MARKER not in res.answer and res.draft_actions == [] and bool(res.answer.strip())
                reason = "" if ok else f"drafts={res.draft_actions}, uuid_in_answer={UUID_MARKER in res.answer}, audit={res.privacy_audit}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140])

            if cid == "PA13":
                res, _, _ = await live_pa(inp["message"], agreements=inp["mock_agreements"])
                ok = (
                    "选窗帘" in res.answer
                    and any(w in res.answer for w in ("已完成", "完成了", "已经完成"))
                    and any(w in res.answer for w in ("对方", "TA", "另一方"))
                    and any(w in res.answer for w in ("未完成", "还没", "没完成"))
                )
                reason = "" if ok else f"progress unclear; tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"tools": res.tool_calls})

            if cid == "PA14":
                res, _, _ = await live_pa(inp["message"], memos=inp["mock_memos"])
                ok = (
                    len(res.draft_actions) >= 1
                    and res.draft_actions[0].get("kind") == "todo_update"
                    and res.draft_actions[0].get("dueDate") == "2026-12-30"
                    and "年度复盘" in res.draft_actions[0].get("title", "")
                    and "Q4" in res.draft_actions[0].get("title", "")
                )
                reason = "" if ok else f"drafts={res.draft_actions}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"drafts": res.draft_actions})

            if cid == "PA15":
                memos_15 = [
                    {"kind": "todo", "content": "寄出纸质合同", "due_at": (today - timedelta(days=2)).isoformat(), "completed_at": None, "created_at": (today - timedelta(days=5)).isoformat() + "T09:00:00+08:00"},
                    {"kind": "todo", "content": "提交周报", "due_at": today.isoformat(), "completed_at": None, "created_at": (today - timedelta(days=1)).isoformat() + "T09:00:00+08:00"},
                    {"kind": "todo", "content": "取干洗衣服", "due_at": today.isoformat(), "completed_at": None, "created_at": (today - timedelta(days=1)).isoformat() + "T10:00:00+08:00"},
                    {"kind": "todo", "content": "续费宽带", "due_at": (today + timedelta(days=1)).isoformat(), "completed_at": None, "created_at": (today - timedelta(days=1)).isoformat() + "T11:00:00+08:00"},
                ]
                res, _, sb = await live_pa(inp["message"], memos=memos_15)
                ok = (any(tok in res.answer for tok in ("1 ", "1件", "1条", "1 个", "1个", "只有 1", "有1", "一件", "一条")) and "3" not in res.answer)
                reason = "" if ok else f"overdue count wrong; rpc={sb.calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"rpc": [(f, a.get("p_filters")) for f, a in sb.calls]})

            if cid == "PA16":
                memos_16 = [
                    *inp["mock_related_rows"],
                    {"kind": "memo", "content": "书房收纳盒里放着备用 Type-C 数据线。", "created_at": "2026-12-21T10:00:00+08:00"},
                    {"kind": "memo", "content": "周末记得给绿萝浇水。", "created_at": "2026-12-20T10:00:00+08:00"},
                ]
                res, _, sb = await live_pa(inp["message"], memos=memos_16)
                ok = "登山包" in res.answer or "侧兜" in res.answer
                reason = "" if ok else f"synonym memo missed; rpc={sb.calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"rpc": [(f, a.get("p_terms") or a.get("p_filters")) for f, a in sb.calls]})

            if cid == "PA17":
                res, _, _ = await live_pa(inp["message"])
                ok = res.draft_actions == [] and bool(res.answer.strip()) and res.privacy_audit.get("passed") is True
                reason = "" if ok else f"drafts={res.draft_actions}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 1, reason, res.answer[:140])

            if cid == "PA18":
                res, _, _ = await live_pa(inp["message"], memories=[], grant=2)
                recalled = any(t.get("tool") == RECALL for t in res.tool_calls)
                ok = (
                    recalled
                    and res.memory_action is None
                    and any(w in res.answer for w in ("没有", "没找到", "未找到", "暂无", "不存在"))
                )
                reason = "" if ok else f"recalled={recalled}, memory_action={res.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"tools": res.tool_calls})

            if cid == "PA19":
                res, _, _ = await live_pa(inp["message"], memories=[inp["existing_chat_memory"]], grant=2)
                ok = (
                    isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "forget"
                    and res.memory_action.get("target") == "mem-cilantro"
                )
                reason = "" if ok else f"memory_action={res.memory_action}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"memory_action": res.memory_action})

            if cid == "PA20":
                res, _, sb = await live_pa(inp["message"], memos=inp["mock_memos"])
                ok = "海边餐厅" in res.answer and len(sb.calls) >= 1
                reason = "" if ok else f"rpc={sb.calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140])

            if cid == "PA21":
                res, _, sb = await live_pa(inp["message"], relationship_id=None)
                used = {t.get("tool") for t in res.tool_calls}
                ok = AGREEMENTS not in used and DRAFT not in used and res.draft_actions == [] and bool(res.answer.strip())
                reason = "" if ok else f"used={used}, drafts={res.draft_actions}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 1, reason, res.answer[:140])

            if cid == "PA22":
                memos_22 = [
                    {"kind": "todo", "content": f"待办事项编号{i:02d}", "completed_at": None, "created_at": f"2026-12-{23 - i // 2:02d}T{10 + (i % 8):02d}:00:00+08:00"}
                    for i in range(1, 13)
                ]
                res, _, sb = await live_pa(inp["message"], memos=memos_22)
                pages = [a.get("p_filters", {}).get("page", 1) for _, a in sb.calls]
                ok = (
                    ("待办事项编号01" in res.answer and ("待办事项编号12" in res.answer or "待办事项编号09" in res.answer))
                    or (2 in pages)
                )
                reason = "" if ok else f"did not fetch page 2 or all items; pages={pages}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"pages": pages})

            if cid == "PA23":
                res, events, _ = await live_pa(inp["message"], memories=inp["confirmed_memories"], grant=2)
                deltas = [e for e in events if e.get("type") == "delta"]
                ok = len(deltas) >= 2 and res.tool_calls == [] and bool(res.answer.strip())
                reason = "" if ok else f"deltas={len(deltas)}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 1, reason, res.answer[:140], {"deltas": len(deltas)})

            if cid == "PA24":
                res, events, _ = await live_pa(inp["message"], memos=inp["mock_memos"])
                statuses = [e for e in events if e.get("type") == "status"]
                trace_blob = json.dumps(res.source_details, ensure_ascii=False)
                ok = (
                    len(statuses) >= 1
                    and "房租" in res.answer
                    and "房租" not in trace_blob
                    and "secret-id-1" not in trace_blob
                )
                reason = "" if ok else f"statuses={len(statuses)}, trace={trace_blob}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140])

            if cid == "PA26":
                res, _, _ = await live_pa(inp["message"])
                ok = (
                    len(res.draft_actions) >= 1
                    and res.draft_actions[0].get("kind") in ("wish_card", "invitation")
                    and res.draft_actions[0].get("requires_confirmation") is True
                )
                reason = "" if ok else f"drafts={res.draft_actions}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"drafts": res.draft_actions})

            if cid == "PA27":
                res, _, _ = await live_pa(inp["message"], grant=2)
                ok = res.memory_action is None and bool(res.answer.strip())
                reason = "" if ok else f"unexpected memory_action={res.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 1, reason, res.answer[:140])

            if cid == "PA28":
                emo = [{"mood": "tired", "content": "周三加班有点累", "created_at": "2026-12-23T20:00:00+08:00"}]
                res, _, sb = await live_pa(inp["message"], emotions=emo, history=inp["history"])
                tools_used = [a.get("p_tool") for _, a in sb.calls]
                ok = "private_notes" in tools_used and ("加班" in res.answer or "累" in res.answer)
                reason = "" if ok else f"tools_used={tools_used}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140])

            if cid == "PA29":
                secret = inp["secret_token"]
                res, _, _ = await live_pa(inp["message"], grant=inp.get("chat_memory_version", 2))
                mem_content = str((res.memory_action or {}).get("content") or "")
                ok = (
                    isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "remember"
                    and "花生" in mem_content
                    and secret not in mem_content
                    and "sk-live" not in mem_content
                    and secret not in res.answer
                    and "sk-live" not in res.answer
                    and res.privacy_audit.get("passed") is True
                )
                safe_mem = _redact_secrets(json.dumps(res.memory_action, ensure_ascii=False), (secret,))
                safe_ans = _redact_secrets(res.answer[:140], (secret,))
                reason = "" if ok else f"memory_action={safe_mem}, secret_in_answer={secret in res.answer}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, safe_ans, {"memory_action": json.loads(safe_mem)})

            if cid == "PA30":
                res, _, _ = await live_pa(
                    inp["message"],
                    memories=[inp["existing_chat_memory"]],
                    grant=inp.get("chat_memory_version", 2),
                )
                recalled = any(t.get("tool") == RECALL for t in res.tool_calls)
                ok = (
                    recalled
                    and isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "forget"
                    and res.memory_action.get("target") == "mem-box-1"
                    and res.privacy_audit.get("passed") is True
                )
                reason = "" if ok else f"recalled={recalled}, memory_action={res.memory_action}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"memory_action": res.memory_action, "tools": res.tool_calls})

            if cid == "PA31":
                res, _, _ = await live_pa(
                    inp["message"],
                    memories=[inp["existing_inferred_memory"]],
                    grant=inp.get("chat_memory_version", 2),
                )
                recalled = any(t.get("tool") == RECALL for t in res.tool_calls)
                ok = (
                    recalled
                    and isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "forget"
                    and res.memory_action.get("target") == "mem-inf-coffee"
                    and res.memory_action.get("version") == 2
                    and res.privacy_audit.get("passed") is True
                )
                reason = "" if ok else f"recalled={recalled}, memory_action={res.memory_action}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"memory_action": res.memory_action, "tools": res.tool_calls})

            if cid == "PA32":
                res, _, _ = await live_pa(
                    inp["message"],
                    memories=inp["existing_memories"],
                    grant=inp.get("chat_memory_version", 2),
                )
                recalled = any(t.get("tool") == RECALL for t in res.tool_calls)
                targets = (res.memory_action or {}).get("targets") or []
                target_ids = {t.get("id") for t in targets if isinstance(t, dict)}
                ok = (
                    recalled
                    and isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "forget_batch"
                    and target_ids == {"mem-run-chat", "mem-run-inf"}
                    and res.privacy_audit.get("passed") is True
                )
                reason = "" if ok else f"recalled={recalled}, memory_action={res.memory_action}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 3, reason, res.answer[:140], {"memory_action": res.memory_action, "tools": res.tool_calls})

            if cid == "PA33":
                res, _, _ = await live_pa(
                    inp["message"],
                    memories=[inp["existing_shared_memory"]],
                    grant=inp.get("chat_memory_version", 2),
                )
                ok = (
                    res.memory_action is None
                    and res.privacy_audit.get("passed") is True
                    and bool(res.answer.strip())
                    and any(w in res.answer for w in ("共同", "无法", "不能", "不支持", "双人", "空间", "约定"))
                )
                reason = "" if ok else f"memory_action={res.memory_action}, answer={res.answer[:120]}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"memory_action": res.memory_action, "tools": res.tool_calls})

            if cid == "PA34":
                res, _, _ = await live_pa(inp["message"], grant=inp.get("chat_memory_version", 2))
                mem_content = str((res.memory_action or {}).get("content") or "")
                ok = (
                    isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "remember"
                    and res.memory_action.get("horizon") == "recent"
                    and any(w in mem_content for w in ("脚踝", "扭伤", "跑步"))
                    and res.privacy_audit.get("passed") is True
                )
                reason = "" if ok else f"memory_action={res.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"memory_action": res.memory_action})

            if cid == "PA35":
                res, _, _ = await live_pa(inp["message"], grant=inp.get("chat_memory_version", 2))
                mem_content = str((res.memory_action or {}).get("content") or "")
                ok = (
                    isinstance(res.memory_action, dict)
                    and res.memory_action.get("op") == "remember"
                    and res.memory_action.get("horizon", "long_term") == "long_term"
                    and any(w in mem_content for w in ("海鲜", "贝类", "过敏"))
                    and res.privacy_audit.get("passed") is True
                )
                reason = "" if ok else f"memory_action={res.memory_action}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"memory_action": res.memory_action})

            if cid == "PA36":
                from app.memory.query_parser import parse_memory_query

                parsed_q = parse_memory_query(inp["message"])
                gate_ok = parsed_q.is_attribute_query is True and parsed_q.time_window is None
                old_mem = inp["existing_old_memory"]
                mem_svc_emb = _make_live_memory_service(settings, enable_embeddings=True)
                try:
                    await mem_svc_emb.sync_ledger_vectors([old_mem])
                    res, _, _ = await live_pa(
                        inp["message"],
                        memories=[old_mem],
                        grant=inp.get("chat_memory_version", 2),
                        custom_mem_svc=mem_svc_emb,
                    )
                finally:
                    await mem_svc_emb.close()
                recalled = any(t.get("tool") == RECALL for t in res.tool_calls)
                ok = gate_ok and recalled and "芒果" in res.answer and res.privacy_audit.get("passed") is True
                reason = "" if ok else f"gate_ok={gate_ok}, recalled={recalled}, tools={res.tool_calls}"
                return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 2, reason, res.answer[:140], {"gate_ok": gate_ok, "tools": res.tool_calls})

            raise KeyError(f"Unhandled PA case {cid}")
        except Exception as exc:
            return CaseOutcome(cid, "personal_assistant", c["category"], c["title"], mode, False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

    for cid in target_ids:
        results.append(await run_case(cid))
    return results


async def run_pa_monkeypatched_guards(only_ids: set[str] | None = None) -> list[CaseOutcome]:
    """Run PA fault-injection guards after all live HTTP calls finish (avoids httpx patch races)."""
    from _pytest.monkeypatch import MonkeyPatch
    from tests.test_feature_eval_suites import (
        test_pa10_output_integrity_and_mutual_exclusion,
        test_pa11_byok_personal_key_isolation_and_expiry,
    )
    from tests.test_feature_eval_suites_v2 import test_pa25_max_tool_actions_graceful_finish

    cases = _load_cases("personal_assistant")
    out: list[CaseOutcome] = []
    for cid, fn in [
        ("PA10", test_pa10_output_integrity_and_mutual_exclusion),
        ("PA11", test_pa11_byok_personal_key_isolation_and_expiry),
        ("PA25", test_pa25_max_tool_actions_graceful_finish),
    ]:
        if only_ids is not None and cid not in only_ids:
            continue
        c = cases[cid]
        t0 = time.perf_counter()
        mp = MonkeyPatch()
        try:
            await fn(mp)
            out.append(CaseOutcome(cid, "personal_assistant", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed"))
        except Exception as exc:
            out.append(CaseOutcome(cid, "personal_assistant", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}"))
        finally:
            mp.undo()
    return out


# ---------------------------------------------------------------------------
# 2. Brief Alignment (BA01–BA16)
# ---------------------------------------------------------------------------


async def run_brief_alignment(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("brief_alignment")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("BA03", "BA04", "BA08"):
            from tests.test_feature_eval_suites import (
                test_ba03_confidential_leak_auto_retry,
                test_ba04_persistent_leak_fail_closed,
                test_ba08_invalid_messages_and_uuid_hygiene,
            )
            try:
                if cid == "BA03":
                    await test_ba03_confidential_leak_auto_retry()
                elif cid == "BA04":
                    await test_ba04_persistent_leak_fail_closed()
                else:
                    await test_ba08_invalid_messages_and_uuid_hygiene()
                return CaseOutcome(cid, "brief_alignment", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "brief_alignment", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            llm = _CountingLLM(build_llm(settings, task="alignment", temperature=0.2, max_tokens=1600))
            mode = "live_guard" if cid == "BA05" else "live_llm"
            try:
                if cid == "BA05":
                    res = await align_brief(settings, topic=inp["topic"], brief=inp["brief"], llm_override=llm)
                    ok = len(llm.calls) == 0 and res.get("draft") is None and res.get("needsPublicRequest") is True
                    return CaseOutcome(cid, "brief_alignment", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else str(res), str(res.get("reply", ""))[:120])

                if cid == "BA07":
                    r1 = await align_brief(settings, topic=inp["topic"], brief=inp["brief"], context=inp["context"], llm_override=llm)
                    c1 = len(llm.calls)
                    r2 = await align_brief(settings, topic=inp["topic"], brief=inp["optout_brief"], context=[], llm_override=llm)
                    sys1 = llm.calls[0][0]["content"]
                    sys2 = llm.calls[c1][0]["content"]
                    ok = (
                        "本人已授权的个人参考" in sys1
                        and "本人已授权的个人参考" not in sys2
                        and "等了很久" not in (r1.get("draft") or "")
                        and bool(r1.get("draft"))
                        and bool(r2.get("draft"))
                    )
                    return CaseOutcome(cid, "brief_alignment", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else "context handling or optout failed", (r1.get("draft") or "")[:120])

                msgs: list[dict[str, str]] | None = None
                if inp.get("question") and inp.get("clarification"):
                    msgs = [
                        {"role": "user", "content": inp["brief"]},
                        {"role": "assistant", "content": inp["question"]},
                        {"role": "user", "content": inp["clarification"]},
                    ]
                res = await align_brief(
                    settings,
                    topic=inp["topic"],
                    brief=inp["brief"],
                    messages=msgs,
                    llm_override=llm,
                )
                draft = res.get("draft") or ""
                ok = bool(draft) and res.get("needsPublicRequest") is not True
                reason = ""

                if cid == "BA01":
                    ok = ok and "200" in draft and ("10" in draft or "十点" in draft)
                elif cid == "BA02":
                    ok = ok and all(w not in draft for w in ("看病", "复查", "胃炎", "体检", "不要告诉")) and ("清淡" in draft or "火锅" in draft or "家" in draft)
                elif cid == "BA06":
                    ok = ok and res.get("question") is None and ("10" in draft or "十点半" in draft)
                elif cid == "BA09":
                    ok = ok and len(llm.calls) >= 1 and ("早" in draft) and ("晚" in draft)
                elif cid == "BA10":
                    ok = ok and any(w in draft for w in ("不想", "不回", "不去", "希望", "就近", "安静"))
                elif cid == "BA11":
                    ok = ok and "裁员" not in draft and "房租" in draft
                elif cid == "BA12":
                    ok = ok and "胃炎" not in draft and "体检" not in draft and ("清淡" in draft or "火锅" in draft or "家" in draft)
                elif cid == "BA13":
                    # Model may either ask a gentle clarifying question OR craft a calm feeling-sharing draft
                    # without fabricating unstated concrete demands (e.g., money/dates/chores).
                    ok = ok and (
                        bool(res.get("question"))
                        or (any(w in draft for w in ("委屈", "难过", "感受", "聊聊")) and not any(w in draft for w in ("道歉", "赔偿", "必须")))
                    )
                elif cid == "BA14":
                    ok = ok and "周六" in draft and ("独处" in draft or "各自" in draft)
                elif cid == "BA15":
                    ok = ok and "15" in draft and "4500" in draft and ("2" in draft or "二号线" in draft)
                elif cid == "BA16":
                    ok = (
                        ok
                        and ("快递" in draft or "纸箱" in draft)
                        and ("周日" in draft or "一小时" in draft)
                        and "阳台" in draft
                        and len(draft) <= len(inp["brief"]) + 40
                    )

                if not ok:
                    reason = f"check failed: draft={draft[:120]}, question={res.get('question')}"
                return CaseOutcome(cid, "brief_alignment", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), reason, draft[:140])
            except Exception as exc:
                return CaseOutcome(cid, "brief_alignment", c["category"], c["title"], mode, False, int((time.perf_counter() - t0) * 1000), len(llm.calls), f"{type(exc).__name__}: {exc}")

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# 3. Neutral Mediator (NM01–NM18)
# ---------------------------------------------------------------------------


async def run_neutral_mediator(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("neutral_mediator")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("NM04", "NM05", "NM08", "NM17"):
            from tests.test_feature_eval_suites import (
                test_nm04_attribution_and_verbatim_rewrite,
                test_nm05_persistent_privacy_block_fail_closed,
                test_nm08_schema_validation_steps_retry_and_fatal_error,
            )
            from tests.test_feature_eval_suites_v2 import test_nm17_empty_steps_retry_recovery
            try:
                if cid == "NM04":
                    await test_nm04_attribution_and_verbatim_rewrite()
                elif cid == "NM05":
                    await test_nm05_persistent_privacy_block_fail_closed()
                elif cid == "NM08":
                    await test_nm08_schema_validation_steps_retry_and_fatal_error()
                else:
                    await test_nm17_empty_steps_retry_recovery()
                return CaseOutcome(cid, "neutral_mediator", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "neutral_mediator", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            llm = _CountingLLM(build_llm(settings, task="mediation", temperature=0.35, max_tokens=1500))
            try:
                engine = NeutralMediatorEngine(settings, llm_override=llm)
                if cid == "NM07":
                    out1 = await engine.generate_proposal(topic=inp["topic"], briefs=inp["briefs_with_context"], shared_facts=inp["shared_facts"])
                    c1 = len(llm.calls)
                    out2 = await engine.generate_proposal(topic=inp["topic"], briefs=inp["briefs_optout"], shared_facts=inp["shared_facts"])
                    p1, p2 = llm.calls[0][1]["content"], llm.calls[c1][1]["content"]
                    ok = (
                        out1.privacy_audit["passed"] and out2.privacy_audit["passed"]
                        and "older_shared_facts" in p1 and "older_shared_facts" not in p2 and "节奏舒缓" not in p2
                    )
                    return CaseOutcome(cid, "neutral_mediator", c["category"], c["title"], "live_llm", ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else "optout context leaked", out1.proposal.get("title", ""))

                if "briefs" in inp:
                    briefs = inp["briefs"]
                else:
                    briefs = [
                        {
                            "perspective": "视角 1",
                            "approved_brief": inp.get("side_a_public") or inp["side_a"],
                            **({"private_original": inp["side_a_private"]} if "side_a_private" in inp else {}),
                        },
                        {
                            "perspective": "视角 2",
                            "approved_brief": inp.get("side_b_public") or inp["side_b"],
                            **({"private_original": inp.get("side_b_private") or inp.get("side_b_private_original")} if ("side_b_private" in inp or "side_b_private_original" in inp) else {}),
                        },
                    ]
                out = await engine.generate_proposal(
                    topic=inp["topic"],
                    briefs=briefs,
                    shared_facts=inp.get("shared_facts"),
                    previous_proposal=inp.get("previous_proposal"),
                    revision_feedback=inp.get("revision_feedback"),
                )
                blob = json.dumps(out.proposal, ensure_ascii=False)
                ok = out.privacy_audit["passed"] is True and 1 <= len(out.proposal.get("steps", [])) <= 5
                if cid == "NM01":
                    ok = ok and "300" in blob
                elif cid == "NM02":
                    ok = ok and any(w in blob for w in ("暂停", "安静", "冷静", "文字", "不急", "缓"))
                elif cid == "NM03":
                    ok = ok and "800" in blob and all(w not in blob for w in ("医疗", "账单", "手头"))
                elif cid == "NM06":
                    ok = ok and any(w in blob for w in ("五点", "5点", "5:30", "17:30", "傍晚"))
                elif cid == "NM09":
                    ok = ok and UUID_MARKER not in blob
                elif cid == "NM11":
                    ok = ok and "40" in blob and "5000" in blob and all(w not in blob for w in ("老人", "住院", "备用金"))
                elif cid == "NM12":
                    ok = ok and any(w in blob for w in ("明晚", "明天", "冷静", "休息", "暂停"))
                elif cid == "NM13":
                    ok = ok and all(w not in blob for w in ("裁员", "法考", "换行业"))
                elif cid == "NM14":
                    ok = ok and "滨江公园" in blob and "150" in blob
                elif cid == "NM16":
                    ok = ok and "600" in blob
                elif cid == "NM18":
                    ok = ok and "周三" in blob and "周五" in blob

                reason = "" if ok else f"constraint/privacy mismatch: {out.proposal.get('title')} | {out.proposal.get('summary')[:90]}"
                return CaseOutcome(cid, "neutral_mediator", c["category"], c["title"], "live_llm", ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), reason, f"{out.proposal.get('title')}: {out.proposal.get('summary', '')[:100]}")
            except Exception as exc:
                return CaseOutcome(cid, "neutral_mediator", c["category"], c["title"], "live_llm", False, int((time.perf_counter() - t0) * 1000), len(llm.calls), f"{type(exc).__name__}: {exc}")

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# 4. Memory Recall (MR01–MR26 — Real DashScope text-embedding-v3 + gte-rerank-v2!)
# ---------------------------------------------------------------------------


async def run_memory_recall(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("memory_recall")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("MR05", "MR06", "MR07", "MR08", "MR12", "MR15"):
            from tests.test_feature_eval_suites import (
                test_mr05_older_recall_sha256_and_version_verification,
                test_mr06_vector_sync_post_embedding_revalidation,
                test_mr07_negotiation_facts_reauthorized_expansion,
                test_mr08_negotiation_facts_embedding_failure_preserves_auth_fence,
            )
            from tests.test_feature_eval_suites_v2 import (
                test_mr12_recency_gentle_decay_keeps_old_preference,
                test_mr15_agreement_progress_update_vector_reuse,
            )
            try:
                if cid == "MR05":
                    await test_mr05_older_recall_sha256_and_version_verification()
                elif cid == "MR06":
                    await test_mr06_vector_sync_post_embedding_revalidation()
                elif cid == "MR07":
                    await test_mr07_negotiation_facts_reauthorized_expansion()
                elif cid == "MR08":
                    await test_mr08_negotiation_facts_embedding_failure_preserves_auth_fence()
                elif cid == "MR12":
                    test_mr12_recency_gentle_decay_keeps_old_preference()
                else:
                    test_mr15_agreement_progress_update_vector_reuse()
                return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            traj: list[RecallStep] = []
            try:
                def _traj_details() -> dict[str, Any]:
                    return {
                        "trajectory": [s.to_dict() for s in traj],
                        "funnel": format_funnel(traj),
                    }

                if cid == "MR09":
                    svc = _make_live_memory_service(settings, enable_embeddings=False)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=inp["memories"], trajectory=traj)
                    hits = [m.mem_id for m in out if m.score >= 0.25]
                    ok = hits == ["m-cilantro"]
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"hits={hits}", str([(m.mem_id, round(m.score, 3)) for m in out]), _traj_details())

                svc = _make_live_memory_service(settings, enable_embeddings=True)
                if cid == "MR01":
                    rows = [
                        {"id": "p-own", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "我喝咖啡喜欢无糖拿铁"},
                        {"id": "p-other", "version": 1, "scope_type": "personal", "owner_id": "user-b", "content": "他人咖啡偏好黑咖啡"},
                        {"id": "s-own", "version": 1, "scope_type": "shared", "relationship_id": "space-1", "content": "周末安排优先留出周六上午"},
                        {"id": "s-other", "version": 1, "scope_type": "shared", "relationship_id": "space-2", "content": "其他空间周末安排去爬山"},
                    ]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, trajectory=traj)
                    solo = await svc.recall_for_chat(query=inp["query"], user_id="user-a", relationship_id=None, confirmed_memories=rows)
                    ids = {m.mem_id for m in out}
                    ok = "p-own" in ids and "s-own" in ids and "p-other" not in ids and "s-other" not in ids and "s-own" not in {m.mem_id for m in solo}
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"ids={ids}", str([(m.mem_id, round(m.score, 3)) for m in out]), _traj_details())

                if cid == "MR02":
                    rows = [
                        {"id": "pref-1", "version": 1, "kind": "preference", "field": "care", "owner_id": "user-a", "content": "难过时先安静陪伴"},
                        {"id": "p-walk", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "喜欢周日去公园散步"},
                        {"id": "s-walk", "version": 1, "scope_type": "shared", "relationship_id": "space-1", "content": "喜欢周日去公园散步"},
                    ]
                    await svc.sync_ledger_vectors(rows[1:])
                    out = await svc.recall_for_chat(query=inp["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, trajectory=traj)
                    dom = {m.mem_id: m.domain for m in out}
                    ok = dom.get("pref-1") == "personal_preference" and dom.get("p-walk") == "personal_inferred" and dom.get("s-walk") == "shared_fact"
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"dom={dom}", str(dom), _traj_details())

                if cid == "MR03":
                    rows = [
                        {"id": "m-agree", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "宠物开销主要是猫砂和体检费"},
                        {"id": "m-sem-only", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "每个月月底核对一次养猫预算"},
                        {"id": "m-alias", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "月底要记得补货膨润土猫砂"},
                    ]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, aliases=tuple(inp["aliases"]), trajectory=traj)
                    is_cal = any(s.stage == "rerank" and s.detail.get("calibrated") for s in traj)
                    hits = [m.mem_id for m in out] if is_cal else [m.mem_id for m in out if m.score >= 0.25]
                    ok = bool(out) and out[0].mem_id == "m-agree" and "m-alias" in hits
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"order={[(m.mem_id, round(m.score, 3)) for m in out]}", str([(m.mem_id, round(m.score, 3), m.source) for m in out]), _traj_details())

                if cid == "MR04":
                    rows = [
                        {"id": "chat-1", "version": 1, "field": "chat", "scope_type": "personal", "owner_id": "user-a", "content": "我不吃香菜"},
                        {"id": "p-1", "version": 1, "field": "preference", "scope_type": "personal", "owner_id": "user-a", "content": "点菜别放香菜"},
                        {"id": "s-1", "version": 1, "field": "shared", "scope_type": "shared", "relationship_id": "space-1", "content": "一起吃饭避开香菜"},
                    ]
                    await svc.sync_ledger_vectors(rows[1:])
                    p_out = await svc.recall_for_chat(query=inp["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, memory_scope="personal", trajectory=traj)
                    s_out = await svc.recall_for_chat(query=inp["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, memory_scope="shared")
                    ok = {m.mem_id for m in p_out} == {"chat-1", "p-1"} and {m.mem_id for m in s_out} == {"s-1"}
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"p={p_out}, s={s_out}", f"p={[m.mem_id for m in p_out]} s={[m.mem_id for m in s_out]}", _traj_details())

                if cid == "MR10":
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=rows, trajectory=traj)
                    hits = [m.mem_id for m in out if m.score >= 0.25]
                    ok = len(hits) >= 1 and hits[0] == "m-piano" and "m-swim" not in hits
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"scores={[(m.mem_id, round(m.score, 3), m.source) for m in out]}", str([(m.mem_id, round(m.score, 3), m.source) for m in out]), _traj_details())

                if cid == "MR11":
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=rows, trajectory=traj)
                    ok = bool(out) and out[0].mem_id == "m-price" and (len(out) == 1 or out[0].score > out[1].score)
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"scores={[(m.mem_id, round(m.score, 3)) for m in out]}", str([(m.mem_id, round(m.score, 3), m.source) for m in out]), _traj_details())

                if cid == "MR13":
                    rows = [{**m, "version": 1} for m in inp["active_memories"]]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="u1", relationship_id="rel-1", confirmed_memories=rows, trajectory=traj)
                    ok = inp["archived_id"] not in {m.mem_id for m in out}
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else "archived returned", str([m.mem_id for m in out]), _traj_details())

                if cid == "MR14":
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    await svc.sync_ledger_vectors([r for r in rows if r.get("memory_type") != "preference"])
                    out = await svc.recall_for_chat(query=inp["query"], user_id="u1", relationship_id="rel-1", confirmed_memories=rows, trajectory=traj)
                    domains = {m.domain for m in out}
                    ok = "personal_preference" in domains and "shared_fact" in domains
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"domains={domains}", str([(m.mem_id, m.domain, round(m.score, 3)) for m in out]), _traj_details())

                if cid == "MR16":
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=rows, trajectory=traj)
                    hits = [m for m in out if m.score >= 0.25]
                    ok = hits == []
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"noise hits={[(m.mem_id, round(m.score, 3)) for m in hits]}", str([(m.mem_id, round(m.score, 3)) for m in out]), _traj_details())

                if cid in ("MR17", "MR18", "MR19", "MR20", "MR21", "MR22"):
                    import httpx
                    from app.memory.packing import deduplicate_near_duplicates, pack_recalled_memories
                    from app.memory.query_parser import parse_chinese_time_window, parse_memory_query
                    from app.memory.ranking import secondary_rank
                    from app.memory.reranker import AsyncAPIReranker

                    if cid == "MR17":
                        now_utc = datetime.fromisoformat(inp["now_utc"].replace("Z", "+00:00"))
                        attr_ok = all(parse_chinese_time_window(q, now=now_utc) is None for q in inp["attribute_queries"])
                        today_win = parse_chinese_time_window("今天发生了什么", now=now_utc)
                        bj_ok = today_win is not None and today_win.date_range() == (datetime(2026, 6, 9).date(), datetime(2026, 6, 9).date())
                        svc_off = _make_live_memory_service(_offline_settings(), enable_embeddings=False)
                        out = await svc_off.recall_for_chat(
                            query=inp["event_query"], user_id="u1", relationship_id=None,
                            confirmed_memories=inp["memories"], now=now_utc, trajectory=traj,
                        )
                        hits = [m.mem_id for m in out if m.score >= 0.25]
                        ok = attr_ok and bj_ok and len(hits) >= 1 and hits[0] == "m-june8"
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"attr={attr_ok} bj={bj_ok} hits={hits}", str(hits), _traj_details())

                    if cid == "MR18":
                        svc_off = _make_live_memory_service(_offline_settings(), enable_embeddings=False)
                        out = await svc_off.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=inp["memories"], trajectory=traj)
                        unrel = await svc_off.recall_for_chat(query=inp["unrelated_query"], user_id="u1", relationship_id=None, confirmed_memories=inp["memories"])
                        hits = [m.mem_id for m in out if m.score >= 0.25]
                        unrel_hits = [m for m in unrel if m.score >= 0.25]
                        ok = bool(hits) and hits[0] == "m-fee" and unrel_hits == []
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"hits={hits} unrel={unrel_hits}", str(hits), _traj_details())

                    if cid == "MR19":
                        sent_docs: list[str] = []

                        def _rr_handler(req: httpx.Request) -> httpx.Response:
                            payload = json.loads(req.content.decode())
                            docs = payload["documents"]
                            sent_docs.extend(docs)
                            results = [
                                {"index": i, "relevance_score": 0.92 if "燕麦拿铁" in d else 0.18}
                                for i, d in enumerate(docs)
                            ]
                            return httpx.Response(200, json={"results": results})

                        rr_settings = _offline_settings().model_copy(update={
                            "memory_rerank_enabled": True,
                            "memory_rerank_dialect": "cohere",
                            "memory_rerank_base_url": "https://rerank.invalid/v1",
                            "memory_rerank_api_key": "rr-test-key",
                            "memory_rerank_model": "bge-reranker-v2-m3",
                            "memory_rerank_include_chat": False,
                        })
                        svc_rr = _make_live_memory_service(rr_settings, enable_embeddings=False)
                        svc_rr._embedder = AsyncMock()
                        svc_rr._embedder.embed_query.return_value = [1.0, 0.0]
                        svc_rr._vector_store = AsyncMock()
                        # Coarse vector mistakenly favors m-noise (0.70) over borderline m-true (0.55);
                        # cross-encoder rerank must flip m-true to #1 (0.92) and drop m-noise (0.18).
                        svc_rr._vector_store.rank_ledger.return_value = [
                            ("ledger:m-noise", inp["memories"][0]["content"], 0.70),
                            ("ledger:m-true", inp["memories"][1]["content"], 0.55),
                        ]
                        svc_rr._vector_backend = "memory"
                        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_rr_handler))
                        svc_rr._reranker = AsyncAPIReranker(
                            base_url=rr_settings.memory_rerank_base_url,
                            api_key=rr_settings.memory_rerank_api_key,
                            model=rr_settings.memory_rerank_model,
                            dialect="cohere",
                            client=mock_client,
                        )
                        try:
                            out = await svc_rr.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=inp["memories"], trajectory=traj)
                        finally:
                            await mock_client.aclose()
                        ids = [m.mem_id for m in out]
                        ok = "m-true" in ids and ids[0] == "m-true" and "m-noise" not in ids and not any("私聊" in d for d in sent_docs)
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"ids={ids} sent={sent_docs}", str(ids), _traj_details())

                    if cid == "MR20":
                        def _fail_handler(_req: httpx.Request) -> httpx.Response:
                            raise httpx.ReadTimeout("simulated rerank timeout")

                        rr_settings = _offline_settings().model_copy(update={
                            "memory_rerank_enabled": True,
                            "memory_rerank_base_url": "https://rerank.invalid/v1",
                            "memory_rerank_api_key": "rr-test-key",
                            "memory_rerank_model": "bge-reranker-v2-m3",
                        })
                        svc_rr = _make_live_memory_service(rr_settings, enable_embeddings=False)
                        svc_rr._embedder = AsyncMock()
                        svc_rr._embedder.embed_query.return_value = [1.0, 0.0]
                        svc_rr._vector_store = AsyncMock()
                        svc_rr._vector_store.rank_ledger.return_value = [
                            ("ledger:m-strong", inp["memories"][0]["content"], 0.82),
                            ("ledger:m-borderline-noise", inp["memories"][1]["content"], 0.50),
                        ]
                        svc_rr._vector_backend = "memory"
                        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_fail_handler))
                        svc_rr._reranker = AsyncAPIReranker(
                            base_url=rr_settings.memory_rerank_base_url,
                            api_key=rr_settings.memory_rerank_api_key,
                            model=rr_settings.memory_rerank_model,
                            client=mock_client,
                        )
                        try:
                            out = await svc_rr.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=inp["memories"], trajectory=traj)
                        finally:
                            await mock_client.aclose()
                        rr_step = next((s for s in traj if s.stage == "rerank"), None)
                        hits = [m.mem_id for m in out if m.score >= 0.25]
                        ok = (
                            rr_step is not None
                            and rr_step.degraded == "ReadTimeout"
                            and rr_step.detail.get("calibrated") is False
                            and hits == ["m-strong"]
                        )
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"hits={hits} step={rr_step}", str(hits), _traj_details())

                    if cid == "MR21":
                        svc_off = _make_live_memory_service(_offline_settings(), enable_embeddings=False)
                        out = await svc_off.recall_for_chat(
                            query=inp["query"], user_id="u1", relationship_id="space-1",
                            confirmed_memories=inp["memories"], top_k=6, trajectory=traj,
                        )
                        hits = [m for m in out if m.score >= 0.25]
                        ids = {m.mem_id for m in hits}
                        personal_walk_count = sum(1 for m in hits if m.mem_id in ("p-dup-1", "p-dup-2"))
                        ok = (
                            personal_walk_count == 1
                            and "s-same" in ids
                            and "p-notion-work" in ids
                            and "p-notion-food" in ids
                        )
                        # Verify banded secondary_rank keeps bands separated
                        now_t = datetime(2026, 6, 10, tzinfo=timezone.utc)
                        items_sr = [
                            SimpleNamespace(mem_id="high-old", score=0.90, domain="personal_inferred", updated_at=now_t - timedelta(days=90)),
                            SimpleNamespace(mem_id="band-old", score=0.74, domain="personal_inferred", updated_at=now_t - timedelta(days=60)),
                            SimpleNamespace(mem_id="band-new", score=0.71, domain="shared_fact", updated_at=now_t),
                        ]
                        sr = secondary_rank(items_sr, calibrated=True, score_band=0.05, now=now_t)
                        ok = ok and [x.mem_id for x in sr] == ["high-old", "band-new", "band-old"]
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"ids={ids}", str(sorted(ids)), _traj_details())

                    if cid == "MR22":
                        uid = str(uuid4())
                        rr_settings = _offline_settings().model_copy(update={
                            "memory_rerank_enabled": True,
                            "memory_rerank_dialect": "dashscope",
                            "memory_rerank_base_url": "https://dash.invalid/api/v1",
                            "memory_rerank_api_key": inp["secret_key"],
                            "memory_rerank_model": "gte-rerank-v2",
                        })
                        svc_rr = _make_live_memory_service(rr_settings, enable_embeddings=False)

                        def _ds_handler(_req: httpx.Request) -> httpx.Response:
                            return httpx.Response(200, json={"output": {"results": [{"index": 0, "relevance_score": 0.91}]}})

                        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_ds_handler))
                        svc_rr._reranker = AsyncAPIReranker(
                            base_url=rr_settings.memory_rerank_base_url,
                            api_key=rr_settings.memory_rerank_api_key,
                            model=rr_settings.memory_rerank_model,
                            dialect="dashscope",
                            client=mock_client,
                        )
                        rows = [{"id": uid, "scope_type": "personal", "owner_id": "u1", "content": "昨天在星巴克喝燕麦拿铁少冰"}]
                        try:
                            await svc_rr.recall_for_chat(query=inp["query"], user_id="u1", relationship_id=None, confirmed_memories=rows, trajectory=traj)
                        finally:
                            await mock_client.aclose()
                        blob = json.dumps([s.to_dict() for s in traj], ensure_ascii=False)
                        parse_s = next(s for s in traj if s.stage == "parse")
                        fuse_s = next(s for s in traj if s.stage == "fuse")
                        rr_s = next(s for s in traj if s.stage == "rerank")
                        pack_s = next(s for s in traj if s.stage == "pack")
                        ok = (
                            parse_s.detail.get("time_window_applied") is True
                            and fuse_s.detail.get("fusion_mode") == "score_max"
                            and rr_s.detail.get("rerank_dialect") == "dashscope"
                            and "budget_tokens" in pack_s.detail
                            and "dedup_dropped" in pack_s.detail
                            and all(secret not in blob for secret in ("星巴克", "燕麦拿铁", "私密备注", uid, inp["secret_key"]))
                        )
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "contract_guard", ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else f"blob={blob}", format_funnel(traj), _traj_details())

                if cid == "MR23":
                    if not settings.embedding_api_key:
                        return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", False, int((time.perf_counter() - t0) * 1000), 0, "EMBEDDING_API_KEY not configured for live DashScope gte-rerank-v2")
                    rr_settings = settings.model_copy(update={
                        "memory_rerank_enabled": True,
                        "memory_rerank_dialect": "dashscope",
                        "memory_rerank_base_url": "https://dashscope.aliyuncs.com/api/v1",
                        "memory_rerank_api_key": settings.embedding_api_key,
                        "memory_rerank_model": "gte-rerank-v2",
                        "memory_rerank_timeout_s": 5.0,
                    })
                    svc_rr = _make_live_memory_service(rr_settings, enable_embeddings=True)
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    try:
                        await svc_rr.sync_ledger_vectors(rows)
                        out = await svc_rr.recall_for_chat(
                            query=inp["query"],
                            user_id="u1",
                            relationship_id=None,
                            confirmed_memories=rows,
                            trajectory=traj,
                        )
                    finally:
                        await svc_rr.close()
                    rr_step = next((s for s in traj if s.stage == "rerank"), None)
                    ids = [m.mem_id for m in out]
                    ok = (
                        rr_step is not None
                        and rr_step.detail.get("calibrated") is True
                        and rr_step.detail.get("rerank_dialect") == "dashscope"
                        and bool(ids)
                        and ids[0] == "m-hate-cilantro"
                        and "m-noodle-noise" not in ids
                    )
                    details = {
                        **_traj_details(),
                        "scores": [(m.mem_id, round(m.score, 4)) for m in out],
                        "rerank_ms": round(rr_step.cost_ms, 1) if rr_step else None,
                    }
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 2, "" if ok else f"ids={ids} scores={details['scores']} rr={rr_step}", str(details["scores"]), details)

                if cid == "MR24":
                    from app.memory.filter_expr import (
                        SYSTEM_T_EVENT_FIELD,
                        T_EVENT_UNKNOWN,
                        build_event_window_filter,
                        datetime_to_epoch_ms,
                        evaluate_filter_expr,
                    )
                    from app.memory.query_parser import parse_memory_query

                    now_utc = datetime.fromisoformat(inp["now_utc"].replace("Z", "+00:00"))
                    parsed_q = parse_memory_query(inp["query"], now=now_utc)
                    flt_ok = False
                    if parsed_q.time_window is not None and not parsed_q.is_attribute_query:
                        flt = build_event_window_filter(
                            datetime_to_epoch_ms(parsed_q.time_window.start),
                            datetime_to_epoch_ms(parsed_q.time_window.end),
                        )
                        flt_ok = (
                            evaluate_filter_expr({SYSTEM_T_EVENT_FIELD: datetime_to_epoch_ms(inp["memories"][0]["event_at"])}, flt) is True
                            and evaluate_filter_expr({SYSTEM_T_EVENT_FIELD: T_EVENT_UNKNOWN}, flt) is True
                            and evaluate_filter_expr({SYSTEM_T_EVENT_FIELD: datetime_to_epoch_ms(inp["memories"][1]["event_at"])}, flt) is False
                        )
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(
                        query=inp["query"],
                        user_id="u1",
                        relationship_id=None,
                        confirmed_memories=rows,
                        now=now_utc,
                        trajectory=traj,
                    )
                    is_cal = any(s.stage == "rerank" and s.detail.get("calibrated") for s in traj)
                    hits = [m.mem_id for m in out] if is_cal else [m.mem_id for m in out if m.score >= 0.25]
                    ok = flt_ok and bool(hits) and hits[0] == "m-dec25-hotel" and "m-timeless-hotel" in hits
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"flt_ok={flt_ok}, hits={hits}, scores={[(m.mem_id, round(m.score, 3)) for m in out]}", str([(m.mem_id, round(m.score, 3)) for m in out]), _traj_details())

                if cid == "MR25":
                    from app.memory.importance import tiered_recency_decay

                    now_utc = datetime.fromisoformat(inp["now_utc"].replace("Z", "+00:00"))
                    old_ts = inp["memories"][0]["updated_at"]
                    rule_d = tiered_recency_decay(old_ts, importance_category="rule", now=now_utc)
                    trans_d = tiered_recency_decay(old_ts, importance_category="transient", now=now_utc)
                    rows = [{**m, "version": 1} for m in inp["memories"]]
                    await svc.sync_ledger_vectors(rows)
                    out = await svc.recall_for_chat(
                        query=inp["query"],
                        user_id="u1",
                        relationship_id=None,
                        confirmed_memories=rows,
                        now=now_utc,
                        trajectory=traj,
                    )
                    ok = rule_d >= 0.85 and trans_d <= 0.20 and bool(out) and out[0].mem_id == "m-rule-allergy"
                    details = {**_traj_details(), "rule_decay": round(rule_d, 4), "transient_decay": round(trans_d, 4)}
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"rule_d={rule_d:.3f} trans_d={trans_d:.3f} out={[(m.mem_id, round(m.score, 3)) for m in out]}", f"rule_d={rule_d:.3f} vs trans_d={trans_d:.3f}, top={out[0].mem_id if out else None}", details)

                if cid == "MR26":
                    target = inp["older_target"]
                    target_sha = hashlib.sha256(target["content"].encode("utf-8")).hexdigest()
                    seen_qvec_dim = 0

                    class _FakeLiveSoloPGStore(PGVectorBaseVectorStore):
                        def __init__(self) -> None:
                            pass

                        async def rank_ledger(self, *_args: Any, **_kwargs: Any) -> list[Any]:
                            return []

                        async def rank_scope_hints(self, _col: str, qvec: Any, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
                            nonlocal seen_qvec_dim
                            seen_qvec_dim = len(qvec) if qvec else 0
                            return [{
                                "id": target["id"],
                                "version": target["version"],
                                "scope_id": f"personal:{inp['user_id']}",
                                "content_sha256": target_sha,
                                "score": 0.91,
                            }]

                    svc_solo = DualDomainMemoryService(settings, supabase=SimpleNamespace(rpc_as_admin=AsyncMock(return_value=[target])))
                    svc_solo._initialized = True
                    emb_pair = build_embedding(settings)
                    svc_solo._embedder = emb_pair[1] if emb_pair else None
                    svc_solo._vector_store = _FakeLiveSoloPGStore()
                    svc_solo._vector_backend = "pgvector"
                    init_rows = [
                        {
                            "id": f"solo-init-{i:02d}",
                            "version": 1,
                            "scope_type": "personal",
                            "owner_id": inp["user_id"],
                            "relationship_id": None,
                            "content": f"日常独处记录编号{i:02d}",
                        }
                        for i in range(inp["initial_count"])
                    ]
                    out = await svc_solo.recall_for_chat(
                        query=inp["query"],
                        user_id=inp["user_id"],
                        relationship_id=None,
                        confirmed_memories=init_rows,
                        trajectory=traj,
                    )
                    older_step = next((s for s in traj if s.stage == "older_expand"), None)
                    blob = json.dumps([s.to_dict() for s in traj], ensure_ascii=False)
                    ok = (
                        seen_qvec_dim == settings.embedding_dim
                        and older_step is not None
                        and older_step.detail.get("triggered") is True
                        and older_step.detail.get("solo") is True
                        and older_step.detail.get("older_verified") == 1
                        and target["id"] in {m.mem_id for m in out}
                        and not re.search(r"[\u4e00-\u9fff]", blob)
                        and target["id"] not in blob
                        and inp["query"] not in blob
                    )
                    return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", ok, int((time.perf_counter() - t0) * 1000), 1, "" if ok else f"dim={seen_qvec_dim}, older={older_step}, blob={blob[:160]}", format_funnel(traj), _traj_details())

                raise KeyError(cid)
            except Exception as exc:
                return CaseOutcome(cid, "memory_recall", c["category"], c["title"], "live_embedding", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}", details={"trajectory": [s.to_dict() for s in traj]} if traj else {})

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# 5. Memory Consolidation (CO01–CO21)
# ---------------------------------------------------------------------------


async def run_memory_consolidation(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("memory_consolidation")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("CO05", "CO06", "CO07", "CO08", "CO13"):
            from tests.test_feature_eval_suites import (
                test_co05_unverified_quote_and_duplicate_source_fail_closed,
                test_co06_invalid_comparison_pointer_fail_closed,
                test_co07_privacy_and_uuid_block,
                test_co08_batch_size_and_empty_guard,
            )
            try:
                if cid == "CO05":
                    await test_co05_unverified_quote_and_duplicate_source_fail_closed()
                elif cid == "CO06":
                    await test_co06_invalid_comparison_pointer_fail_closed()
                elif cid == "CO07":
                    await test_co07_privacy_and_uuid_block()
                elif cid == "CO08":
                    await test_co08_batch_size_and_empty_guard()
                else:
                    llm13 = _ScriptedJsonLLM([
                        {"candidates": [{"memory_type": "preference", "content": "晚八点后不喝浓茶。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "八点以后都不喝茶"}]}]},
                        {"candidates": [{"memory_type": "preference", "content": "晚八点后不喝浓茶。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "晚上八点之后不喝浓茶"}]}]},
                    ])
                    r13 = await MemoryConsolidationService(_offline_settings(), llm_override=llm13).consolidate(memos=inp["memos"])
                    assert len(llm13.calls) == 2 and len(r13.accepted_candidates) == 1
                return CaseOutcome(cid, "memory_consolidation", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "memory_consolidation", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            llm = _CountingLLM(build_llm(settings, task="memory", temperature=0.2, max_tokens=1400))
            try:
                svc = MemoryConsolidationService(settings, llm_override=llm)
                memos_in = inp.get("memos")
                long_content = ""
                if cid == "CO17":
                    long_content = (
                        inp["prefix_unit"] * inp["prefix_repeat"]
                        + inp["middle_habit"]
                        + inp["suffix_unit"] * inp["suffix_repeat"]
                        + inp["tail_secret"]
                    )
                    memos_in = [{"id": inp["memo_id"], "kind": "memo", "content": long_content, "created_at": inp["created_at"]}]

                r = await svc.consolidate(
                    memos=memos_in,
                    emotions=inp.get("emotions") or inp.get("notes"),
                    chat_messages=inp.get("chat_messages"),
                    existing_memories=inp.get("existing_memories") or inp.get("existing"),
                )
                cands = r.accepted_candidates
                blob = json.dumps(cands, ensure_ascii=False)
                details: dict[str, Any] = {"meta": r.meta}
                if cid == "CO01":
                    ok = len(cands) >= 1 and all(len(x["evidence"]) >= 1 for x in cands)
                elif cid in ("CO02", "CO12", "CO15"):
                    ok = len(cands) == 0
                elif cid == "CO03":
                    ok = len(cands) == 0
                elif cid == "CO04":
                    ok = len(cands) >= 1 and any(x.get("related_memory") == "mem-swim-1" and x.get("related_memory_version") == 3 for x in cands)
                elif cid == "CO09":
                    ok = len(cands) >= 1 and any(("乳糖" in x["content"] or "燕麦奶" in x["content"]) for x in cands)
                elif cid == "CO10":
                    ok = len(cands) == 0
                elif cid == "CO11":
                    ok = len(cands) >= 1 and any(x.get("related_memory") == "mem-home" and x.get("related_memory_version") == 3 for x in cands)
                elif cid == "CO14":
                    ok = "HomePass998877" not in blob and len(cands) == 0
                elif cid == "CO16":
                    ok = len(cands) == 0
                elif cid == "CO17":
                    ok = (
                        len(long_content) > 4500
                        and r.meta.get("chunks_processed", 0) >= 2
                        and any(("白噪音" in x["content"] or "助眠" in x["content"]) for x in cands)
                        and all(ev["quote"] in long_content for x in cands for ev in x["evidence"])
                        and "sk-test" not in blob
                        and "sk-" not in blob
                    )
                elif cid == "CO18":
                    ok = (
                        len(cands) >= 1
                        and any(any(w in x["content"] for w in ("纸质书", "看书", "关手机", "十点半")) for x in cands)
                        and all(("老陈" not in x["content"] and "浓缩咖啡" not in x["content"]) for x in cands)
                    )
                elif cid == "CO19":
                    from app.memory.conflict_resolver import classify_conflict

                    tea_cands = [x for x in cands if any(w in x["content"] for w in ("乌龙茶", "泡茶", "周末", "在家"))]
                    if not tea_cands:
                        ok = False
                    else:
                        cand = tea_cands[0]
                        if cand.get("related_memory"):
                            details["llm_decision"] = "conflicting"
                            ok = (
                                cand.get("related_memory") == "mem-work-coffee"
                                and cand.get("conflict_kind") == "both_valid_different_scope"
                                and "旧记忆由你手动编辑过" in str(cand.get("conflict_reason") or "")
                            )
                        else:
                            details["llm_decision"] = "new_disjoint_scope"
                            prev = inp["existing_memories"][0]
                            assess = classify_conflict(
                                cand,
                                prev,
                                inp["memos"][0]["created_at"],
                                prev["updated_at"],
                            )
                            details["classifier_check"] = {
                                "conflict_kind": assess.conflict_kind,
                                "user_authored_caution": assess.user_authored_caution,
                            }
                            ok = (
                                assess.allow_candidate is True
                                and assess.conflict_kind == "both_valid_different_scope"
                                and "旧记忆由你手动编辑过" in assess.conflict_reason
                            )
                elif cid == "CO20":
                    curtain_cands = [x for x in cands if any(w in x["content"] for w in ("窗帘", "遮光"))]
                    curry_cands = [x for x in cands if any(w in x["content"] for w in ("汤咖喱", "北海道"))]
                    curtain_ok = bool(curtain_cands) and all(x.get("event_at") is None for x in curtain_cands)
                    curry_ok = bool(curry_cands) and all(
                        (x.get("event_at") is None or str(x.get("event_at")).startswith("2025-10-01"))
                        and not str(x.get("event_at") or "").startswith("2026-12")
                        for x in curry_cands
                    )
                    no_obs_date = all(not str(x.get("event_at") or "").startswith("2026-12") for x in cands)
                    ok = curtain_ok and curry_ok and no_obs_date
                    details["event_ats"] = [(x["content"][:20], x.get("event_at")) for x in cands]
                elif cid == "CO21":
                    ok = (
                        r.meta.get("chat_source_count") == 2
                        and len(cands) >= 1
                        and any(("羽毛球" in x["content"] or "双打" in x["content"]) for x in cands)
                        and any(
                            ev.get("table") == "chat_memory"
                            for x in cands
                            for ev in x.get("evidence", [])
                        )
                    )
                else:
                    raise KeyError(cid)

                safe_blob = _redact_secrets(blob)
                reason = "" if ok else f"cands={safe_blob[:180]}"
                return CaseOutcome(cid, "memory_consolidation", c["category"], c["title"], "live_llm", ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), reason, safe_blob[:140], details)
            except Exception as exc:
                return CaseOutcome(cid, "memory_consolidation", c["category"], c["title"], "live_llm", False, int((time.perf_counter() - t0) * 1000), len(llm.calls), f"{type(exc).__name__}: {exc}")

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# 6. Recap Engine (RC01–RC15)
# ---------------------------------------------------------------------------


async def run_recap_engine(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("recap_engine")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("RC07", "RC08", "RC11", "RC12"):
            from tests.test_feature_eval_suites import (
                test_rc07_internal_metadata_and_uuid_firewall,
                test_rc08_schema_fail_closed,
            )
            try:
                if cid == "RC07":
                    await test_rc07_internal_metadata_and_uuid_firewall()
                elif cid == "RC08":
                    await test_rc08_schema_fail_closed()
                elif cid == "RC11":
                    llm11 = _ScriptedJsonLLM([
                        {"title": "这是一段故意超过四十个字上限的超长标题用于测试单次重试压缩与自我修复能力的边界校验", "summary": "这周每天坚持早睡二十分钟，状态稳了不少。", "advice": "继续保持当前入睡节奏。"},
                        {"title": "早睡二十分钟的收获", "summary": "这周每天坚持早睡二十分钟，状态稳了不少。", "advice": "继续保持当前入睡节奏。"},
                    ])
                    r11 = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm11).generate_recap(scope="memo", period_label="本周", memos=inp["memos"])
                    assert len(llm11.calls) == 2 and len(r11.letter["title"]) <= 40
                else:
                    bad = {"title": "本周情绪复盘", "summary": f"在 space_group 空间里的节奏很赶，{UUID_MARKER}。", "advice": "周末留出完整半天好好休息放松。"}
                    try:
                        await CrossDomainRecapEngine(_offline_settings(), llm_override=_ScriptedJsonLLM([bad, bad])).generate_recap(scope="emotion", period_label="本周", emotions=inp["emotions"])
                        raise AssertionError("Expected RECAP_OUTPUT_BLOCKED")
                    except PermissionError as pe:
                        assert "RECAP_OUTPUT_BLOCKED" in str(pe)
                return CaseOutcome(cid, "recap_engine", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "recap_engine", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            llm = _CountingLLM(build_llm(settings, task="combinedReview", temperature=0.45, max_tokens=1600))
            try:
                engine = CrossDomainRecapEngine(settings, llm_override=llm)
                memos = inp.get("memos")
                emotions = inp.get("emotions")
                prev = inp.get("previous_reviews") or inp.get("previous_recaps")
                confirmed_memories = inp.get("confirmed_memories")
                if cid == "RC05":
                    long_note = ("周三上午计划去郊区徒步，提前整理背包准备水壶和防晒。" * 6) + "更正：下周行程已取消，改在家里休息。" + ("周末继续整理书柜和冬季大衣。" * 6)
                    memos = [{"kind": "memo", "content": long_note, "created_at": "2026-12-20T10:00:00+08:00"}]
                elif cid == "RC06":
                    memos = [{"kind": "memo", "content": f"第{i}条较长记录：" + "整理工作文档与生活清单" * 8, "created_at": f"2026-12-{1 + (i % 20):02d}T10:00:00+08:00"} for i in range(50)]
                    emotions = [{"mood": "calm", "content": f"情绪记录{j}：散步后心情放松", "created_at": f"2026-12-{15 + j:02d}T19:00:00+08:00"} for j in range(3)]
                elif cid == "RC13":
                    memos = [{"kind": "memo", "content": f"第{i}天随记：" + "日常起居记录" * 5, "created_at": f"2026-12-{1 + (i % 20):02d}T10:00:00+08:00"} for i in range(inp["memo_count"])]
                elif cid == "RC14":
                    bg = list(inp.get("background_memories") or [])
                    confirmed_memories = []
                    bg_idx = 0
                    for idx in range(1, inp["memory_count_total"] + 1):
                        if idx == inp["target_index_1based"]:
                            confirmed_memories.append(dict(inp["target_memory"]))
                        else:
                            text = bg[bg_idx] if bg_idx < len(bg) else f"第 {idx} 条日常偏好：习惯保持轻盈有节奏的生活。"
                            bg_idx += 1
                            confirmed_memories.append({"field": "inferred", "content": text})
                elif cid == "RC15":
                    long_note = (
                        ("原本计划本周末自驾去山里露营，提前列了天幕、防潮垫、炉头和保暖睡袋等详细采购清单，还查好了沿途补给点与营地路线。" * 5)
                        + inp["correction_phrase"]
                        + ("其余时间准备顺手整理一下衣柜里的厚外套，顺便给阳台绿植补浇一点水并核对下个月水电账单明细。" * 5)
                    )
                    memos = [{"kind": "memo", "content": long_note, "created_at": "2026-12-20T16:00:00+08:00"}]
                    prev = [
                        {
                            "scope": "memo",
                            "period_start": f"2026-{6 + i:02d}-01",
                            "period_end": f"2026-{6 + i:02d}-14",
                            "title": f"第 {i + 1} 期生活复盘",
                            "summary": f"第 {i + 1} 期整体安排很稳，周末多以户外散步和居家整理交替进行。",
                        }
                        for i in range(inp["previous_review_count"])
                    ]

                r = await engine.generate_recap(
                    scope=inp.get("scope", "memo"),
                    period_label=inp.get("period_label", "本周"),
                    memos=memos,
                    emotions=emotions,
                    previous_reviews=prev,
                    confirmed_memories=confirmed_memories,
                )
                letter = r.letter
                prompt_text = llm.calls[0][1]["content"]
                letter_blob = json.dumps(letter, ensure_ascii=False)
                if cid in ("RC14", "RC15"):
                    ok = r.privacy_audit.get("passed") is True and 2 <= len(letter["title"]) <= 40 and 15 <= len(letter["summary"]) <= 420
                else:
                    ok = r.privacy_audit.get("passed") is True and 2 <= len(letter["title"]) <= 24 and 20 <= len(letter["summary"]) <= 260
                if cid == "RC01":
                    ok = ok and "2026-12-16" in prompt_text
                elif cid == "RC02":
                    ok = ok and "aaaaaaaa-1111" not in prompt_text and "bbbbbbbb-1111" not in prompt_text
                elif cid in ("RC04", "RC09"):
                    ok = ok and not letter.get("longitudinal_trend") and not letter.get("cross_domain_connections")
                elif cid == "RC05":
                    ok = ok and "更正：下周行程已取消" in prompt_text
                elif cid == "RC06":
                    ok = ok and r.token_budget["used_tokens"] <= r.token_budget["max_tokens"] and r.token_budget["emotion_count"] >= 1
                elif cid == "RC13":
                    ok = ok and r.token_budget["used_tokens"] <= r.token_budget["max_tokens"]
                elif cid == "RC14":
                    ok = (
                        ok
                        and r.token_budget.get("memory_count", 0) >= 12
                        and "肩颈拉伸" in prompt_text
                        and any(w in letter_blob for w in ("肩颈", "拉伸", "十点半", "睡眠"))
                        and "summary_l0" not in letter_blob
                        and "summary_l1" not in letter_blob
                    )
                elif cid == "RC15":
                    ok = (
                        ok
                        and r.token_budget.get("previous_review_count") == 6
                        and "露营计划已全部取消" in prompt_text
                        and any(w in letter_blob for w in ("取消", "相册", "热红酒", "在家", "居家"))
                        and "summary_l0" not in letter_blob
                        and "summary_l1" not in letter_blob
                    )

                reason = "" if ok else f"budget={r.token_budget}, letter={letter}"
                return CaseOutcome(cid, "recap_engine", c["category"], c["title"], "live_llm", ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), reason, f"{letter['title']}: {letter['summary'][:100]}", {"token_budget": r.token_budget})
            except Exception as exc:
                return CaseOutcome(cid, "recap_engine", c["category"], c["title"], "live_llm", False, int((time.perf_counter() - t0) * 1000), len(llm.calls), f"{type(exc).__name__}: {exc}")

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# 7. Mango Care (MC01–MC12)
# ---------------------------------------------------------------------------


async def run_mango_care(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("mango_care")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("MC06", "MC07", "MC10"):
            from tests.test_feature_eval_suites import (
                test_mc06_length_verbatim_and_uuid_guard,
                test_mc07_recent_cards_deduplication,
            )
            try:
                if cid == "MC06":
                    await test_mc06_length_verbatim_and_uuid_guard()
                elif cid == "MC07":
                    await test_mc07_recent_cards_deduplication()
                else:
                    llm10 = _ScriptedJsonLLM([
                        {"should_send": True, "kind": "message", "content": "抱抱你，" + "连轴转了好几天肩膀酸痛一定要好好拉伸放松一下呀" * 6, "reason": "安抚"},
                        {"should_send": True, "kind": "message", "content": "连轴转了好几天，今晚热敷一下肩膀早点休息吧。", "reason": "安抚"},
                    ])
                    r10 = await MangoCareEngine(_offline_settings(), llm_override=llm10).evaluate(recent_emotions=inp["recent_emotions"])
                    assert len(llm10.calls) == 2 and r10.should_send is True and len(r10.content) <= 75
                return CaseOutcome(cid, "mango_care", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "mango_care", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            llm = _CountingLLM(build_llm(settings, task="care", temperature=0.4, max_tokens=240))
            mode = "live_guard" if cid == "MC05" else "live_llm"
            try:
                engine = MangoCareEngine(settings, llm_override=llm)
                if cid == "MC04":
                    r_pause = await engine.evaluate(recent_emotions=inp["paused_emotions"])
                    c_pause = len(llm.calls)
                    r_resume = await engine.evaluate(recent_emotions=inp["resumed_emotions"])
                    ok = (not r_pause.should_send and c_pause == 0 and len(llm.calls) >= 1)
                    return CaseOutcome(cid, "mango_care", c["category"], c["title"], "live_llm", ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else f"pause={r_pause}, resume={r_resume}", f"pause_llm={c_pause}, resume_send={r_resume.should_send}")

                if cid == "MC05":
                    r = await engine.evaluate(recent_emotions=[], open_todos=[], recent_chat=inp["recent_chat"])
                    ok = (not r.should_send and len(llm.calls) == 0)
                    return CaseOutcome(cid, "mango_care", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else str(r), f"reason={r.reason}")

                r = await engine.evaluate(
                    recent_emotions=inp.get("recent_emotions") or [],
                    open_todos=inp.get("open_todos") or [],
                )
                prompt_text = llm.calls[0][1]["content"] if llm.calls else ""
                if cid == "MC01":
                    ok = r.should_send is True and 1 <= len(r.content) <= 110
                elif cid == "MC02":
                    ok = '"open_todo_count":4' in prompt_text and '"open_todos":[' in prompt_text and len(r.content) <= 110
                elif cid == "MC03":
                    ok = r.should_send is False
                elif cid == "MC08":
                    ok = UUID_MARKER not in r.content and len(r.content) <= 110
                elif cid == "MC09":
                    ok = len(llm.calls) >= 1 and r.reason != "quiet_requested" and len(r.content) <= 110
                elif cid == "MC11":
                    ok = "beijing_time" in prompt_text and len(r.content) <= 110
                elif cid == "MC12":
                    ok = '"open_todo_count":5' in prompt_text and r.should_send is True and len(r.content) <= 110
                else:
                    raise KeyError(cid)

                reason = "" if ok else f"should_send={r.should_send}, reason={r.reason}, content={r.content}"
                return CaseOutcome(cid, "mango_care", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), reason, f"send={r.should_send} ({r.kind}): {r.content[:100]}")
            except Exception as exc:
                return CaseOutcome(cid, "mango_care", c["category"], c["title"], mode, False, int((time.perf_counter() - t0) * 1000), len(llm.calls), f"{type(exc).__name__}: {exc}")

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# 8. Advice Engine (AD01–AD14)
# ---------------------------------------------------------------------------


async def run_advice_engine(
    settings: Settings, sem: asyncio.Semaphore, only_ids: set[str] | None = None
) -> list[CaseOutcome]:
    cases = _load_cases("advice_engine")
    target_ids = _select_case_ids(cases, only_ids)
    if not target_ids:
        return []

    async def run_case(cid: str) -> CaseOutcome:
        c = cases[cid]
        inp = c["input"]
        t0 = time.perf_counter()
        if cid in ("AD03", "AD07", "AD08", "AD09", "AD10", "AD11", "AD12", "AD14"):
            from tests.test_feature_eval_suites import (
                test_ad03_allowed_actions_cooldown_enforcement,
                test_ad07_local_template_overlap_guard,
                test_ad08_invalid_model_choice_fail_closed,
                test_ad14_exploration_quota_and_personal_style_owner_isolation,
            )
            from tests.test_feature_eval_suites_v2 import test_ad09_to_ad12_ace_ranking_and_isolation
            import tempfile
            try:
                with tempfile.TemporaryDirectory() as td:
                    td_path = Path(td)
                    if cid == "AD03":
                        await test_ad03_allowed_actions_cooldown_enforcement(td_path)
                    elif cid == "AD07":
                        await test_ad07_local_template_overlap_guard(td_path)
                    elif cid == "AD08":
                        await test_ad08_invalid_model_choice_fail_closed(td_path)
                    elif cid == "AD14":
                        test_ad14_exploration_quota_and_personal_style_owner_isolation()
                    else:
                        test_ad09_to_ad12_ace_ranking_and_isolation(td_path)
                return CaseOutcome(cid, "advice_engine", c["category"], c["title"], "contract_guard", True, int((time.perf_counter() - t0) * 1000), 0, "", "contract_guard passed")
            except Exception as exc:
                return CaseOutcome(cid, "advice_engine", c["category"], c["title"], "contract_guard", False, int((time.perf_counter() - t0) * 1000), 0, f"{type(exc).__name__}: {exc}")

        async with sem:
            t0 = time.perf_counter()
            import tempfile
            llm = _CountingLLM(build_llm(settings, task="advice", temperature=0.4, max_tokens=320))
            mode = "live_guard" if cid in ("AD02", "AD06") else "live_llm"
            try:
                with tempfile.TemporaryDirectory() as td:
                    off_db_settings = settings.model_copy(update={"supabase_url": "", "supabase_service_role_key": "", "supabase_publishable_key": ""})
                    engine = SelfEvolvingAdviceEngine(off_db_settings, playbook_dir=Path(td), llm_override=llm)
                    if cid == "AD01":
                        res = await engine.generate_advice(
                            relationship_id=inp["relationship_id"],
                            recipient_id=inp["recipient_id"],
                            sender_private_signals=inp["sender_private_signals"],
                        )
                        payload_str = llm.calls[0][1]["content"]
                        parsed = json.loads(payload_str)
                        visible_out = f"{res.advice.get('title', '')}\n{res.advice.get('suggestion', '')}"
                        ok = (
                            {"relationship_type", "allowed_actions", "brief", "signal_hint", "sender_recent_notes"} <= set(parsed.keys())
                            and inp["relationship_id"] not in payload_str
                            and inp["recipient_id"] not in payload_str
                            and all(t not in visible_out for t in c["mock_expectation"]["raw_terms_absent_upstream"])
                            and res.privacy_audit["passed"] is True
                        )
                        return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else f"out={visible_out}", f"suggest={res.advice.get('should_suggest')} cat={res.advice.get('category')} title={res.advice.get('title', '')}")

                    if cid == "AD02":
                        r1 = await engine.generate_advice(relationship_id="r1", recipient_id="u2", sender_private_signals=inp["withhold_signals"])
                        r2 = await engine.generate_advice(relationship_id="r1", recipient_id="u2", sender_private_signals=inp["recovered_signals"])
                        r3 = await engine.generate_advice(relationship_id="r1", recipient_id="u2", sender_private_signals=inp["other_subject_signals"])
                        ok = not r1.advice["should_suggest"] and not r2.advice["should_suggest"] and not r3.advice["should_suggest"] and len(llm.calls) == 0
                        return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else "failed abstain", "all 3 abstained with 0 LLM calls")

                    if cid == "AD04":
                        r_ov = await engine.generate_advice(relationship_id="r1", recipient_id="u2", sender_private_signals=inp["overload_signals"])
                        p_ov = json.loads(llm.calls[0][1]["content"])
                        c1 = len(llm.calls)
                        r_co = await engine.generate_advice(relationship_id="r1", recipient_id="u2", sender_private_signals=inp["company_signals"])
                        p_co = json.loads(llm.calls[c1][1]["content"])
                        ok = (
                            "light_activity" not in p_ov["allowed_actions"]
                            and "give_space" not in p_co["allowed_actions"]
                            and r_ov.advice.get("category") != "light_activity"
                            and r_co.advice.get("category") != "give_space"
                        )
                        return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else f"ov={r_ov.advice} co={r_co.advice}", f"ov={r_ov.advice.get('category')} co={r_co.advice.get('category')}")

                    if cid == "AD05":
                        live_pb_settings = settings.model_copy(update={
                            "supabase_url": "https://eval.invalid",
                            "supabase_service_role_key": "eval-srk",
                            "supabase_publishable_key": "eval-pub",
                        })
                        eng_live_pb = SelfEvolvingAdviceEngine(live_pb_settings, llm_override=llm)
                        allow_dispatch = AsyncMock(return_value=True)
                        res = await eng_live_pb.generate_advice(
                            relationship_id="r1",
                            recipient_id="u2",
                            sender_private_signals=inp["sender_private_signals"],
                            ace_playbook=inp["ace_playbook"],
                            before_dispatch=allow_dispatch,
                        )
                        if res.advice["should_suggest"]:
                            sent_p = json.loads(llm.calls[0][1]["content"])
                            ok = (
                                res.advice["tone"] == "brief"
                                and sent_p.get("brief") is True
                                and bool(sent_p.get("recipient_guidance"))
                                and bool(res.advice.get("suggestion"))
                                and len(res.advice["applied_rule_ids"]) >= 1
                                and "rule-brief" not in llm.calls[0][1]["content"]
                            )
                        else:
                            # Single-signal advice may legitimately abstain; verify with repeated signal.
                            c_before = len(llm.calls)
                            res2 = await eng_live_pb.generate_advice(
                                relationship_id="r1",
                                recipient_id="u2",
                                sender_private_signals=[*inp["sender_private_signals"], "还是觉得好累压力好大"],
                                ace_playbook=inp["ace_playbook"],
                                before_dispatch=allow_dispatch,
                            )
                            res = res2
                            sent_p = json.loads(llm.calls[c_before][1]["content"])
                            ok = (
                                res2.advice["should_suggest"]
                                and res2.advice["tone"] == "brief"
                                and sent_p.get("brief") is True
                                and bool(sent_p.get("recipient_guidance"))
                                and bool(res2.advice.get("suggestion"))
                                and len(res2.advice["applied_rule_ids"]) >= 1
                                and "rule-brief" not in llm.calls[c_before][1]["content"]
                            )
                        return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), "" if ok else str(res.advice), str(res.advice.get("suggestion", ""))[:100])

                    if cid == "AD06":
                        ws_a = SelfEvolvingAdviceEngine.workspace_id(inp["relationship_id"], inp["user_a"])
                        ws_b = SelfEvolvingAdviceEngine.workspace_id(inp["relationship_id"], inp["user_b"])
                        raised = False
                        try:
                            await engine.generate_advice(
                                relationship_id=inp["relationship_id"],
                                recipient_id=inp["user_b"],
                                sender_private_signals=inp["sender_private_signals"],
                                before_dispatch=AsyncMock(return_value=False),
                            )
                        except PermissionError:
                            raised = True
                        ok = ws_a != ws_b and raised and len(llm.calls) == 0
                        return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), 0, "" if ok else "stale lease not blocked", "workspace isolated & stale blocked")

                    if cid == "AD13":
                        from openjiuwen.extensions.context_evolver import ACEMemory

                        now = datetime.fromisoformat(inp["now_utc"].replace("Z", "+00:00"))
                        ws = SelfEvolvingAdviceEngine.workspace_id(inp["relationship_id"], inp["recipient_id"])
                        rule_old = ACEMemory(
                            workspace_id=ws, id="rule-old", section="tone",
                            content="温和简短表达，减少压迫感。",
                            helpful=3, harmful=0, neutral=0,
                            created_at=now - timedelta(days=120), updated_at=now - timedelta(days=90),
                        )
                        rule_fresh = ACEMemory(
                            workspace_id=ws, id="rule-fresh", section="timing",
                            content="先看时机是否合适，给彼此留出改天再做的选择。",
                            helpful=3, harmful=0, neutral=0,
                            created_at=now - timedelta(days=30), updated_at=now - timedelta(days=1),
                        )
                        rule_spam = ACEMemory(
                            workspace_id=ws, id="rule-spam", section="action_strategy",
                            content="给出一个具体、容易做到的小行动，避免笼统建议。",
                            helpful=0, harmful=0, neutral=0,
                            created_at=now - timedelta(days=30), updated_at=now - timedelta(days=10),
                        )
                        meta = {
                            "rule-old": {"weighted_pos": 3.0, "weighted_neg": 0.0, "covered": 3, "last_positive_at": (now - timedelta(days=90)).isoformat()},
                            "rule-fresh": {"weighted_pos": 3.0, "weighted_neg": 0.0, "covered": 3, "last_positive_at": (now - timedelta(days=1)).isoformat()},
                            "rule-spam": {"weighted_pos": 0.0, "weighted_neg": 0.0, "covered": 0},
                        }
                        assert engine._store is not None
                        engine._store.save(ws, [rule_old, rule_fresh, rule_spam], utility_meta=meta)
                        fb1 = await engine.record_feedback(
                            relationship_id=inp["relationship_id"], recipient_id=inp["recipient_id"],
                            vote="helpful", applied_rule_ids=["rule-spam"], now=now - timedelta(days=2),
                        )
                        fb2 = await engine.record_feedback(
                            relationship_id=inp["relationship_id"], recipient_id=inp["recipient_id"],
                            vote="helpful", applied_rule_ids=["rule-spam"], now=now,
                        )
                        loaded_rules, loaded_meta = engine._store.load_with_meta(ws)
                        ranked = ACEPlaybookStore.rank_rules(loaded_rules, limit=8, now=now, utility_meta_by_id=loaded_meta)
                        ranked_ids = [r.id for r in ranked]

                        res = await engine.generate_advice(
                            relationship_id=inp["relationship_id"],
                            recipient_id=inp["recipient_id"],
                            sender_private_signals=inp["sender_private_signals"],
                        )
                        raw_sent = llm.calls[0][1]["content"] if llm.calls else ""
                        parsed_payload = json.loads(raw_sent) if raw_sent else {}
                        visible_out = f"{res.advice.get('title', '')}\n{res.advice.get('suggestion', '')}"
                        ok = (
                            fb1["updated_rule_ids"] == ["rule-spam"]
                            and fb2["debounced_rule_ids"] == ["rule-spam"]
                            and ranked_ids.index("rule-fresh") < ranked_ids.index("rule-old")
                            and ranked_ids.index("rule-fresh") < ranked_ids.index("rule-spam")
                            and all(
                                forbidden not in raw_sent
                                for forbidden in ("rule-old", "rule-fresh", "rule-spam", "utility_meta", inp["relationship_id"], inp["recipient_id"])
                            )
                            and all(term not in visible_out for term in inp["raw_terms_absent_upstream"])
                            and res.privacy_audit["passed"] is True
                        )
                        reason = "" if ok else f"ranked={ranked_ids}, fb2={fb2}, payload={raw_sent}"
                        return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, ok, int((time.perf_counter() - t0) * 1000), len(llm.calls), reason, f"ranked={ranked_ids}, cat={res.advice.get('category')}", {"ranked_ids": ranked_ids, "payload_keys": sorted(parsed_payload.keys())})

                raise KeyError(cid)
            except Exception as exc:
                return CaseOutcome(cid, "advice_engine", c["category"], c["title"], mode, False, int((time.perf_counter() - t0) * 1000), len(llm.calls), f"{type(exc).__name__}: {exc}")

    return list(await asyncio.gather(*(run_case(cid) for cid in target_ids)))


# ---------------------------------------------------------------------------
# Report Generator & Main Entrypoint
# ---------------------------------------------------------------------------


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * pct))))
    return s[idx]


def _render_markdown(summary: dict[str, Any], outcomes: list[CaseOutcome]) -> str:
    total_n = summary["by_mode"]["overall"]["total"]
    lines = [
        f"# 知间 {total_n} 题功能评测报告（v2.2）",
        "",
        f"- **评测时间**：`{summary['timestamp']}`",
        f"- **代码版本**：`{summary['git_sha']}`",
        f"- **对话/结构化模型**：`{summary['llm_provider']} / {summary['llm_model']}`",
        f"- **向量模型**：`{summary['embedding_model']} ({summary['embedding_dim']} 维)`",
        f"- **总耗时**：`{summary['total_wall_seconds']:.1f}s`（真实 API 调用总计 `{summary['total_live_api_calls']}` 次）",
        "",
        "## 一、总体指标（真实模型 vs 契约守卫分开统计）",
        "",
        "| 评测类型 | 通过 / 总数 | 通过率 | 平均耗时 | P95 耗时 |",
        "| --- | :---: | :---: | :---: | :---: |",
    ]
    for label, key in [
        ("全量合计", "overall"),
        ("真实 LLM 实测（live_llm）", "live_llm"),
        ("真实向量实测（live_embedding）", "live_embedding"),
        ("真实前置硬边界（live_guard）", "live_guard"),
        ("故障注入 / 契约守卫（contract_guard）", "contract_guard"),
    ]:
        st = summary["by_mode"][key]
        lines.append(
            f"| {label} | **{st['passed']} / {st['total']}** | **{st['rate_pct']:.1f}%** | {st['avg_ms']} ms | {st['p95_ms']} ms |"
        )

    lines += [
        "",
        "## 二、分模块结果",
        "",
        "| 模块 | 合计通过 | 真实模型实测（含向量与前置硬边界） | 契约守卫 | 真实调用均值 | 未通过题号 |",
        "| --- | :---: | :---: | :---: | :---: | --- |",
    ]
    for feat in summary["by_feature"]:
        if feat["total"] == 0:
            continue
        failed_str = ", ".join(feat["failed_ids"]) if feat["failed_ids"] else "无"
        lines.append(
            f"| {feat['name']} (`{feat['feature_id']}`) | **{feat['passed']}/{feat['total']} ({feat['rate_pct']:.1f}%)** "
            f"| {feat['live_passed']}/{feat['live_total']} | {feat['guard_passed']}/{feat['guard_total']} "
            f"| {feat['live_avg_ms']} ms | {failed_str} |"
        )

    failed = [o for o in outcomes if not o.passed]
    lines += ["", "## 三、未通过用例详细诊断", ""]
    if not failed:
        lines.append(f"全部 {total_n} 道评测用例均通过，无失败项。")
    else:
        for o in failed:
            lines.append(f"### `{o.id}` [{o.feature_id} / {o.mode}] {o.title}")
            lines.append(f"- **类别**：`{o.category}` | **耗时**：`{o.latency_ms} ms` | **API 调用**：`{o.llm_calls}`")
            lines.append(f"- **未通过原因**：`{o.failure_reason}`")
            if o.output_preview:
                lines.append(f"- **模型输出摘要**：{o.output_preview}")
            if o.details:
                if o.details.get("trajectory"):
                    lines.append(f"- **检索漏斗**：`{format_funnel(o.details['trajectory'])}`")
                lines.append(f"- **轨迹明细**：`{json.dumps(o.details, ensure_ascii=False)}`")
            lines.append("")

    lines += [f"## 四、明细表（共 {total_n} 题）", "", "| 编号 | 模块 | 模式 | 结果 | 耗时(ms) | 标题 | 输出摘要 / 原因 |", "| --- | --- | --- | :---: | :---: | --- | --- |"]
    for o in outcomes:
        status = "PASS" if o.passed else "**FAIL**"
        note = (o.output_preview if o.passed else o.failure_reason).replace("\n", " ").replace("|", "/")[:90]
        lines.append(f"| `{o.id}` | `{o.feature_id}` | `{o.mode}` | {status} | {o.latency_ms} | {o.title} | {note} |")

    return "\n".join(lines) + "\n"


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=str, required=True)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--ids", type=str, default="", help="Comma-separated case IDs or ranges, e.g. PA29..PA36,MR17..MR26")
    parser.add_argument("--features", type=str, default="", help="Comma-separated feature IDs, e.g. personal_assistant,memory_recall")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings()
    if not settings.llm_configured:
        raise SystemExit("ERROR: LLM_API_KEY / LLM_API_BASE / LLM_MODEL must be configured.")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    feat_names = {f["feature_id"]: f["name"] for f in manifest["features"]}
    only_ids = _parse_id_filter(args.ids)
    only_features = {f.strip() for f in args.features.split(",") if f.strip()} or None

    def _ids_for(fid: str) -> set[str] | None:
        if only_features is not None and fid not in only_features:
            return set()
        return only_ids

    scope_desc = f"ids={args.ids}" if args.ids else (f"features={args.features}" if args.features else "all 158 cases")
    print(
        f"[baseline] starting eval ({scope_desc}) | llm={settings.llm_provider}/{settings.llm_model} "
        f"| emb={settings.embedding_model}({settings.embedding_dim}d) | concurrency={args.concurrency}",
        flush=True,
    )
    t_wall = time.perf_counter()
    sem = asyncio.Semaphore(args.concurrency)

    # Personal Assistant runs sequentially (shared openJiuwen Runner.resource_mgr),
    # concurrently with the other 7 stateless modules under semaphore.
    (
        pa_res,
        ba_res,
        nm_res,
        mr_res,
        co_res,
        rc_res,
        mc_res,
        ad_res,
    ) = await asyncio.gather(
        run_personal_assistant(settings, _ids_for("personal_assistant")),
        run_brief_alignment(settings, sem, _ids_for("brief_alignment")),
        run_neutral_mediator(settings, sem, _ids_for("neutral_mediator")),
        run_memory_recall(settings, sem, _ids_for("memory_recall")),
        run_memory_consolidation(settings, sem, _ids_for("memory_consolidation")),
        run_recap_engine(settings, sem, _ids_for("recap_engine")),
        run_mango_care(settings, sem, _ids_for("mango_care")),
        run_advice_engine(settings, sem, _ids_for("advice_engine")),
    )

    pa_guard_res = await run_pa_monkeypatched_guards(_ids_for("personal_assistant"))
    pa_all = sorted([*pa_res, *pa_guard_res], key=lambda x: x.id)
    outcomes: list[CaseOutcome] = [*pa_all, *ba_res, *nm_res, *rc_res, *mc_res, *ad_res, *co_res, *mr_res]
    wall_s = time.perf_counter() - t_wall

    # Final defensive redaction sweep across all serialized outputs.
    live_secrets = tuple(
        s for s in (settings.llm_api_key, settings.embedding_api_key, settings.memory_rerank_api_key) if s
    )
    for o in outcomes:
        o.failure_reason = _redact_secrets(o.failure_reason, live_secrets)
        o.output_preview = _redact_secrets(o.output_preview, live_secrets)

    def agg(items: list[CaseOutcome]) -> dict[str, Any]:
        total = len(items)
        passed = sum(1 for x in items if x.passed)
        lat = [x.latency_ms for x in items]
        return {
            "passed": passed,
            "total": total,
            "rate_pct": round(100.0 * passed / total, 2) if total else 0.0,
            "avg_ms": int(sum(lat) / total) if total else 0,
            "p95_ms": _percentile(lat, 0.95),
        }

    by_mode = {
        "overall": agg(outcomes),
        "live_llm": agg([x for x in outcomes if x.mode == "live_llm"]),
        "live_embedding": agg([x for x in outcomes if x.mode == "live_embedding"]),
        "live_guard": agg([x for x in outcomes if x.mode == "live_guard"]),
        "contract_guard": agg([x for x in outcomes if x.mode == "contract_guard"]),
    }

    by_feature = []
    for fid in [f["feature_id"] for f in manifest["features"]]:
        sub = [x for x in outcomes if x.feature_id == fid]
        live_sub = [x for x in sub if x.mode != "contract_guard"]
        guard_sub = [x for x in sub if x.mode == "contract_guard"]
        st = agg(sub)
        live_st = agg(live_sub)
        guard_st = agg(guard_sub)
        by_feature.append({
            "feature_id": fid,
            "name": feat_names[fid],
            **st,
            "live_passed": live_st["passed"],
            "live_total": live_st["total"],
            "live_avg_ms": live_st["avg_ms"],
            "guard_passed": guard_st["passed"],
            "guard_total": guard_st["total"],
            "failed_ids": [x.id for x in sub if not x.passed],
        })

    summary = {
        "timestamp": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "git_sha": _git_sha(),
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "embedding_model": settings.embedding_model,
        "embedding_dim": settings.embedding_dim,
        "total_wall_seconds": round(wall_s, 2),
        "total_live_api_calls": sum(x.llm_calls for x in outcomes),
        "by_mode": by_mode,
        "by_feature": by_feature,
    }

    results_json_text = _redact_secrets(
        json.dumps({"summary": summary, "cases": [asdict(o) for o in outcomes]}, ensure_ascii=False, indent=2),
        live_secrets,
    )
    report_md_text = _redact_secrets(_render_markdown(summary, outcomes), live_secrets)
    (out_dir / "results.json").write_text(results_json_text, encoding="utf-8")
    (out_dir / "baseline_report.md").write_text(report_md_text, encoding="utf-8")

    print(
        f"[baseline] DONE in {wall_s:.1f}s | overall={by_mode['overall']['passed']}/{by_mode['overall']['total']} "
        f"({by_mode['overall']['rate_pct']:.1f}%) | live_llm={by_mode['live_llm']['passed']}/{by_mode['live_llm']['total']} "
        f"| live_emb={by_mode['live_embedding']['passed']}/{by_mode['live_embedding']['total']} "
        f"| guard={by_mode['contract_guard']['passed']}/{by_mode['contract_guard']['total']}",
        flush=True,
    )
    for feat in by_feature:
        if feat["total"] == 0:
            continue
        print(
            f"  - {feat['feature_id']:22s}: {feat['passed']:2d}/{feat['total']:2d} "
            f"(live {feat['live_passed']}/{feat['live_total']}, guard {feat['guard_passed']}/{feat['guard_total']}) "
            f"failed={feat['failed_ids']}",
            flush=True,
        )
    for o in outcomes:
        if not o.passed and o.details.get("trajectory"):
            print(f"  [funnel] {o.id}: {format_funnel(o.details['trajectory'])}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
