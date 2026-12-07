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
import logging
from typing import Any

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

    async def run_memory_cycle(self, *, consolidate_hours: int = 72) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "purged": 0,
            "shared_jobs_done": 0,
            "vector_synced": 0,
            "vector_pruned": 0,
            "cross_source_users": 0,
            "candidates_created": 0,
            "errors": [],
        }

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

        # 3) Sync all active confirmed memories into pgvector & prune revoked vectors
        try:
            active_mems = await self._supabase.rpc_as_admin(
                "list_confirmed_memories_for_vectors", {"p_limit": 200}
            )
            if isinstance(active_mems, list):
                sync_res = await self._memory.sync_ledger_vectors(active_mems)
                stats["vector_synced"] = sync_res.get("synced", 0)
                stats["vector_pruned"] = sync_res.get("pruned", 0)
        except Exception as exc:
            logger.warning("pgvector ledger sync failed: %s", exc)
            stats["errors"].append(f"vector_sync:{type(exc).__name__}")

        # 4) Cross-source consolidation (memo + emotion + chat -> MemUpdateChecker -> pgvector)
        if self._settings.llm_configured:
            try:
                candidates = await self._supabase.rpc_as_admin(
                    "list_cross_source_candidates",
                    {"p_hours": consolidate_hours, "p_limit": 15},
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
                            skip_ids = {
                                str(act.get("memory_id") or "")
                                for act in res.conflict_actions
                                if str(act.get("action") or "").upper() in ("REDUNDANT", "NONE", "DELETE")
                            }
                            fresh = [
                                c for c in res.candidates if str(c.get("temp_id") or "") not in skip_ids
                            ]
                            if fresh:
                                created = await self._supabase.rpc_as_admin(
                                    "upsert_cross_source_memory_candidates",
                                    {"p_owner": uid, "p_candidates": fresh},
                                )
                                if isinstance(created, int):
                                    stats["candidates_created"] += created
                        except Exception as exc:
                            logger.warning("Cross-source consolidation failed for %s: %s", uid[:8], exc)
                            stats["errors"].append(f"consolidate:{type(exc).__name__}")
            except Exception as exc:
                logger.warning("list_cross_source_candidates failed: %s", exc)
                stats["errors"].append(f"candidates:{type(exc).__name__}")

        return stats

    async def run_recap_cycle(self) -> dict[str, Any]:
        stats: dict[str, Any] = {"done": 0, "skipped": 0, "failed": 0}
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
                recap_res = await self._recap.generate_recap(
                    scope=scope,
                    period_label=f"{str(ctx.get('period_start') or '')[:10]} ~ {str(ctx.get('period_end') or '')[:10]}",
                    memos=records if scope == "memo" else [],
                    emotions=records if scope == "emotion" else [],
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
                    "title": str(letter.get("title") or "最近的小回顾")[:48],
                    "summary": summary_text[:600],
                    "advice": str(letter.get("advice") or "")[:240],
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

    async def run_advice_cycle(self) -> dict[str, Any]:
        stats: dict[str, Any] = {"published": 0, "skipped": 0, "failed": 0}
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
                gen = await self._advice.generate_advice(
                    relationship_id=rel_id,
                    sender_private_signals=signals,
                    recipient_preferences=pref_texts,
                    shared_memories=[],
                    recent_feedback_summary=(
                        "接收方近期偏爱简短不打扰的表达" if tone_hint == "brief" else ""
                    ),
                )
                adv = gen.advice
                should_suggest = bool(adv.get("should_suggest"))
                category = str(adv.get("category") or "none")
                if not should_suggest or category == "none":
                    await self._supabase.rpc_as_admin(
                        "publish_evolved_relationship_advice",
                        {
                            **params,
                            "p_action": "none",
                            "p_title": "",
                            "p_body": "",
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
        cooldown_hours: int = 48,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "evaluated": 0,
            "sent": 0,
            "would_send": 0,
            "skipped": 0,
            "cards": [],
        }
        if not self._settings.llm_configured:
            return stats

        candidates = await self._supabase.rpc_as_admin(
            "list_mango_care_candidates",
            {"p_cooldown_hours": cooldown_hours, "p_limit": 5},
        )
        if not isinstance(candidates, list):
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
                    },
                )
                stats["sent"] += 1
                stats["cards"].append(
                    {
                        "user_id": uid[:8],
                        "card_id": str(card_id),
                        "kind": decision.kind,
                        "content": decision.content,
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
    ) -> dict[str, Any]:
        selected = tasks or ["memory", "recap", "advice", "mango_care"]
        async with self._lock:
            results: dict[str, Any] = {}
            if "memory" in selected:
                results["memory"] = await self.run_memory_cycle()
            if "recap" in selected:
                results["recap"] = await self.run_recap_cycle()
            if "advice" in selected:
                results["advice"] = await self.run_advice_cycle()
            if "mango_care" in selected:
                results["mango_care"] = await self.run_mango_care_cycle(dry_run=dry_run)
            return results

    def start_scheduler(self) -> None:
        if not self._settings.enable_background_workers or not self._settings.supabase_configured:
            return
        if self._scheduler_task is not None and not self._scheduler_task.done():
            return

        async def _loop() -> None:
            interval = max(5, int(self._settings.worker_interval_minutes)) * 60
            # Brief warm-up delay so startup never blocks /health
            await asyncio.sleep(15)
            while True:
                try:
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
