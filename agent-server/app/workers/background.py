"""Background Worker Orchestrator wiring all 4 openJiuwen autonomous engines to Supabase.

Strictly background-only (zero user-facing trigger buttons):
1. `memory`:
   - Maintains/purges memory governance batches
   - Processes queued shared-fact / daily memory jobs
   - Syncs changed, active confirmed memories into `private.openjiuwen_memory_vectors` (pgvector)
     and prunes revoked/forgotten vectors
   - Runs `MemoryConsolidationService` (single-pass extraction and comparison) across
     consented `personal_items` + `private_notes` and submits candidates
     to the versioned memory ledger
2. `recap`:
   - Claims due `review_jobs` -> runs `CrossDomainRecapEngine` (`openjiuwen.Workflow + TiktokenCounter`)
     -> validates with `PrivacyFirewallRail` -> commits via `finish_review_job`
3. `advice`:
   - Selects allowed actions from locally abstracted signals. Publishes
     local, recipient-scoped copy via `publish_evolved_relationship_advice`.
4. `mango_care`:
   - Checks Mango companion-space users past cooldown (72h by default) -> evaluates recent mood/todo
     signals via `MangoCareEngine` -> delivers warm note or 1-tap relaxation invitation via
     `send_mango_care_card`
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from functools import partial
from uuid import UUID, uuid4
from datetime import datetime, timedelta, timezone
import logging
import re
import unicodedata
from typing import Any

from app.auth import SupabaseRpcError

BEIJING_TZ = timezone(timedelta(hours=8))
_WS_RE = re.compile(r"\s+")
_RECAP_OVERLAP_STRIP_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_QUEUE_LANES = ("extract", "vectors")
_IDLE_POLL_SECONDS = 10
_BUSY_POLL_SECONDS = 2
_GENERAL_POLL_SECONDS = 40
_VECTOR_CLAIM_LIMIT = 32
_VECTOR_COALESCE_SECONDS = 0.25


def evaluate_recap_record_gate(
    records: list[dict[str, Any]],
    *,
    min_records: int = 4,
    min_chars: int = 60,
    deep_min_records: int = 2,
    deep_min_chars: int = 180,
) -> tuple[bool, int, int]:
    """Return `(eligible, valid_count, valid_chars)` for bi-weekly recap letters.

    Dual-track gate:
    - Standard track: `valid_count >= min_records` (4) and `valid_chars >= min_chars` (60).
    - Deep-entry track: `valid_count >= deep_min_records` (2) and `valid_chars >= deep_min_chars` (180).
    """
    valid_count = 0
    valid_chars = 0
    for rec in records:
        if not isinstance(rec, dict):
            continue
        cleaned = _WS_RE.sub("", str(rec.get("content") or ""))
        if len(cleaned) >= 2:
            valid_count += 1
            valid_chars += len(cleaned)
    standard_ok = valid_count >= min_records and valid_chars >= min_chars
    deep_ok = valid_count >= deep_min_records and valid_chars >= deep_min_chars
    return (standard_ok or deep_ok), valid_count, valid_chars


def _normalize_recap_phrase(text: str) -> str:
    return _RECAP_OVERLAP_STRIP_RE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def _is_covered_by_recap_text(candidate: str, existing: str, *, overlap_threshold: float = 0.65) -> bool:
    """Return True if `candidate` is already substantially covered by `existing`."""
    norm_cand = _normalize_recap_phrase(candidate)
    norm_base = _normalize_recap_phrase(existing)
    if not norm_cand:
        return True
    if not norm_base:
        return False
    if norm_cand in norm_base:
        return True
    if len(norm_cand) < 4:
        return False
    cand_bigrams = {norm_cand[i : i + 2] for i in range(len(norm_cand) - 1)}
    base_bigrams = {norm_base[i : i + 2] for i in range(len(norm_base) - 1)}
    if not cand_bigrams or not base_bigrams:
        return False
    return (len(cand_bigrams & base_bigrams) / len(cand_bigrams)) >= overlap_threshold


def assemble_recap_summary(
    summary: str,
    connections: list[str] | None = None,
    trend: str = "",
) -> str:
    """Append non-redundant cross-domain connections and longitudinal trend to `summary`."""
    summary_text = str(summary or "").strip()
    covered = summary_text
    kept_connections: list[str] = []
    for raw in connections or []:
        text = str(raw or "").strip()
        if not text or _is_covered_by_recap_text(text, covered):
            continue
        kept_connections.append(text)
        covered = f"{covered}\n{text}"
        if len(kept_connections) >= 2:
            break

    clean_trend = str(trend or "").strip()
    if clean_trend and _is_covered_by_recap_text(clean_trend, covered):
        clean_trend = ""

    extra_blocks: list[str] = []
    if kept_connections:
        extra_blocks.append("生活与情绪的呼应：" + "；".join(kept_connections))
    if clean_trend:
        extra_blocks.append("这段时间的变化：" + clean_trend)
    if extra_blocks:
        return summary_text + "\n\n" + "\n".join(extra_blocks)
    return summary_text


def is_beijing_offpeak(now: datetime | None = None) -> bool:
    """Return True during the consolidation schedule (00:30–08:30 Beijing time)."""
    current = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    minute_of_day = current.hour * 60 + current.minute
    return 30 <= minute_of_day < 510


def is_beijing_mango_window(allowed_hours: set[int], now: datetime | None = None) -> bool:
    """Return True only during configured gentle daytime hours in Beijing time (no hourly polling)."""
    current = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    return current.hour in allowed_hours


def make_memory_version_revalidator(supabase: Any):
    """Build a post-embedding, pre-write ledger verifier against `verify_confirmed_memory_versions`."""

    async def _revalidate(items: list[dict[str, Any]]) -> set[str]:
        if not items:
            return set()
        res = await supabase.rpc_as_admin(
            "verify_confirmed_memory_versions",
            {"p_items": items},
        )
        if isinstance(res, list):
            return {str(mid) for mid in res if mid}
        return set()

    return _revalidate


async def fetch_all_confirmed_memories_for_vectors(
    supabase: Any,
    *,
    user_id: str | None = None,
    page_size: int = 500,
    max_pages: int | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Keyset paging for explicit reads and the development in-memory backend."""
    size = min(500, max(1, page_size))
    collected: list[dict[str, Any]] = []
    after = None
    pages = 0
    while max_pages is None or pages < max_pages:
        rows = await supabase.rpc_as_admin(
            "vector_ledger_page", {"p_limit": size, "p_after": after, "p_user": user_id}
        )
        if not isinstance(rows, list):
            return collected, False
        collected.extend(rows)
        if len(rows) < size:
            return collected, True
        cursor = rows[-1].get("id")
        if not cursor or (after is not None and cursor <= after):
            return collected, False
        after = cursor
        pages += 1
    return collected, False

from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.agents.mango_care import MangoCareEngine
from app.agents.recap_engine import CrossDomainRecapEngine, audit_recap_output, beijing_time
from app.auth import SupabaseBridge
from app.config import Settings
from app.llm import embedding_batch_size
from app.workers.memory_wake import MemoryWake
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService

logger = logging.getLogger(__name__)


class BackgroundWorkerOrchestrator:
    """Runs autonomous openJiuwen background cycles safely against Supabase's privacy ledger."""

    def __init__(
        self,
        settings: Settings,
        supabase: SupabaseBridge,
        memory: DualDomainMemoryService,
        consolidation: MemoryConsolidationService,
        recap: CrossDomainRecapEngine,
        advice: SelfEvolvingAdviceEngine,
        mango_care: MangoCareEngine,
    ) -> None:
        self._settings = settings
        self._supabase = supabase
        self._memory = memory
        # A 32-ticket page splits into 10+10+10+2 on DashScope v3. Keep
        # background pages aligned with the provider's document batch size.
        self._vector_page_size = 30 if embedding_batch_size(settings) == 10 else _VECTOR_CLAIM_LIMIT
        self._consolidation = consolidation
        self._recap = recap
        self._advice = advice
        self._mango_care = mango_care
        self.memory_wake = MemoryWake()
        self._scheduler_task: asyncio.Task[None] | None = None
        self.last_scheduler_success_at: datetime | None = None
        self._lock = asyncio.Lock()
        self._model_slots = asyncio.Semaphore(2)
        self._deletion_after: str | None = None

    async def _load_personal_style_playbook(self, owner_id: str) -> list[dict[str, Any]]:
        """Load owner-isolated personal style playbook rows gracefully (returns `[]` on error)."""
        uid = str(owner_id or "").strip()
        if not uid:
            return []
        try:
            rows = await self._supabase.rpc_as_admin(
                "get_personal_style_playbook",
                {"p_owner": uid},
            )
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
        except Exception as exc:
            logger.debug(
                "get_personal_style_playbook skipped for %s: %s",
                uid[:8],
                type(exc).__name__,
            )
        return []

    async def run_account_deletion_cycle(
        self,
        *,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute expired 7-day grace-period account deletions idempotently."""
        stats: dict[str, Any] = {"due": 0, "deleted": 0, "failed": 0}
        now_iso = (now or datetime.now(timezone.utc)).isoformat()
        # Failed rows remain due. Advance past them during this pass, then
        # revisit them on the next one. The DB still checks every deadline.
        params = {
            "select": "user_id", "scheduled_at": f"lte.{now_iso}",
            "order": "user_id.asc", "limit": "5",
        }
        if not dry_run and self._deletion_after:
            params["user_id"] = f"gt.{self._deletion_after}"
        try:
            due_rows = await self._supabase.select_as_admin("deletion_requests", params)
        except Exception as exc:
            logger.warning("Failed to inspect deletion_requests: %s", exc)
            return stats

        stats["due"] = len(due_rows)
        if dry_run:
            return stats

        for row in due_rows:
            uid = str(row.get("user_id") or "").strip()
            if not uid:
                continue
            try:
                await self._supabase.rpc_as_admin("execute_account_deletion", {"p_user": uid})
                await self._supabase.anonymize_auth_user(uid)
                await self._supabase.rpc_as_admin("complete_account_deletion", {"p_user": uid})
                stats["deleted"] += 1
            except Exception as exc:
                logger.warning("Account deletion execution failed for %s: %s", uid[:8], exc)
                stats["failed"] += 1
        self._deletion_after = due_rows[-1]["user_id"] if len(due_rows) == 5 else None
        return stats

    async def _prune_backlog(self, rpc: str, metric: str, stats: dict[str, Any]) -> None:
        # One transaction per call. A short page can expose more parents or
        # purge work, so only zero progress ends a pass early.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 8
        stats[metric] = 0
        for _ in range(30):
            if loop.time() >= deadline:
                break
            try:
                changed = await self._supabase.rpc_as_admin(rpc, {})
                if type(changed) is not int or changed < 0:
                    raise ValueError("Invalid maintenance count")
            except Exception as exc:
                logger.warning("%s stopped (%s)", rpc, type(exc).__name__)
                stats["errors"].append(f"{rpc}:{type(exc).__name__}")
                break
            if not changed:
                break
            stats[metric] += changed
            await asyncio.sleep(0.15)

    async def run_memory_cycle(
        self,
        *,
        part: str = "all",
        consolidate_hours: int | None = None,
        force_consolidate: bool = False,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "purged": 0,
            "deletions_due": 0,
            "deletions_done": 0,
            "shared_jobs_done": 0,
            "shared_jobs_failed": 0,
            "shared_batches_skipped": 0,
            "vector_synced": 0,
            "vector_unchanged": 0,
            "vector_pruned": 0,
            "cross_source_users": 0,
            "candidates_created": 0,
            "consolidation_skipped_reason": None,
            "errors": [],
        }

        # 0) Process expired 7-day account deletions first so vector sync prunes their embeddings too
        if part == "all" and hasattr(self._supabase, "select_as_admin") and hasattr(
            self._supabase, "anonymize_auth_user"
        ):
            del_res = await self.run_account_deletion_cycle(dry_run=dry_run, now=now)
            stats["deletions_due"] = del_res["due"]
            stats["deletions_done"] = del_res["deleted"]

        # Strictly read-only dry_run: zero DB mutations, zero job claims, zero LLM/embedding calls!
        if dry_run:
            stats["dry_run"] = True
            if part not in ("all", "cross_source"):
                return stats
            if not self._settings.llm_configured:
                stats["consolidation_skipped_reason"] = "llm_unconfigured"
            elif (
                not force_consolidate
                and self._settings.memory_consolidation_offpeak_only
                and not is_beijing_offpeak(now)
            ):
                stats["consolidation_skipped_reason"] = "outside_beijing_offpeak_window"
            else:
                try:
                    effective_hours = (
                        consolidate_hours
                        if consolidate_hours is not None
                        else self._settings.memory_consolidation_interval_hours
                    )
                    candidates = await self._supabase.rpc_as_admin(
                        "list_cross_source_candidates",
                        {
                            "p_hours": effective_hours,
                            "p_limit": 15,
                            "p_min_items": self._settings.memory_consolidation_min_items,
                            "p_min_chars": self._settings.memory_consolidation_min_chars,
                            "p_max_pending_candidates": self._settings.memory_consolidation_max_pending,
                        },
                    )
                    if isinstance(candidates, list):
                        stats["cross_source_users"] = len(candidates)
                except Exception as exc:
                    stats["errors"].append(f"candidates:{type(exc).__name__}")
            return stats

        if part in ("all", "maintenance"):
            # 1) Governance maintenance & purge
            try:
                await self._supabase.rpc_as_admin("maintain_memory_batch", {})
                purged = await self._supabase.rpc_as_admin("purge_memory_batch", {"p_limit": 100})
                if isinstance(purged, int):
                    stats["purged"] = purged
                if part == "maintenance":
                    # Give each backlog its own budget under the maintenance
                    # lease. Neither a large thread nor a failed page starves
                    # the other queue. Manual runs retain their single page.
                    await self._prune_backlog("prune_chat_backlog", "extra_chat_nodes_pruned", stats)
                    await self._prune_backlog("prune_retention_backlog", "extra_retention_changes", stats)
            except Exception as exc:
                logger.warning("maintain/purge memory batch skipped: %s", exc)
                stats["errors"].append(f"maintain:{type(exc).__name__}")

        if part in ("all", "extract"):
            # Each transaction handles one shared fact or retires a stale page.
            # The source, lease and evidence stay inside the database.
            for _ in range(3):
                try:
                    result = await self._supabase.rpc_as_admin("process_shared_extraction", {})
                except Exception as exc:
                    if part == "extract":
                        # The scheduler backs off this lane on transport errors.
                        raise
                    logger.warning("Shared extraction unavailable (%s)", type(exc).__name__)
                    stats["errors"].append(f"extract:{type(exc).__name__}")
                    break
                if not isinstance(result, dict) or len(result) != 1:
                    break
                if result.get("done") is True:
                    stats["shared_jobs_done"] += 1
                elif result.get("failed") is True:
                    # The database already recorded the failure and retry time.
                    stats["shared_jobs_failed"] += 1
                elif type(result.get("skipped")) is int and result["skipped"] > 0:
                    stats["shared_batches_skipped"] += 1
                else:
                    break

        if part in ("all", "vectors"):
            # 3) Drain a bounded batch of changes.
            try:
                sync_res = await self.sync_changes()
                stats["vector_synced"] = sync_res.get("synced", 0)
                stats["vector_unchanged"] = sync_res.get("unchanged", 0)
                stats["vector_pruned"] = sync_res.get("pruned", 0)
                stats["vector_stale_dropped"] = sync_res.get("stale_dropped", 0)
            except Exception as exc:
                logger.warning("pgvector ledger sync failed: %s", exc)
                stats["errors"].append(f"vector_sync:{type(exc).__name__}")

        if part not in ("all", "cross_source"):
            return stats

        # 4) Cross-source consolidation (every 3 days per user, Beijing off-peak night window 00:30-08:30 CST,
        #    unconsumed records only, min new activity gate, one structured comparison)
        if not self._settings.llm_configured:
            stats["consolidation_skipped_reason"] = "llm_unconfigured"
        elif (
            not force_consolidate
            and self._settings.memory_consolidation_offpeak_only
            and not is_beijing_offpeak(now)
        ):
            stats["consolidation_skipped_reason"] = "outside_beijing_offpeak_window"
        else:
            try:
                effective_hours = (
                    consolidate_hours
                    if consolidate_hours is not None
                    else self._settings.memory_consolidation_interval_hours
                )
                candidates = await self._supabase.rpc_as_admin(
                    "list_cross_source_candidates",
                    {
                        "p_hours": effective_hours,
                        "p_limit": 15,
                        "p_min_items": self._settings.memory_consolidation_min_items,
                        "p_min_chars": self._settings.memory_consolidation_min_chars,
                        "p_max_pending_candidates": self._settings.memory_consolidation_max_pending,
                    },
                )
                if isinstance(candidates, list):
                    stats["cross_source_users"] = len(candidates)
                    for user_bundle in candidates:
                        uid = str(user_bundle.get("user_id") or "")
                        if not uid:
                            continue
                        # Other owners' model calls can take minutes. A consent or
                        # revision captured at page selection may already be stale.
                        batch = {
                            "p_owner": uid,
                            "p_source_refs": user_bundle["source_refs"],
                            "p_existing_memory_refs": user_bundle["existing_memory_refs"],
                            "p_checkpoint": user_bundle["checkpoint"],
                        }
                        try:
                            if await self._supabase.rpc_as_admin(
                                "check_consolidation_batch", {**batch, "p_defer": False}
                            ) is not True:
                                stats["consolidation_stale"] = stats.get("consolidation_stale", 0) + 1
                                continue
                            memos = user_bundle.get("memos") or []
                            emotions = user_bundle.get("emotions") or []
                            chat_messages = [
                                item
                                for item in (user_bundle.get("chat_messages") or [])
                                if isinstance(item, dict)
                                and item.get("id")
                                and str(item.get("content") or "").strip()
                            ][:6]
                            existing_memories = user_bundle.get("existing_memories") or []
                            consolidate_kwargs: dict[str, Any] = {
                                "memos": memos,
                                "emotions": emotions,
                                "existing_memories": existing_memories,
                            }
                            if chat_messages:
                                consolidate_kwargs["chat_messages"] = chat_messages
                            # When the 25-row mutable portrait SQL window is full, expand with up to 8 hybrid-retrieved
                            # verified personal memories so older habits can still be compared cleanly.
                            mutable_existing_count = sum(
                                1
                                for item in existing_memories
                                if isinstance(item, dict) and item.get("read_only") is not True
                            )
                            if mutable_existing_count >= 25 and hasattr(
                                self._memory, "expand_personal_memories_for_consolidation"
                            ):
                                query_parts = [
                                    str(item.get("content") or "").strip()[:80]
                                    for item in (*memos, *emotions, *chat_messages)
                                    if isinstance(item, dict) and str(item.get("content") or "").strip()
                                ]
                                expansion_query = " ".join(query_parts)[:320]
                                scope_rel = (
                                    user_bundle.get("checkpoint", {}).get("scope")
                                    if isinstance(user_bundle.get("checkpoint"), dict)
                                    else None
                                )
                                try:
                                    expanded = await self._memory.expand_personal_memories_for_consolidation(
                                        query=expansion_query,
                                        user_id=uid,
                                        relationship_id=scope_rel,
                                        existing_memories=existing_memories,
                                        limit=8,
                                    )
                                except Exception as exc:
                                    logger.warning(
                                        "Consolidation comparison expansion skipped (%s)",
                                        type(exc).__name__,
                                    )
                                    expanded = []
                                if expanded:
                                    consolidate_kwargs["extra_existing_memories"] = expanded[:8]
                            res = await self._consolidation.consolidate(**consolidate_kwargs)
                            # The database checks the input and advances the cursor in one commit,
                            # including when a valid batch produces no new candidates.
                            created = await self._supabase.rpc_as_admin(
                                "finish_cross_source_memory_batch",
                                {**batch, "p_candidates": res.accepted_candidates},
                            )
                            if isinstance(created, int):
                                stats["candidates_created"] += created
                                stats["batches_completed"] = stats.get("batches_completed", 0) + 1
                                if user_bundle["checkpoint"].get("has_more"):
                                    stats["continuation"] = True
                        except Exception as exc:
                            err_text = str(exc)
                            if "STALE_CONTEXT" in err_text or getattr(exc, "code", "") == "STALE_CONTEXT":
                                logger.info(
                                    "Cross-source consolidation skipped (STALE_CONTEXT) for %s; watermark preserved",
                                    uid[:8],
                                )
                                stats["consolidation_stale"] = stats.get("consolidation_stale", 0) + 1
                            else:
                                logger.warning("Cross-source consolidation failed (%s)", type(exc).__name__)
                                stats["errors"].append(f"consolidate:{type(exc).__name__}")
                                with suppress(Exception):
                                    deferred = await self._supabase.rpc_as_admin(
                                        "check_consolidation_batch", {**batch, "p_defer": True}
                                    )
                                    if deferred is True:
                                        stats["batches_deferred"] = stats.get("batches_deferred", 0) + 1
            except Exception as exc:
                logger.warning("list_cross_source_candidates failed: %s", exc)
                stats["errors"].append(f"candidates:{type(exc).__name__}")

        return stats

    async def run_recap_cycle(self, *, dry_run: bool = False) -> dict[str, Any]:
        stats: dict[str, Any] = {"done": 0, "skipped": 0, "failed": 0}
        if dry_run:
            stats["dry_run"] = True
            if hasattr(self._supabase, "select_as_admin"):
                try:
                    pending = await self._supabase.select_as_admin(
                        "review_jobs",
                        {"select": "id", "status": "eq.pending", "limit": "50"},
                    )
                    stats["pending_jobs"] = len(pending)
                except Exception:
                    stats["pending_jobs"] = None
            return stats
        if not self._settings.llm_configured:
            return stats

        for _ in range(2):
            claimed = await self._supabase.rpc_as_admin("claim_review_job", {})
            if not isinstance(claimed, dict) or not claimed.get("id"):
                break
            job_id = str(claimed["id"])
            token = str(claimed["token"])
            try:
                ctx = await self._supabase.rpc_as_admin(
                    "review_job_context", {"jid": job_id, "token": token}
                )
                records = ctx.get("records") or []
                scope = str(ctx.get("scope") or "memo")
                gate = ctx.get("gate") if isinstance(ctx.get("gate"), dict) else None
                local_ok, valid_count, _ = evaluate_recap_record_gate(
                    records,
                    min_records=self._settings.recap_min_records,
                    min_chars=self._settings.recap_min_chars,
                )
                gate_ok = True
                if gate and gate.get("eligible") is False:
                    g_count = gate.get("valid_records")
                    g_chars = gate.get("valid_chars")
                    gate_ok = (
                        type(g_count) is int
                        and type(g_chars) is int
                        and g_count >= 2
                        and g_chars >= 180
                    )
                if not records or not gate_ok or not local_ok:
                    await self._supabase.rpc_as_admin(
                        "finish_review_job",
                        {
                            "jid": job_id,
                            "token": token,
                            "result": None,
                            "item_count": 0,
                            "rids": ctx.get("relationship_ids") or [],
                        },
                    )
                    stats["skipped"] += 1
                    continue

                prev_review = ctx.get("previous_review")
                prev_list = [prev_review] if isinstance(prev_review, dict) else []
                memos = records if scope == "memo" else []
                emotions = records if scope == "emotion" else []
                # This RPC revalidates the entire snapshot directly before
                # dispatch. Never fall back to a superseded primary context.
                enrich = await self._supabase.rpc_as_admin(
                    "review_job_cross_domain_enrichment",
                    {"p_job": job_id, "p_token": token},
                )
                if not isinstance(enrich, dict):
                    raise ValueError("Invalid review enrichment")
                comp_scope = enrich.get("companion_scope")
                comp_records = enrich.get("companion_records") or []
                if enrich.get("companion_allowed") is True and isinstance(comp_records, list):
                    if comp_scope == "emotion":
                        emotions = comp_records
                    elif comp_scope == "memo":
                        memos = comp_records
                multi_prev = enrich.get("previous_reviews") or []
                if isinstance(multi_prev, list) and multi_prev:
                    prev_list = multi_prev[:12]

                uid = str(
                    claimed.get("owner_id")
                    or claimed.get("user_id")
                    or ctx.get("owner_id")
                    or ctx.get("user_id")
                    or enrich.get("owner_id")
                    or enrich.get("user_id")
                    or ""
                ).strip()
                if not uid and hasattr(self._supabase, "select_as_admin"):
                    try:
                        owner_rows = await self._supabase.select_as_admin(
                            "review_jobs",
                            {"select": "owner_id", "id": f"eq.{job_id}", "limit": "1"},
                        )
                        if (
                            isinstance(owner_rows, list)
                            and owner_rows
                            and isinstance(owner_rows[0], dict)
                        ):
                            uid = str(owner_rows[0].get("owner_id") or "").strip()
                    except Exception as exc:
                        logger.debug(
                            "review_jobs owner_id lookup skipped for %s: %s",
                            job_id[:8],
                            type(exc).__name__,
                        )

                style_loader = getattr(self, "_load_personal_style_playbook", None)
                if uid:
                    style_playbook = (
                        await style_loader(uid)
                        if callable(style_loader)
                        else await BackgroundWorkerOrchestrator._load_personal_style_playbook(self, uid)
                    )
                else:
                    style_playbook = []

                recap_res = await self._recap.generate_recap(
                    scope=scope,
                    period_label=(f"北京时间 {beijing_time(ctx.get('period_start'))} 至 "
                                  f"{beijing_time(ctx.get('period_end'))}（不含结束时刻）"),
                    memos=memos,
                    emotions=emotions,
                    previous_reviews=prev_list,
                    confirmed_memories=ctx.get("confirmed_memories") or [],
                    style_playbook=style_playbook,
                )
                letter = recap_res.letter
                summary_text = assemble_recap_summary(
                    str(letter.get("summary") or ""),
                    connections=[
                        str(c).strip()
                        for c in (letter.get("cross_domain_connections") or [])
                        if str(c).strip()
                    ],
                    trend=str(letter.get("longitudinal_trend") or ""),
                )
                result_payload = {
                    "title": str(letter.get("title") or "最近的小回顾")[:40],
                    "summary": summary_text[:1800],
                    "advice": str(letter.get("advice") or "")[:180],
                }
                if not audit_recap_output(result_payload).passed:
                    raise PermissionError("RECAP_OUTPUT_BLOCKED")
                await self._supabase.rpc_as_admin(
                    "finish_review_job",
                    {
                        "jid": job_id,
                        "token": token,
                        "result": result_payload,
                        "item_count": valid_count or len(records),
                        "rids": ctx.get("relationship_ids") or [],
                    },
                )
                stats["done"] += 1
            except Exception as exc:
                err_text = str(exc)
                if isinstance(exc, PermissionError) or "RECAP_OUTPUT_BLOCKED" in err_text:
                    fail_code = "RECAP_OUTPUT_BLOCKED"
                elif "RECAP_SCHEMA_INVALID" in err_text:
                    fail_code = "RECAP_SCHEMA_INVALID"
                elif isinstance(exc, SupabaseRpcError) and exc.code:
                    fail_code = exc.code
                else:
                    fail_code = "MODEL_UNAVAILABLE"
                logger.warning("recap job %s failed: %s (%s)", job_id[:8], type(exc).__name__, fail_code)
                try:
                    await self._supabase.rpc_as_admin(
                        "fail_review_job",
                        {"jid": job_id, "token": token, "code": fail_code},
                    )
                except Exception:
                    pass
                stats["failed"] += 1

        return stats

    async def run_advice_cycle(self, *, dry_run: bool = False) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "published": 0, "skipped": 0, "failed": 0, "claim_attempts": 0, "empty_claims": 0,
        }
        if dry_run:
            stats["dry_run"] = True
            try:
                due = await self._supabase.rpc_as_admin("worker_due", {})
                if isinstance(due, dict):
                    stats["pending_jobs"] = 1 if due.get("advice") else 0
            except Exception:
                pass
            return stats
        if not self._settings.llm_configured:
            return stats

        for _ in range(2):
            claimed = await self._supabase.rpc_as_admin("claim_advice_job", {"p_limit": 10})
            stats["claim_attempts"] += 1
            if not isinstance(claimed, dict) or not claimed.get("id"):
                stats["empty_claims"] += 1
                break
            job_id = str(claimed["id"])
            token = str(claimed["token"])
            params = {"p_job": job_id, "p_token": token}
            try:
                ctx = await self._supabase.rpc_as_admin("advice_job_context", params)
                emotions = ctx.get("emotions") or []
                rel_id = str(claimed.get("relationship_id") or "").strip()
                if not rel_id:
                    raise ValueError("Missing advice relationship_id")
                signals = [
                    f"{e.get('mood') or ''}: {e.get('content') or ''}".strip(": ")
                    for e in emotions
                    if isinstance(e, dict)
                ]
                if len(signals) != len(emotions) or not all(signals):
                    raise ValueError("INVALID_ADVICE_BATCH")
                # The snapshot still fences both the dispatch and publication.
                # Shared records are only consulted locally for action exclusions.
                enrichment = await self._supabase.rpc_as_admin("advice_job_enrichment", params)
                if not isinstance(enrichment, dict) or not isinstance(enrichment.get("ace_playbook"), list):
                    raise ValueError("INVALID_ADVICE_ENRICHMENT")
                recipient_id = str(UUID(enrichment["recipient_id"]))
                prefer_brief = ctx.get("recipient_tone") == "brief" or any(
                    isinstance(fb, dict) and fb.get("feedback") == "not_helpful" and fb.get("reason") == "offensive"
                    for fb in (enrichment.get("recent_feedback") or [])[:4]
                )

                gen = await self._advice.generate_advice(
                    relationship_id=rel_id,
                    recipient_id=recipient_id,
                    ace_playbook=enrichment["ace_playbook"],
                    sender_private_signals=signals,
                    private_note_texts=[str(e.get("content") or "") for e in emotions],
                    before_dispatch=partial(self._supabase.rpc_as_admin, "check_advice_dispatch", params),
                    shared_memories=(enrichment.get("shared_memories") or [])[:6],
                    sender_preferences=enrichment.get("sender_preferences"),
                    sender_memories=enrichment.get("sender_memories"),
                    recent_titles=enrichment.get("recent_titles"),
                    prefer_brief=prefer_brief,
                    allowed_actions=ctx.get("allowed_actions"),
                    relationship_type=ctx.get("relationship_type"),
                    now=datetime.now(BEIJING_TZ),
                )
                if gen.privacy_audit.get("passed") is not True:
                    raise PermissionError("ADVICE_PRIVACY_BLOCKED")
                adv = gen.advice
                should_suggest = bool(adv.get("should_suggest"))
                category = str(adv.get("category") or "none")
                applied_rule_ids = [
                    str(r).strip() for r in (adv.get("applied_rule_ids") or []) if str(r).strip()
                ][:6]
                if not should_suggest or category == "none":
                    await self._supabase.rpc_as_admin(
                        "publish_evolved_relationship_advice",
                        {
                            **params,
                            "p_action": "none",
                            "p_title": "",
                            "p_body": "",
                            "p_applied_rule_ids": [],
                        },
                    )
                    stats["skipped"] += 1
                    continue

                published = await self._supabase.rpc_as_admin(
                    "publish_evolved_relationship_advice",
                    {
                        **params,
                        "p_action": category,
                        "p_title": str(adv.get("title") or "一份轻轻的关心")[:40],
                        "p_body": str(adv.get("suggestion") or "")[:500],
                        "p_applied_rule_ids": applied_rule_ids,
                    },
                )
                if published:
                    stats["published"] += 1
                else:
                    stats["skipped"] += 1
            except Exception as exc:
                logger.warning("advice job %s failed: %s", job_id[:8], type(exc).__name__)
                try:
                    await self._supabase.rpc_as_admin("fail_advice_job", params)
                except Exception:
                    pass
                stats["failed"] += 1

        logger.info(
            "Advice claims attempts=%d empty=%d", stats["claim_attempts"], stats["empty_claims"]
        )
        return stats

    async def run_mango_care_cycle(
        self,
        *,
        cooldown_hours: int | None = None,
        eval_cooldown_hours: int | None = None,
        dry_run: bool = False,
        force: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "evaluated": 0,
            "sent": 0,
            "would_send": 0,
            "skipped": 0,
            "failed": 0,
            "eligible_users": 0,
            "skipped_reason": None,
            "cards": [],
        }
        if not self._settings.llm_configured:
            stats["skipped_reason"] = "llm_unconfigured"
            return stats
        if not force and not is_beijing_mango_window(self._settings.mango_care_window_hour_set, now):
            stats["skipped_reason"] = "outside_care_window"
            return stats

        effective_cooldown = (
            cooldown_hours if cooldown_hours is not None else self._settings.mango_care_cooldown_hours
        )
        effective_eval_cooldown = (
            eval_cooldown_hours
            if eval_cooldown_hours is not None
            else self._settings.mango_care_eval_cooldown_hours
        )
        candidates = await self._supabase.rpc_as_admin(
            "list_mango_care_candidates",
            {
                "p_cooldown_hours": effective_cooldown,
                "p_eval_cooldown_hours": effective_eval_cooldown,
                "p_limit": 5,
            },
        )
        if not isinstance(candidates, list):
            return stats

        stats["eligible_users"] = len(candidates)

        # Strictly read-only dry_run: report eligible count without calling LLM or leaking card text
        if dry_run:
            stats["dry_run"] = True
            return stats

        for ticket in candidates:
            uid = str(ticket.get("user_id") or "")
            if not uid:
                continue
            try:
                # No queue entry holds source text. A later user can revoke access
                # while an earlier user's model call is still running.
                check = {
                    "p_owner": uid,
                    "p_relationship": ticket["relationship_id"],
                    "p_source_watermark": ticket["source_watermark"],
                    "p_source_refs": ticket["source_refs"],
                    "p_cooldown_hours": effective_cooldown,
                    "p_eval_cooldown_hours": effective_eval_cooldown,
                }
                cand = await self._supabase.rpc_as_admin("read_mango_care_candidate", check)
                if not cand:
                    stats["skipped"] += 1
                    continue
                stats["evaluated"] += 1
                style_loader = getattr(self, "_load_personal_style_playbook", None)
                style_playbook = (
                    await style_loader(uid)
                    if callable(style_loader)
                    else await BackgroundWorkerOrchestrator._load_personal_style_playbook(self, uid)
                )
                decision = await self._mango_care.evaluate(
                    recent_emotions=cand.get("recent_emotions") or [],
                    open_todos=cand.get("open_todos") or [],
                    recent_cards=cand.get("recent_cards") or [],
                    personal_preferences=cand.get("personal_preferences") or [],
                    confirmed_memories=cand.get("confirmed_memories") or [],
                    style_playbook=style_playbook,
                    now=now,
                )
                if not decision.should_send:
                    stats["skipped"] += 1
                    await self._supabase.rpc_as_admin("mark_mango_care_evaluated", check)
                    continue
                card_id = await self._supabase.rpc_as_admin(
                    "send_mango_care_card",
                    {
                        "p_user": uid,
                        "p_kind": decision.kind,
                        "p_content": decision.content,
                        "p_source_refs": cand.get("source_refs") or [],
                        "p_relationship": cand["relationship_id"],
                        "p_source_watermark": cand["source_watermark"],
                        "p_cooldown_hours": effective_cooldown,
                        "p_eval_cooldown_hours": effective_eval_cooldown,
                    },
                )
                # Do not log generated user-facing care text into server logs
                stats["sent"] += 1
                stats["cards"].append(
                    {
                        "user_id": uid[:8],
                        "card_id": str(card_id),
                        "kind": decision.kind,
                    }
                )
            except Exception as exc:
                logger.warning("Mango care evaluation failed for %s: %s", uid[:8], type(exc).__name__)
                stats["failed"] += 1
                stats["skipped"] += 1

        return stats

    async def run_tasks(
        self,
        tasks: list[str] | None = None,
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        selected = tasks or ["memory", "recap", "advice", "mango_care"]
        async with self._lock:
            results: dict[str, Any] = {}
            if dry_run:
                if "memory" in selected:
                    results["memory"] = await self.run_memory_cycle(
                        force_consolidate=force, dry_run=True
                    )
                if "recap" in selected:
                    results["recap"] = await self.run_recap_cycle(dry_run=True)
                if "advice" in selected:
                    results["advice"] = await self.run_advice_cycle(dry_run=True)
                if "mango_care" in selected:
                    results["mango_care"] = await self.run_mango_care_cycle(
                        dry_run=True, force=force
                    )
                return results
            async with self._model_slots:
                if "memory" in selected:
                    results["memory"] = await self.run_memory_cycle(
                        force_consolidate=force, dry_run=False
                    )
                if "recap" in selected:
                    results["recap"] = await self.run_recap_cycle(dry_run=False)
                if "advice" in selected:
                    results["advice"] = await self.run_advice_cycle(dry_run=False)
                if "mango_care" in selected:
                    results["mango_care"] = await self.run_mango_care_cycle(
                        dry_run=False, force=force
                    )
            return results

    async def _mark_review_runtime_ready(self) -> bool:
        """Sync the review toggle gate and report whether the control-plane write succeeded."""
        try:
            await self._supabase.rpc_as_admin(
                "set_review_runtime_ready",
                {"p_ready": self._settings.enable_background_workers and self._settings.llm_configured},
            )
            return True
        except Exception as exc:
            logger.debug("set_review_runtime_ready skipped: %s", exc)
            return False

    async def sync_changes(self, user_id: str | None = None) -> dict[str, int]:
        if self._memory.vector_backend == "lexical_only":
            return {"synced": 0, "unchanged": 0, "pruned": 0, "claimed": 0}
        if self._memory.vector_backend != "pgvector":
            entries, complete = await fetch_all_confirmed_memories_for_vectors(self._supabase, user_id=user_id)
            return await self._memory.sync_ledger_vectors(
                entries, prune_missing=complete and user_id is None,
                revalidate_fn=make_memory_version_revalidator(self._supabase),
            )
        changes = await self._supabase.rpc_as_admin(
            "claim_vector_changes",
            {"p_user": user_id, "p_limit": _VECTOR_CLAIM_LIMIT if user_id is not None else self._vector_page_size},
        )
        if not changes:
            return {"synced": 0, "unchanged": 0, "pruned": 0, "claimed": 0}
        valid = [row for row in changes if row.get("version") is not None]
        invalid = [row["id"] for row in changes if row.get("version") is None]
        result = await self._memory.sync_ledger_vectors(
            valid, prune_missing=False, invalid_ids=invalid,
        )
        result["claimed"] = len(changes)
        # Never acknowledge an incomplete embedding response. Timed-out claims
        # become available again. Replayed successes are skipped by fingerprint.
        if result["synced"] + result["unchanged"] + result["stale_dropped"] == len(valid):
            await self._supabase.rpc_as_admin("ack_vector_changes", {"p_tickets": [x["ticket"] for x in changes]})
        return result

    async def _lane(self, name: str, force: bool = False) -> dict[str, Any]:
        if name in ("recap", "advice"):
            async with self._model_slots:
                return await (self.run_recap_cycle() if name == "recap" else self.run_advice_cycle())
        if name == "vectors":
            return await self.sync_changes()
        if name == "extract":
            return await self.run_memory_cycle(part=name)
        lease = {"p_task": name, "p_token": str(uuid4())}
        if not await self._supabase.rpc_as_admin("worker_lease", {**lease, "p_seconds": 1800}):
            return {}
        try:
            async with asyncio.timeout(1700):
                if name == "deletion":
                    return await self.run_account_deletion_cycle()
                if name == "maintenance":
                    result = await self.run_memory_cycle(part=name)
                    if self._memory.vector_backend == "pgvector":
                        await self._supabase.rpc_as_admin("recheck_vector_window", {})
                    return result
                async with self._model_slots:
                    if name == "mango":
                        return await self.run_mango_care_cycle(force=force)
                    return await self.run_memory_cycle(part=name, force_consolidate=force)
        finally:
            with suppress(Exception):
                await self._supabase.rpc_as_admin("worker_lease", {**lease, "p_seconds": 0})

    async def _drain(self, name: str) -> None:
        # Do not reserve batches of model jobs in advance. Each RPC checks its
        # lease, window and consent again. Yield between batches for fairness.
        deadline = asyncio.get_running_loop().time() + (1500 if name == "cross_source" else 45)
        while True:
            if name == "cross_source":
                budget = asyncio.timeout_at(deadline)
                try:
                    async with budget:
                        result = await self._lane(name)
                except TimeoutError:
                    if budget.expired():
                        break
                    raise
            else:
                result = await self._lane(name)
            full = (
                (name == "vectors" and result.get("claimed", 0) == self._vector_page_size)
                or (name == "extract" and sum(result.get(k, 0) for k in (
                    "shared_jobs_done", "shared_jobs_failed", "shared_batches_skipped",
                )) == 3)
                # A partial failure should not block the rest of the queue.
                # If every row fails, wait until the next scheduler tick.
                or (name == "deletion" and result.get("due") == 5 and result.get("deleted", 0) > 0)
                or (name == "cross_source"
                    and (result.get("batches_completed", 0) or result.get("batches_deferred", 0))
                    and (result.get("cross_source_users", 0) >= 15 or result.get("continuation")))
                or (name in ("advice", "recap") and not result.get("failed")
                    and sum(result.get(k, 0) for k in ("done", "published", "skipped")) >= 2)
                or (
                    name == "mango"
                    and not result.get("skipped_reason")
                    and result.get("failed", 0) < 5
                    and (
                        result.get("evaluated", 0) > 0
                        or result.get("sent", 0) > 0
                        or len(result.get("cards") or []) > 0
                    )
                    and max(
                        len(result.get("cards") or []) + result.get("skipped", 0),
                        result.get("sent", 0) + result.get("skipped", 0),
                        result.get("evaluated", 0),
                        result.get("eligible_users", 0),
                    ) >= 5
                )
            )
            if not full or asyncio.get_running_loop().time() >= deadline:
                break
            # Yield to foreground writes after three single-fact transactions.
            await asyncio.sleep(0.015 if name == "extract" else 0.15)

    async def _schedule(self) -> None:
        listener = None
        if self._settings.memory_wake_enabled and self._settings.database_url:
            listener = asyncio.create_task(
                self.memory_wake.listen(self._settings.database_url), name="memory-listener"
            )
        try:
            await self._poll_queues(use_hints=listener is not None)
        finally:
            if listener is not None:
                listener.cancel()
                await asyncio.gather(listener, return_exceptions=True)

    async def _poll_queues(self, *, use_hints: bool) -> None:
        await asyncio.sleep(15)
        loop = asyncio.get_running_loop()
        interval = max(5, self._settings.worker_interval_minutes) * 60
        pending: dict[str, asyncio.Task[None]] = {}
        general_at = maintenance_at = mango_at = 0.0
        retry_at: dict[str, float] = {}

        async def run(name: str) -> None:
            try:
                if (name == "vectors" and self._memory.vector_backend == "pgvector"
                        and self._vector_page_size < _VECTOR_CLAIM_LIMIT):
                    # Let a short ongoing extraction finish before claiming
                    # tickets. A timeout must not cancel the extraction. Wait
                    # only once per drain and never on the per-user path.
                    extracting = pending.get("extract")
                    if extracting is not None and not extracting.done():
                        await asyncio.wait((extracting,), timeout=_VECTOR_COALESCE_SECONDS)
                await self._drain(name)
            except Exception as exc:
                if name in _QUEUE_LANES:
                    retry_at[name] = loop.time() + _GENERAL_POLL_SECONDS
                logger.warning("Worker %s failed (%s)", name, type(exc).__name__)

        try:
            while True:
                delay = _IDLE_POLL_SECONDS
                try:
                    # Keep advice and review scans on their original cadence.
                    general = loop.time() >= general_at
                    probe = "worker_due" if general else "memory_worker_due"
                    # Clear before the snapshot. A commit during the RPC must
                    # still interrupt the next idle wait.
                    self.memory_wake.signal.clear()
                    due = await self._supabase.rpc_as_admin(probe, {})
                    now = loop.time()
                    # Only PostgreSQL consumers acknowledge database tickets.
                    # An in-memory store is refreshed on its own periodic clock.
                    if self._memory.vector_backend != "pgvector":
                        due["vectors"] = False
                    if general and now >= maintenance_at:
                        logger.info("Advice oldest_pending_seconds=%s", due.get("advice_oldest_pending_seconds"))
                        if await self._mark_review_runtime_ready():
                            self.last_scheduler_success_at = datetime.now(timezone.utc)
                        due["maintenance"] = True
                        due["cross_source"] = True
                        if self._memory.vector_backend == "in_memory_vector":
                            due["vectors"] = True
                        maintenance_at = now + interval
                    if general and now >= mango_at and is_beijing_mango_window(self._settings.mango_care_window_hour_set):
                        due["mango"] = True
                        mango_at = now + 300
                    # An extraction can create a vector ticket just after this
                    # snapshot. Follow up soon, without accelerating other jobs.
                    for name in ("deletion", "advice", "recap", "extract", "vectors", "maintenance", "cross_source", "mango"):
                        if not due.get(name) or now < retry_at.get(name, 0):
                            continue
                        if name in _QUEUE_LANES:
                            delay = _BUSY_POLL_SECONDS
                        elif not general:
                            continue
                        if name not in pending or pending[name].done():
                            pending[name] = asyncio.create_task(run(name), name="worker-" + name)
                    if general:
                        general_at = now + _GENERAL_POLL_SECONDS
                    delay = max(_BUSY_POLL_SECONDS, min(delay, general_at - now))
                except Exception as exc:
                    delay = _GENERAL_POLL_SECONDS
                    logger.warning("Worker scheduler tick failed (%s)", type(exc).__name__)
                # Keep busy batches intact and never shorten an error backoff.
                if use_hints and _BUSY_POLL_SECONDS < delay <= _IDLE_POLL_SECONDS:
                    await self.memory_wake.wait_idle(delay)
                else:
                    await asyncio.sleep(delay)
        finally:
            for task in pending.values():
                task.cancel()
            await asyncio.gather(*pending.values(), return_exceptions=True)

    async def start_scheduler(self) -> None:
        if not self._settings.supabase_configured:
            return
        if self._scheduler_task is not None and not self._scheduler_task.done():
            return
        if not self._settings.enable_background_workers:
            # Publish the disabled state without gating process startup on Supabase.
            self._scheduler_task = asyncio.create_task(self._mark_review_runtime_ready())
            return

        self._scheduler_task = asyncio.create_task(self._schedule())

    async def stop_scheduler(self) -> None:
        if self._scheduler_task is not None:
            self._scheduler_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._scheduler_task
            self._scheduler_task = None
