"""Background Worker Orchestrator wiring all 4 openJiuwen autonomous engines to Supabase.

Strictly background-only (zero user-facing trigger buttons):
1. `memory`:
   - Maintains/purges memory governance batches
   - Processes queued shared-fact / daily memory jobs
   - Syncs ALL active confirmed memories into `private.openjiuwen_memory_vectors` (pgvector)
     and prunes revoked/forgotten vectors
   - Runs `MemoryConsolidationService` (`openjiuwen.Model + MemUpdateChecker`) across
     consented `personal_items` + `private_notes` + `agent_messages` and indexes newly
     distilled personal semantic memories into pgvector
2. `recap`:
   - Claims due `review_jobs` -> runs `CrossDomainRecapEngine` (`openjiuwen.Workflow + TiktokenCounter`)
     -> validates with `PrivacyFirewallRail` -> commits via `finish_review_job`
3. `advice`:
   - Claims due `advice_jobs` -> runs `SelfEvolvingAdviceEngine` (`ACEMemory + PrivacyFirewallRail`)
     -> publishes dynamic privacy-audited advice via `publish_evolved_relationship_advice`
4. `mango_care`:
   - Checks Mango companion-space users past cooldown (48h) -> evaluates recent mood/todo/chat
     signals via `MangoCareEngine` -> delivers warm note or 1-tap relaxation invitation via
     `send_mango_care_card`
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

BEIJING_TZ = timezone(timedelta(hours=8))


def is_beijing_offpeak(now: datetime | None = None) -> bool:
    """Return True during DeepSeek's official off-peak discount window (00:30-08:30 CST / 16:30-00:30 UTC)."""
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
    max_pages: int = 20,
) -> tuple[list[dict[str, Any]], bool]:
    """Paginate through confirmed active memories (all users or a single user when `user_id` is set).

    Returns `(items, complete)` where `complete=False` signals the caller NOT to prune missing IDs.
    """
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    offset = 0
    for _ in range(max_pages):
        params: dict[str, Any] = {"p_limit": page_size, "p_offset": offset}
        if user_id:
            params["p_user"] = user_id
        try:
            batch = await supabase.rpc_as_admin(
                "list_confirmed_memories_for_vectors",
                params,
            )
        except Exception:
            if offset == 0:
                # Backward-compatible fallback for older DBs before migration 073/074
                fallback_params: dict[str, Any] = {"p_limit": page_size}
                batch = await supabase.rpc_as_admin(
                    "list_confirmed_memories_for_vectors",
                    fallback_params,
                )
                if isinstance(batch, list):
                    if user_id:
                        batch = [
                            row
                            for row in batch
                            if str(row.get("owner_id") or "") == user_id
                        ]
                    return batch, (not user_id and len(batch) < page_size)
                return [], False
            raise
        if not isinstance(batch, list):
            return collected, False
        for row in batch:
            mid = str(row.get("id") or "")
            if mid and mid in seen_ids:
                continue
            if mid:
                seen_ids.add(mid)
            collected.append(row)
        if len(batch) < page_size:
            return collected, True
        offset += page_size
    return collected, False

from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.agents.mango_care import MangoCareEngine
from app.agents.recap_engine import CrossDomainRecapEngine
from app.auth import SupabaseBridge
from app.config import Settings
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
        self._consolidation = consolidation
        self._recap = recap
        self._advice = advice
        self._mango_care = mango_care
        self._scheduler_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    async def run_account_deletion_cycle(
        self,
        *,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute expired 7-day grace-period account deletions idempotently."""
        stats: dict[str, Any] = {"due": 0, "deleted": 0, "failed": 0}
        now_iso = (now or datetime.now(timezone.utc)).isoformat()
        try:
            due_rows = await self._supabase.select_as_admin(
                "deletion_requests",
                {"select": "user_id", "scheduled_at": f"lte.{now_iso}", "limit": "5"},
            )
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
        return stats

    async def run_memory_cycle(
        self,
        *,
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
            "vector_synced": 0,
            "vector_unchanged": 0,
            "vector_pruned": 0,
            "cross_source_users": 0,
            "candidates_created": 0,
            "consolidation_skipped_reason": None,
            "errors": [],
        }

        # 0) Process expired 7-day account deletions first so vector sync prunes their embeddings too
        if hasattr(self._supabase, "select_as_admin") and hasattr(
            self._supabase, "anonymize_auth_user"
        ):
            del_res = await self.run_account_deletion_cycle(dry_run=dry_run, now=now)
            stats["deletions_due"] = del_res["due"]
            stats["deletions_done"] = del_res["deleted"]

        # Strictly read-only dry_run: zero DB mutations, zero job claims, zero LLM/embedding calls!
        if dry_run:
            stats["dry_run"] = True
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

        # 1) Governance maintenance & purge
        try:
            await self._supabase.rpc_as_admin("maintain_memory_batch", {})
            purged = await self._supabase.rpc_as_admin("purge_memory_batch", {"p_limit": 100})
            if isinstance(purged, int):
                stats["purged"] = purged
        except Exception as exc:
            logger.warning("maintain/purge memory batch skipped: %s", exc)
            stats["errors"].append(f"maintain:{type(exc).__name__}")

        # 2) Drain deterministic shared-fact extraction jobs if queued
        for _ in range(3):
            try:
                claimed = await self._supabase.rpc_as_admin("claim_extraction_job", {})
                if not isinstance(claimed, dict) or not claimed.get("id"):
                    break
                params = {"p_event": claimed["id"], "p_token": claimed["token"]}
                try:
                    ctx = await self._supabase.rpc_as_admin("extraction_job_context", params)
                    if ctx.get("scope") == "shared" and ctx.get("job_kind") == "extract":
                        records = ctx.get("records") or []
                        root = next(
                            (r for r in records if r.get("source_id") == ctx.get("root_id")),
                            None,
                        )
                        if root and root.get("content"):
                            plan = {
                                "operation": "ADD",
                                "type": "shared_fact",
                                "concise_content": str(root["content"]),
                                "factual_basis": [
                                    {
                                        "source_id": root["source_id"],
                                        "quote": str(root["content"])[:160],
                                    }
                                ],
                                "context_tag": "joint_fact",
                                "confidence": 1,
                                "potential_validity_days": 180,
                            }
                            await self._supabase.rpc_as_admin(
                                "finish_extraction_job", {**params, "p_plan": plan}
                            )
                            stats["shared_jobs_done"] += 1
                            continue
                    await self._supabase.rpc_as_admin(
                        "fail_extraction_job", {**params, "p_code": "DAILY_JOB_REQUIRED"}
                    )
                except Exception:
                    await self._supabase.rpc_as_admin(
                        "fail_extraction_job", {**params, "p_code": "MODEL_UNAVAILABLE"}
                    )
            except Exception as exc:
                logger.warning("claim_extraction_job loop error: %s", exc)
                break

        # 3) Incrementally sync ALL active confirmed memories (paginated) & prune revoked vectors
        try:
            active_mems, complete = await fetch_all_confirmed_memories_for_vectors(self._supabase)
            sync_res = await self._memory.sync_ledger_vectors(
                active_mems,
                prune_missing=complete,
                revalidate_fn=make_memory_version_revalidator(self._supabase),
            )
            stats["vector_synced"] = sync_res.get("synced", 0)
            stats["vector_unchanged"] = sync_res.get("unchanged", 0)
            stats["vector_pruned"] = sync_res.get("pruned", 0)
            stats["vector_stale_dropped"] = sync_res.get("stale_dropped", 0)
        except Exception as exc:
            logger.warning("pgvector ledger sync failed: %s", exc)
            stats["errors"].append(f"vector_sync:{type(exc).__name__}")

        # 4) Cross-source consolidation (every 3 days per user, Beijing off-peak night window 00:30-08:30 CST,
        #    unconsumed records only, min new activity gate, MemUpdateChecker whitelist dedup)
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
                        try:
                            res = await self._consolidation.consolidate(
                                user_id=uid,
                                memos=user_bundle.get("memos") or [],
                                emotions=user_bundle.get("emotions") or [],
                                chat_messages=user_bundle.get("chat_messages") or [],
                                existing_memories=user_bundle.get("existing_memories") or [],
                                ingest_to_ltm=False,
                            )
                            # MemUpdateChecker returns a whitelist of ADD items; when checker ran,
                            # strictly persist only accepted_candidates so redundant items are dropped.
                            fresh = (
                                res.accepted_candidates
                                if res.checker_ran
                                else (res.accepted_candidates or res.candidates)
                            )
                            existing_memory_refs = user_bundle.get("existing_memory_refs")
                            if existing_memory_refs is None:
                                existing_memory_refs = [
                                    {"id": m["id"], "version": m["version"]}
                                    for m in (user_bundle.get("existing_memories") or [])
                                    if isinstance(m, dict) and m.get("id") and m.get("version") is not None
                                ]
                            # Always validate the full source + existing-memory snapshot atomically
                            # (even when `fresh` is empty). If the DB raises STALE_CONTEXT, keep the
                            # original watermark untouched so remaining valid sources are not skipped.
                            created = await self._supabase.rpc_as_admin(
                                "upsert_cross_source_memory_candidates",
                                {
                                    "p_owner": uid,
                                    "p_candidates": fresh or [],
                                    "p_source_refs": user_bundle.get("source_refs") or [],
                                    "p_existing_memory_refs": existing_memory_refs,
                                },
                            )
                            if isinstance(created, int):
                                stats["candidates_created"] += created
                            # Snapshot stayed valid -> safe to advance watermark
                            await self._supabase.rpc_as_admin(
                                "mark_cross_source_consolidated",
                                {
                                    "p_owner": uid,
                                    "p_source_watermark": user_bundle.get("source_watermark"),
                                },
                            )
                        except Exception as exc:
                            err_text = str(exc)
                            if "STALE_CONTEXT" in err_text or getattr(exc, "code", "") == "STALE_CONTEXT":
                                logger.info(
                                    "Cross-source consolidation skipped (STALE_CONTEXT) for %s; watermark preserved",
                                    uid[:8],
                                )
                                stats["consolidation_stale"] = stats.get("consolidation_stale", 0) + 1
                            else:
                                logger.warning("Cross-source consolidation failed for %s: %s", uid[:8], exc)
                                stats["errors"].append(f"consolidate:{type(exc).__name__}")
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
                if not records:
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
                # Enrich with consent-gated companion domain records + up to 4 past reviews
                try:
                    enrich = await self._supabase.rpc_as_admin(
                        "review_job_cross_domain_enrichment",
                        {"p_job": job_id, "p_token": token},
                    )
                    if isinstance(enrich, dict):
                        comp_scope = enrich.get("companion_scope")
                        comp_records = enrich.get("companion_records") or []
                        if comp_scope == "emotion" and isinstance(comp_records, list):
                            emotions = comp_records
                        elif comp_scope == "memo" and isinstance(comp_records, list):
                            memos = comp_records
                        multi_prev = enrich.get("previous_reviews") or []
                        if isinstance(multi_prev, list) and multi_prev:
                            prev_list = multi_prev[:4]
                except Exception as exc:
                    logger.debug("review_job_cross_domain_enrichment skipped: %s", exc)

                recap_res = await self._recap.generate_recap(
                    scope="combined" if (memos and emotions) else scope,
                    period_label=f"{str(ctx.get('period_start') or '')[:10]} ~ {str(ctx.get('period_end') or '')[:10]}",
                    memos=memos,
                    emotions=emotions,
                    previous_reviews=prev_list,
                    confirmed_memories=ctx.get("confirmed_memories") or [],
                )
                letter = recap_res.letter
                summary_text = str(letter.get("summary") or "").strip()
                connections = [
                    str(c).strip()
                    for c in (letter.get("cross_domain_connections") or [])
                    if str(c).strip()
                ]
                trend = str(letter.get("longitudinal_trend") or "").strip()
                extra_blocks: list[str] = []
                if connections:
                    extra_blocks.append("生活与情绪的呼应：" + "；".join(connections[:2]))
                if trend:
                    extra_blocks.append("这段时间的变化：" + trend)
                if extra_blocks:
                    merged_summary = summary_text + "\n\n" + "\n".join(extra_blocks)
                    summary_text = merged_summary if len(merged_summary) <= 600 else summary_text
                result_payload = {
                    "title": str(letter.get("title") or "最近的小回顾")[:40],
                    "summary": summary_text[:600],
                    "advice": str(letter.get("advice") or "")[:180],
                }
                await self._supabase.rpc_as_admin(
                    "finish_review_job",
                    {
                        "jid": job_id,
                        "token": token,
                        "result": result_payload,
                        "item_count": len(records),
                        "rids": ctx.get("relationship_ids") or [],
                    },
                )
                stats["done"] += 1
            except Exception as exc:
                logger.warning("recap job %s failed: %s", job_id[:8], exc)
                try:
                    await self._supabase.rpc_as_admin(
                        "fail_review_job",
                        {"jid": job_id, "token": token, "code": "MODEL_UNAVAILABLE"},
                    )
                except Exception:
                    pass
                stats["failed"] += 1

        return stats

    async def run_advice_cycle(self, *, dry_run: bool = False) -> dict[str, Any]:
        stats: dict[str, Any] = {"published": 0, "skipped": 0, "failed": 0}
        if dry_run:
            stats["dry_run"] = True
            return stats
        if not self._settings.llm_configured:
            return stats

        for _ in range(2):
            claimed = await self._supabase.rpc_as_admin("claim_advice_job", {"p_limit": 50})
            if not isinstance(claimed, dict) or not claimed.get("id"):
                break
            job_id = str(claimed["id"])
            token = str(claimed["token"])
            params = {"p_job": job_id, "p_token": token}
            try:
                ctx = await self._supabase.rpc_as_admin("advice_job_context", params)
                emotions = ctx.get("emotions") or []
                prefs = ctx.get("confirmed_preferences") or []
                rel_id = str(claimed.get("relationship_id") or job_id)
                signals = [
                    f"{e.get('mood') or ''}: {e.get('content') or ''}".strip(": ")
                    for e in emotions
                    if isinstance(e, dict)
                ]
                pref_texts = [
                    f"{p.get('field') or ''}: {p.get('content') or ''}".strip(": ")
                    for p in prefs
                    if isinstance(p, dict)
                ]
                tone_hint = str(ctx.get("recipient_tone") or "gentle")
                shared_memories: list[str] = []
                feedback_parts: list[str] = []
                if tone_hint == "brief":
                    feedback_parts.append("接收方近期偏爱简短不打扰的表达")
                try:
                    adv_enrich = await self._supabase.rpc_as_admin(
                        "advice_job_enrichment", params
                    )
                    if isinstance(adv_enrich, dict):
                        shared_memories = [
                            str(x).strip()
                            for x in (adv_enrich.get("shared_memories") or [])
                            if str(x).strip()
                        ][:6]
                        fb_reason_map = {
                            "too_generic": "嫌太笼统",
                            "not_relevant": "时机或节奏不太对",
                            "offensive": "语气太说教",
                        }
                        for fb in (adv_enrich.get("recent_feedback") or [])[:4]:
                            if not isinstance(fb, dict):
                                continue
                            vote_str = str(fb.get("feedback") or "")
                            reason_str = fb_reason_map.get(str(fb.get("reason") or ""), "")
                            if vote_str == "not_helpful":
                                feedback_parts.append(f"近期曾标记无帮助({reason_str or '不太贴合'})")
                            elif vote_str == "not_now":
                                feedback_parts.append("近期曾标记暂时不需要打扰")
                            elif vote_str == "helpful":
                                feedback_parts.append("近期曾标记有帮助")
                except Exception as exc:
                    logger.debug("advice_job_enrichment skipped: %s", exc)

                gen = await self._advice.generate_advice(
                    relationship_id=rel_id,
                    sender_private_signals=signals,
                    recipient_preferences=pref_texts,
                    shared_memories=shared_memories,
                    recent_feedback_summary="；".join(feedback_parts[:4]),
                )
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
                logger.warning("advice job %s failed: %s", job_id[:8], exc)
                try:
                    await self._supabase.rpc_as_admin("fail_advice_job", params)
                except Exception:
                    pass
                stats["failed"] += 1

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

        # Strictly read-only dry_run: report eligible count without calling LLM or leaking card text
        if dry_run:
            stats["dry_run"] = True
            stats["eligible_users"] = len(candidates)
            return stats

        for cand in candidates:
            uid = str(cand.get("user_id") or "")
            if not uid:
                continue
            stats["evaluated"] += 1
            try:
                decision = await self._mango_care.evaluate(
                    recent_emotions=cand.get("recent_emotions") or [],
                    open_todos=cand.get("open_todos") or [],
                    recent_chat=cand.get("recent_chat") or [],
                )
                if not decision.should_send:
                    stats["skipped"] += 1
                    if not dry_run:
                        await self._supabase.rpc_as_admin(
                            "mark_mango_care_evaluated",
                            {
                                "p_owner": uid,
                                "p_source_watermark": cand.get("source_watermark"),
                            },
                        )
                    continue
                if dry_run:
                    stats["would_send"] += 1
                    stats["cards"].append(
                        {
                            "user_id": uid[:8],
                            "kind": decision.kind,
                            "content": decision.content,
                            "reason": decision.reason,
                            "dry_run": True,
                        }
                    )
                    continue
                card_id = await self._supabase.rpc_as_admin(
                    "send_mango_care_card",
                    {
                        "p_user": uid,
                        "p_kind": decision.kind,
                        "p_content": decision.content,
                        "p_source_refs": cand.get("source_refs") or [],
                    },
                )
                await self._supabase.rpc_as_admin(
                    "mark_mango_care_evaluated",
                    {
                        "p_owner": uid,
                        "p_source_watermark": cand.get("source_watermark"),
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
                logger.warning("Mango care evaluation failed for %s: %s", uid[:8], exc)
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
            if "memory" in selected:
                results["memory"] = await self.run_memory_cycle(
                    force_consolidate=force, dry_run=dry_run
                )
            if "recap" in selected:
                results["recap"] = await self.run_recap_cycle(dry_run=dry_run)
            if "advice" in selected:
                results["advice"] = await self.run_advice_cycle(dry_run=dry_run)
            if "mango_care" in selected:
                results["mango_care"] = await self.run_mango_care_cycle(
                    dry_run=dry_run, force=force
                )
            return results

    async def _mark_review_runtime_ready(self) -> None:
        """Sync public.review_runtime.ready with actual LLM availability so UI cannot enable unrunnable reviews."""
        try:
            await self._supabase.rpc_as_admin(
                "set_review_runtime_ready",
                {"p_ready": bool(self._settings.llm_configured)},
            )
        except Exception as exc:
            logger.debug("set_review_runtime_ready skipped: %s", exc)

    def start_scheduler(self) -> None:
        if not self._settings.enable_background_workers or not self._settings.supabase_configured:
            return
        if self._scheduler_task is not None and not self._scheduler_task.done():
            return

        async def _loop() -> None:
            interval = max(5, int(self._settings.worker_interval_minutes)) * 60
            # Brief warm-up delay so startup never blocks /health
            await asyncio.sleep(15)
            await self._mark_review_runtime_ready()
            while True:
                try:
                    await self._mark_review_runtime_ready()
                    summary = await self.run_tasks(["memory", "recap", "advice", "mango_care"])
                    logger.info("Background worker cycle finished: %s", summary)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Background worker cycle error")
                await asyncio.sleep(interval)

        self._scheduler_task = asyncio.create_task(_loop())
        logger.info(
            "Background worker scheduler started (interval=%dm)",
            self._settings.worker_interval_minutes,
        )

    async def stop_scheduler(self) -> None:
        if self._scheduler_task is not None:
            self._scheduler_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._scheduler_task
            self._scheduler_task = None
