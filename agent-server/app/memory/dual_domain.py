"""Rank the authorized personal and shared ledger with lexical and vector signals.

Personal scope uses the owner ID. Shared scope uses the relationship ID.
Only confirmed ledger entries are indexed, after the database accepts them.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.auth import SupabaseBridge
from app.config import Settings
from app.memory.filter_expr import (
    FilterExpr,
    SYSTEM_IMPORTANCE_CATEGORY_FIELD,
    SYSTEM_LIFECYCLE_FIELD,
    SYSTEM_T_EVENT_FIELD,
    SYSTEM_T_INVALID_FIELD,
    SYSTEM_TIER_FIELD,
    T_EVENT_UNKNOWN,
    T_INVALID_OPEN,
    build_event_window_filter,
    datetime_to_epoch_ms,
)
from app.memory.importance import (
    derive_importance_category,
    derive_memory_tier,
    normalize_importance_category,
    normalize_memory_tier,
    tiered_recency_decay,
)
from app.memory.packing import deduplicate_near_duplicates, pack_recalled_memories
from app.memory.query_parser import (
    BEIJING_TZ,
    content_matches_time_window,
    parse_memory_query,
)
from app.memory.ranking import (
    CandidateSignals,
    apply_threshold,
    bm25_scores,
    fuse_candidates,
    normalize_fusion_mode,
    secondary_rank_with_detail,
    tokenize_zh_search,
)
from app.memory.recall_trace import RecallStep
from app.memory.relevance import (
    agreement_bonus, lexical_relevance, rank_score, recall_aliases, recall_topic, semantic_query,
    semantic_threshold,
)
from app.memory.reranker import AsyncAPIReranker
from app.llm import build_embedding
from app.memory.pgvector_adapter import (
    InMemoryBaseVectorStore,
    PGVectorBaseVectorStore,
    compute_vector_doc_fingerprint,
)
from app.recall_metrics import record_recall

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]")
_AGREEMENT_STATUS = re.compile(r"^共同约定（(?:待完成|一方已完成|双方已完成)）：(?=.)", re.DOTALL)


def _char_bigrams(text: str) -> set[str]:
    """Lightweight Chinese + English token/bigram set for zero-dep lexical matching."""
    cleaned = text.strip().lower()
    if not cleaned:
        return set()
    units = _TOKEN_RE.findall(cleaned)
    grams = set(units)
    for i in range(len(units) - 1):
        grams.add(units[i] + units[i + 1])
    return grams


def lexical_overlap_score(query: str, content: str) -> float:
    return _overlap(_char_bigrams(query), content)


def _overlap(q: set[str], content: str) -> float:
    c = _char_bigrams(content)
    if not q or not c:
        return 0.0
    inter = len(q & c)
    return inter / math.sqrt(len(q) * len(c))


def _ledger_time(updated_at: str | datetime | None) -> datetime | None:
    if isinstance(updated_at, str):
        try:
            updated_at = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(updated_at, datetime):
        return None
    return updated_at if updated_at.tzinfo else updated_at.replace(tzinfo=timezone.utc)


def recency_decay(
    updated_at: str | datetime | None,
    *,
    half_life_days: float | None = None,
    importance_category: str | None = None,
    memory_type: str | None = None,
    domain: str | None = None,
    now: datetime | None = None,
) -> float:
    """Category-aware Ebbinghaus salience decay (defaults to tiered_recency_decay)."""
    if (
        half_life_days is not None
        and importance_category is None
        and memory_type is None
        and domain is None
    ):
        dt = _ledger_time(updated_at)
        if dt is None:
            return 0.85
        ref_now = _ledger_time(now) or datetime.now(timezone.utc)
        age_days = max(0.0, (ref_now - dt).total_seconds() / 86400.0)
        decayed = math.exp(-math.log(2.0) * age_days / half_life_days)
        return max(0.25, min(1.0, decayed))
    return tiered_recency_decay(
        updated_at,
        importance_category=importance_category,
        memory_type=memory_type,
        domain=domain,
        now=now,
    )


@dataclass
class RecalledMemory:
    mem_id: str
    domain: str  # "personal_preference" | "personal_inferred" | "shared_fact"
    content: str
    score: float
    memory_type: str = "semantic"
    source: str = "supabase"
    # Only used inside authorized model context. Deliberately omitted from to_dict().
    updated_at: datetime | None = None
    event_at: datetime | None = None
    importance_category: str | None = None
    memory_tier: str | None = None
    evidence_limit: str | None = None
    alias_only: bool = False
    can_draft: bool = False
    ledger_version: int | None = None
    owner_id: str | None = None
    relationship_id: str | None = None
    scope_type: str | None = None
    field_name: str | None = None
    companion_global: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.mem_id,
            "domain": self.domain,
            "type": self.memory_type,
            "content": self.content,
            "score": round(self.score, 4),
            "source": self.source,
        }


# Document fingerprints already include the exact owner and scope. A query key
# instead includes the requester and current relationship, even in a shared space.
_EmbeddingKey = str | tuple[str, str | None, str]


@dataclass(eq=False)
class _EmbeddingBatch:
    keys: tuple[_EmbeddingKey, ...]
    task: asyncio.Task[dict[_EmbeddingKey, list[float]]]
    waiters: int = 0


def _coarse_semantic_threshold(
    embedding_model: str,
    *,
    rerank_active: bool,
    small_pool: bool = False,
) -> float:
    """Relax vector cutoff during coarse recall when a cloud cross-encoder reranker will calibrate."""
    if not rerank_active:
        return semantic_threshold(embedding_model)
    is_v3 = embedding_model.strip().lower() == "text-embedding-v3"
    if small_pool:
        return 0.30 if is_v3 else 0.22
    return 0.45 if is_v3 else 0.35


class DualDomainMemoryService:
    """Orchestrates openJiuwen LongTermMemory with 知间's dual-domain privacy & decay rules."""

    def __init__(self, settings: Settings, *, supabase: SupabaseBridge | None = None) -> None:
        self._settings = settings
        self._supabase = supabase
        self._vector_store: PGVectorBaseVectorStore | InMemoryBaseVectorStore | None = None
        self._embedder: Any = None
        self._reranker: AsyncAPIReranker | None = None
        self._pending_embeddings: dict[_EmbeddingKey, _EmbeddingBatch] = {}
        self._pg_engine: AsyncEngine | None = None
        self._vector_backend: str = "lexical_only"
        self._agreement_projection = {
            "version": 1, "model": settings.embedding_model, "dim": settings.embedding_dim,
        }
        self._projection_registered = False
        self._initialized = False

    def _get_reranker(self) -> AsyncAPIReranker | None:
        if self._reranker is not None:
            return self._reranker
        if not self._settings.memory_rerank_configured:
            return None
        self._reranker = AsyncAPIReranker(
            base_url=self._settings.memory_rerank_base_url,
            api_key=self._settings.memory_rerank_api_key,
            model=self._settings.memory_rerank_model,
            dialect=self._settings.memory_rerank_dialect,
            timeout_s=self._settings.memory_rerank_timeout_s,
        )
        return self._reranker

    _SEMANTIC_COLLECTION = "zhijian_semantic_memories"

    @property
    def vector_backend(self) -> str:
        return self._vector_backend

    @property
    def vector_store(self) -> PGVectorBaseVectorStore | InMemoryBaseVectorStore | None:
        return self._vector_store

    @property
    def ltm_ready(self) -> bool:
        return self._initialized and self._vector_store is not None

    async def check_pgvector_ready(self) -> bool:
        if not self.ltm_ready or self._pg_engine is None:
            return False
        async with self._pg_engine.connect() as conn:
            await conn.execute(text("select 1 from private.openjiuwen_vector_collections limit 1"))
            await conn.execute(text("select 1 from private.openjiuwen_memory_vectors limit 1"))
            return bool(await conn.scalar(text(
                "select exists (select 1 from pg_extension where extname = 'vector')"
            )))

    @staticmethod
    def personal_scope(user_id: str) -> str:
        return f"personal:{user_id}"

    @staticmethod
    def shared_scope(relationship_id: str) -> str:
        return f"shared:{relationship_id}"

    async def initialize(self) -> None:
        """Initialize the semantic vector store (pgvector when configured, else in-memory/lexical)."""
        if self._initialized:
            return
        embed_pair = build_embedding(self._settings)
        embedder = embed_pair[1] if embed_pair else None
        if not embedder:
            logger.info("Embedding not configured; DualDomainMemoryService running in lexical rerank mode.")
            self._vector_backend = "lexical_only"
            self._initialized = True
            return

        if self._settings.pgvector_ready:
            self._pg_engine = create_async_engine(
                self._settings.database_url,
                pool_pre_ping=True,
                pool_size=4,
                max_overflow=4,
                pool_recycle=1800,
                connect_args={
                    "server_settings": {
                        "search_path": "openjiuwen,public,extensions",
                    }
                },
            )
            vector_store: PGVectorBaseVectorStore | InMemoryBaseVectorStore = PGVectorBaseVectorStore(
                self._pg_engine,
                agreement_projection=self._agreement_projection,
                extension_schema=self._settings.memory_vector_extension_schema,
                index_type=self._settings.memory_vector_index_type,
                hnsw_ef_search=self._settings.memory_vector_hnsw_ef_search,
                hnsw_max_scan_tuples=self._settings.memory_vector_hnsw_max_scan_tuples,
                ivfflat_probes=self._settings.memory_vector_ivfflat_probes,
                ivfflat_max_probes=self._settings.memory_vector_ivfflat_max_probes,
            )
            try:
                await vector_store.probe_pgvector_version()
            except Exception as exc:
                logger.warning("pgvector version probe degraded (%s)", type(exc).__name__)
            self._vector_backend = "pgvector"
        else:
            vector_store = InMemoryBaseVectorStore()
            self._vector_backend = "in_memory_vector"

        self._vector_store = vector_store
        self._embedder = embedder
        self._initialized = True
        logger.info("DualDomainMemoryService initialized (backend=%s)", self._vector_backend)

    async def _ensure_semantic_collection(self) -> None:
        if not self._vector_store:
            return
        if not await self._vector_store.collection_exists(self._SEMANTIC_COLLECTION):
            await self._vector_store.create_collection(
                self._SEMANTIC_COLLECTION,
                {"name": self._SEMANTIC_COLLECTION, "dim": self._settings.embedding_dim},
            )
            self._projection_registered = False
        if isinstance(self._vector_store, PGVectorBaseVectorStore) and not self._projection_registered:
            await self._vector_store.update_collection_metadata(
                self._SEMANTIC_COLLECTION, {"agreement_projection": self._agreement_projection},
            )
            self._projection_registered = True

    async def _embed_batch(
        self, inputs: dict[_EmbeddingKey, str], *, query: bool = False,
    ) -> dict[_EmbeddingKey, list[float]]:
        """Coalesce only in-flight model work. Every caller retains its own ledger checks."""
        # Registration is synchronous on the service's event loop. Overlapping
        # pages join pending keys but send all new texts together for SDK batching.
        pending = self._pending_embeddings
        jobs = {k: pending[k] for k in inputs if k in pending and not pending[k].task.done()}
        fresh = {k: v for k, v in inputs.items() if k not in jobs}
        if fresh:
            async def compute() -> dict[_EmbeddingKey, list[float]]:
                if query:
                    vectors = [await self._embedder.embed_query(next(iter(fresh.values())))]
                else:
                    vectors = await self._embedder.embed_documents(list(fresh.values()))
                if len(vectors) != len(fresh) or not all(vectors):
                    raise ValueError("Incomplete embedding response")
                return dict(zip(fresh, vectors, strict=True))

            batch = _EmbeddingBatch(tuple(fresh), asyncio.create_task(compute()))
            for key in fresh:
                jobs[key] = pending[key] = batch

        batches = set(jobs.values())
        for batch in batches:
            batch.waiters += 1
        try:
            await asyncio.gather(*(asyncio.shield(b.task) for b in batches))
            return {key: batch.task.result()[key] for key, batch in jobs.items()}
        finally:
            # Cancellation must not interrupt another request using the same
            # computation. Cancel unused work and never cache a completed result.
            cancelled = []
            for batch in batches:
                batch.waiters -= 1
                if batch.waiters:
                    continue
                for key in batch.keys:
                    if pending.get(key) is batch:
                        del pending[key]
                if not batch.task.done():
                    batch.task.cancel()
                    cancelled.append(batch.task)
            if cancelled:
                await asyncio.gather(*cancelled, return_exceptions=True)

    async def embed_query_scoped(
        self, *, user_id: str, relationship_id: str | None, query: str,
    ) -> list[float]:
        if not self._embedder or not user_id or not query.strip():
            return []
        key = (user_id, relationship_id, hashlib.sha256(query.encode("utf-8")).hexdigest())
        vectors = await self._embed_batch({key: query}, query=True)
        return list(vectors[key])

    async def sync_ledger_vectors(
        self,
        active_memories: list[dict[str, Any]],
        *,
        prune_missing: bool = True,
        invalid_ids: list[str] | None = None,
        revalidate_fn: Any | None = None,
    ) -> dict[str, int]:
        """Incrementally synchronize authorized confirmed memories into pgvector and prune revoked ones.

        Only new, changed or stale-version entries require vector synchronization.
        Set `prune_missing=False` when syncing a per-user slice so
        only the slice's fingerprints are fetched and vectors outside the slice are untouched.
        The PostgreSQL store checks the ledger versions and writes under the same lock.
        The in-memory fallback can use `revalidate_fn` before updating its transient cache.
        """
        if not self._vector_store or not self._embedder:
            return {"synced": 0, "unchanged": 0, "pruned": 0, "stale_dropped": 0, "skipped": len(active_memories)}
        await self._ensure_semantic_collection()

        valid_entries: list[tuple[str, int | None, str, str, str, str, str, str, dict[str, Any]]] = []
        for item in active_memories:
            mem_id = str(item.get("id") or "").strip()
            content = str(item.get("content") or "").strip()
            if not mem_id or not content:
                continue
            scope_type = str(item.get("scope_type") or "personal")
            owner_id = str(item.get("owner_id") or "")
            rel_id = str(item.get("relationship_id") or "")
            if scope_type == "shared" and rel_id:
                scope_id = self.shared_scope(rel_id)
            elif owner_id:
                scope_id = self.personal_scope(owner_id)
            else:
                continue
            doc_id = f"ledger:{mem_id}"
            raw_ver = item.get("version")
            version = int(raw_ver) if isinstance(raw_ver, int) and not isinstance(raw_ver, bool) else None
            mem_type = str(item.get("memory_type") or "semantic")
            updated_at = str(item.get("updated_at") or datetime.now(timezone.utc).isoformat())
            fingerprint = compute_vector_doc_fingerprint(scope_id, owner_id, content)
            domain = "shared_fact" if scope_type == "shared" else "personal_inferred"
            context_tag = str(item.get("context_tag") or "") or None
            event_ms = datetime_to_epoch_ms(item.get("event_at"))
            invalid_ms = datetime_to_epoch_ms(item.get("valid_until"))
            sys_meta: dict[str, Any] = {
                "unit_id": mem_id,
                "scope_space": rel_id if scope_type == "shared" else "",
                "scope_user": owner_id if scope_type != "shared" else "",
                "scope_channel": "ledger",
                SYSTEM_T_EVENT_FIELD: event_ms if event_ms is not None else T_EVENT_UNKNOWN,
                SYSTEM_T_INVALID_FIELD: invalid_ms if invalid_ms is not None else T_INVALID_OPEN,
                SYSTEM_TIER_FIELD: derive_memory_tier(
                    memory_type=mem_type,
                    domain=domain,
                    explicit=item.get("memory_tier"),
                    context_tag=context_tag,
                ),
                SYSTEM_IMPORTANCE_CATEGORY_FIELD: derive_importance_category(
                    memory_type=mem_type,
                    domain=domain,
                    explicit=item.get("importance_category"),
                    context_tag=context_tag,
                ),
                SYSTEM_LIFECYCLE_FIELD: "active",
            }
            valid_entries.append(
                (doc_id, version, scope_id, owner_id, content, mem_type, updated_at, fingerprint, sys_meta)
            )

        versions = {entry[0]: entry[1] for entry in valid_entries}
        active_doc_ids = set(versions)
        if prune_missing:
            existing_fingerprints = await self._vector_store.list_doc_fingerprints(
                self._SEMANTIC_COLLECTION, prefix="ledger:", versions=versions
            )
            stale_ids = sorted(existing_fingerprints.keys() - active_doc_ids)
        else:
            # Foreground per-user sync: only query fingerprints for this user's active doc IDs
            # instead of scanning the entire vector table.
            existing_fingerprints = (
                await self._vector_store.list_doc_fingerprints(
                    self._SEMANTIC_COLLECTION, doc_ids=sorted(active_doc_ids), versions=versions
                )
                if active_doc_ids
                else {}
            )
            stale_ids = [f"ledger:{mid}" for mid in (invalid_ids or [])]

        # A fingerprint is valid for this document only at its current ledger version.
        entries_to_embed = [
            entry for entry in valid_entries if existing_fingerprints.get(entry[0]) != entry[7]
        ]
        unchanged = len(valid_entries) - len(entries_to_embed)

        docs: list[dict[str, Any]] = []
        if entries_to_embed:
            # The PostgreSQL formatter supplies a live progress prefix. Only the
            # embedding ignores it. Keep display text and change detection exact.
            inputs: dict[_EmbeddingKey, str] = {}
            projected: dict[str, str] = {}
            for doc_id, _, scope_id, owner_id, content, mem_type, _, fingerprint, _ in entries_to_embed:
                key = fingerprint
                if not owner_id and mem_type == "shared_fact" and scope_id.startswith("shared:"):
                    stable = _AGREEMENT_STATUS.sub("共同约定：", content)
                    if stable != content:
                        key = compute_vector_doc_fingerprint(scope_id, owner_id, stable)
                        projected[doc_id] = key
                        content = stable
                inputs[key] = content
            vectors = await self._embed_batch(inputs)
            for doc_id, version, scope_id, owner_id, content, mem_type, updated_at, fingerprint, sys_meta in entries_to_embed:
                vector = vectors[projected.get(doc_id, fingerprint)]
                projection = {}
                if doc_id in projected and len(vector) == self._settings.embedding_dim:
                    projection = {
                        "agreement_projection": self._agreement_projection, "embedding_hash": projected[doc_id],
                    }
                docs.append(
                    {
                        "id": doc_id,
                        "scope_id": scope_id,
                        "user_id": owner_id,
                        "unit_id": sys_meta["unit_id"],
                        "scope_space": sys_meta["scope_space"],
                        "scope_user": sys_meta["scope_user"],
                        "scope_channel": sys_meta["scope_channel"],
                        "content": content,
                        "embedding": list(vector),
                        "metadata": {
                            **projection,
                            "memory_type": mem_type,
                            "updated_at": updated_at,
                            "ledger_version": version,
                            "content_hash": fingerprint,
                            "source": "supabase_ledger",
                            SYSTEM_T_EVENT_FIELD: sys_meta[SYSTEM_T_EVENT_FIELD],
                            SYSTEM_T_INVALID_FIELD: sys_meta[SYSTEM_T_INVALID_FIELD],
                            SYSTEM_TIER_FIELD: sys_meta[SYSTEM_TIER_FIELD],
                            SYSTEM_IMPORTANCE_CATEGORY_FIELD: sys_meta[SYSTEM_IMPORTANCE_CATEGORY_FIELD],
                            SYSTEM_LIFECYCLE_FIELD: sys_meta[SYSTEM_LIFECYCLE_FIELD],
                        },
                    }
                )
        synced = pruned = stale_dropped = 0
        if isinstance(self._vector_store, PGVectorBaseVectorStore):
            if docs or stale_ids:
                synced, pruned, stale_dropped = await self._vector_store.reconcile_ledger_docs(
                    self._SEMANTIC_COLLECTION, docs, stale_ids
                )
        else:
            if stale_ids:
                await self._vector_store.delete_docs_by_ids(self._SEMANTIC_COLLECTION, stale_ids)
                pruned = len(stale_ids)
            if docs and revalidate_fn is not None:
                checks = [
                    {"id": doc["id"].removeprefix("ledger:"), "version": doc["metadata"]["ledger_version"]}
                    for doc in docs if doc["metadata"]["ledger_version"] is not None
                ]
                allowed = await revalidate_fn(checks) if checks else set()
                safe_docs = [doc for doc in docs if doc["id"].removeprefix("ledger:") in allowed]
                stale_dropped = len(docs) - len(safe_docs)
                docs = safe_docs
            if docs:
                await self._vector_store.add_docs(self._SEMANTIC_COLLECTION, docs)
                synced = len(docs)

        return {
            "synced": synced,
            "unchanged": unchanged,
            "pruned": pruned,
            "stale_dropped": stale_dropped,
            "skipped": 0,
        }

    async def close(self) -> None:
        tasks = {batch.task for batch in self._pending_embeddings.values()}
        self._pending_embeddings.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._reranker is not None:
            await self._reranker.aclose()
            self._reranker = None
        if self._embedder is not None and hasattr(self._embedder, "aclose"):
            await self._embedder.aclose()
        if self._pg_engine is not None:
            await self._pg_engine.dispose()
            self._pg_engine = None

    async def _older_candidates(
        self, query: str, qvec: list[float] | None, scopes: list[str], exclude: list[str],
        user_id: str, relationship_id: str | None, lease: tuple[str, str] | None, threshold: float,
        aliases: tuple[str, ...] = (), diag: dict[str, Any] | None = None,
        limit_per_scope: int = 12,
        filter_expr: FilterExpr | None = None,
    ) -> list[tuple[dict[str, Any], float | None]]:
        """Ask the ledger to authorize hints. Vector storage never supplies prompt text."""
        if not self._supabase or not isinstance(self._vector_store, PGVectorBaseVectorStore):
            if diag is not None:
                diag["reason"] = "store_unavailable"
            return []
        if lease is not None and not all(lease):
            if diag is not None:
                diag["reason"] = "incomplete_lease"
            return []
        try:
            rank_kwargs: dict[str, Any] = {"keyword": query.strip(), "aliases": aliases}
            if limit_per_scope != 12:
                rank_kwargs["limit_per_scope"] = limit_per_scope
            if filter_expr is not None:
                rank_kwargs["filter_expr"] = filter_expr
            hints = await self._vector_store.rank_scope_hints(
                self._SEMANTIC_COLLECTION, qvec, scopes, exclude, threshold, **rank_kwargs,
            )
        except Exception as exc:
            logger.warning("Older memory ranking unavailable (%s)", type(exc).__name__)
            if diag is not None:
                diag["degraded"] = type(exc).__name__
            return []
        if len(hints) > 24:
            hints = hints[:24]
        if diag is not None:
            diag["older_fetched"] = len(hints)
        if not hints:
            return []
        # Active conversations require both lease fields. Standalone reads (including
        # solo mode with relationship_id=None) authorize with both lease fields null.
        request, token = lease if lease is not None else (None, None)
        rows = await self._supabase.rpc_as_admin("extend_chat_recall", {
            "p_owner": user_id, "p_relationship": relationship_id, "p_request": request,
            "p_token": token, "p_candidates": [{"id": h["id"], "version": h["version"]} for h in hints],
        })
        by_id = {h["id"]: h for h in hints}
        verified = []
        for row in rows:
            hint = by_id.get(row["id"])
            if not hint or hint["version"] != row["version"]:
                continue
            if relationship_id and row.get("scope_type") == "shared" and row.get("relationship_id") == relationship_id:
                scope = self.shared_scope(relationship_id)
            elif (row.get("scope_type") == "personal" and row.get("owner_id") == user_id
                  and (row.get("relationship_id") in (None, relationship_id)
                       or row.get("companion_global") is True)):
                scope = self.personal_scope(user_id)
            else:
                continue
            content = (row.get("content") or "").strip()
            if (scope not in scopes or scope != hint["scope_id"] or not content
                    or hashlib.sha256(content.encode()).hexdigest() != hint["content_sha256"]):
                continue
            verified.append((row, hint["score"]))
        if diag is not None:
            diag["older_verified"] = len(verified)
        return verified

    async def recall_for_chat(
        self,
        *,
        query: str,
        user_id: str,
        relationship_id: str | None = None,
        confirmed_memories: list[dict[str, Any]],
        top_k: int = 6,
        chat_lease: tuple[str, str] | None = None,
        memory_scope: str | None = None,
        aliases: tuple[str, ...] = (),
        evidence_question: str | None = None,
        chat_question: str | None = None,
        trajectory: list[RecallStep] | None = None,
        now: datetime | None = None,
        force_older_expand: bool = False,
        rerank_preferences: bool = False,
        preserve_chat_refs: bool = False,
    ) -> list[RecalledMemory]:
        """Rank current authorized memories, scoped to the user and optional relationship.

        When `relationship_id` is None (pure personal solo assistant), strictly restricts recall
        to the user's personal scope (`personal:{user_id}`) and never reads any shared/space memory.
        """
        del evidence_question, chat_question
        total_start = perf_counter()
        steps: list[RecallStep] = []
        recalled: list[RecalledMemory] = []

        t_parse = perf_counter()
        candidates: dict[str, dict[str, Any]] = {}
        scores: dict[str, float] = {}
        decays: dict[str, float] = {}
        chat_mem_ids: set[str] = set()
        has_lease = bool(
            chat_lease and len(chat_lease) == 2 and all(isinstance(p, str) and p.strip() for p in chat_lease)
        )
        if has_lease or aliases:
            query, resolved_aliases = recall_aliases(query, aliases)
        else:
            resolved_aliases = ()
        parsed = parse_memory_query(
            query,
            now=now,
            time_filter_enabled=self._settings.memory_time_filter_enabled,
        )
        keyword = recall_topic(parsed.sanitized)
        embed_text = recall_topic(parsed.semantic_text) or keyword
        query_terms = _char_bigrams(keyword)
        embed_terms = _char_bigrams(embed_text) if embed_text != keyword else query_terms
        fusion_mode = normalize_fusion_mode(self._settings.memory_fusion_mode)
        rerank_enabled = bool(self._settings.memory_rerank_enabled)
        reranker = self._get_reranker() if rerank_enabled else None
        rerank_active = bool(reranker is not None and reranker.configured)
        strict_threshold = semantic_threshold(self._settings.embedding_model)
        coarse_threshold = _coarse_semantic_threshold(
            self._settings.embedding_model, rerank_active=rerank_active,
        )
        steps.append(RecallStep(
            stage="parse",
            channel="",
            in_count=len(confirmed_memories),
            out_count=len(confirmed_memories),
            cost_ms=(perf_counter() - t_parse) * 1000.0,
            detail={
                "solo": relationship_id is None,
                "has_lease": has_lease,
                "alias_count": len(resolved_aliases),
                "term_count": len(parsed.tokens) if fusion_mode != "legacy" else len(query_terms),
                "scope": memory_scope or "all",
                "threshold": coarse_threshold,
                "fusion_mode": fusion_mode,
                "time_window_applied": parsed.time_window is not None,
                "attribute_query": parsed.is_attribute_query,
            },
        ))

        # 1) Score & filter Supabase-authorized memories (guarantees user consent/revocation compliance)
        t_lex = perf_counter()
        pref_count = 0
        for idx, row in enumerate(confirmed_memories):
            content = str(row.get("content") or row.get("answer") or "").strip()
            if not content:
                continue
            kind = str(row.get("kind") or row.get("memory_type") or row.get("source") or "inferred")
            field_name = str(row.get("field") or "")
            is_shared = "shared" in kind or field_name == "shared" or row.get("scope_type") == "shared"
            if memory_scope is not None and memory_scope != ("shared" if is_shared else "personal"):
                continue
            is_companion_global = (not is_shared) and (row.get("companion_global") is True)
            if (
                row.get("relationship_id")
                and str(row["relationship_id"]) != relationship_id
                and not is_companion_global
            ):
                continue
            if is_shared and not relationship_id:
                continue
            if not is_shared and row.get("owner_id") and str(row["owner_id"]) != user_id:
                continue
            is_pref = (
                kind in ("preference", "profile", "user_preference")
                or field_name in ("care", "conflict", "tone", "avoid", "focus")
                or "question_key" in row
            )
            score = (
                (0.75 + 0.25 * _overlap(query_terms, content))
                if (is_pref and not rerank_preferences)
                else 0.0
            )
            domain = (
                "personal_preference"
                if is_pref
                else ("shared_fact" if is_shared else "personal_inferred")
            )
            is_chat_row = (not is_pref) and (not is_shared) and field_name == "chat"
            mem_id = str(row.get("id") or f"sb_{idx}")
            raw_ver = row.get("version")
            ledger_ver = raw_ver if type(raw_ver) is int and raw_ver > 0 else None
            resolved_imp = normalize_importance_category(row.get("importance_category"))
            resolved_tier = normalize_memory_tier(row.get("memory_tier"))
            recalled.append(
                RecalledMemory(
                    mem_id=mem_id,
                    domain=domain,
                    content=content,
                    score=score,
                    memory_type=kind,
                    source="supabase_ledger",
                    updated_at=_ledger_time(row.get("updated_at")),
                    event_at=_ledger_time(row.get("event_at")),
                    importance_category=resolved_imp,
                    memory_tier=resolved_tier,
                    can_draft=is_chat_row,
                    ledger_version=ledger_ver,
                    owner_id=str(row["owner_id"]) if row.get("owner_id") else (None if is_shared else user_id),
                    relationship_id=str(row["relationship_id"]) if row.get("relationship_id") else None,
                    scope_type="shared" if is_shared else "personal",
                    field_name=field_name or ("shared" if is_shared else "inferred"),
                    companion_global=is_companion_global,
                )
            )

            if is_pref:
                pref_count += 1
            if (not is_pref) or rerank_preferences:
                decays[mem_id] = tiered_recency_decay(
                    recalled[-1].updated_at or row.get("created_at"),
                    importance_category=recalled[-1].importance_category,
                    memory_type=recalled[-1].memory_type,
                    domain=recalled[-1].domain,
                    field_name=recalled[-1].field_name,
                    now=now,
                )
            if is_chat_row:
                chat_mem_ids.add(mem_id)
            # Confirmed personal chat memories enter ONLY the owner's personal vector scope (never shared).
            if not is_pref and row.get("id"):
                scope = self.shared_scope(str(relationship_id)) if is_shared else self.personal_scope(user_id)
                key = "ledger:" + str(row["id"])
                candidates[key] = {"doc_id": key, "scope_id": scope, "version": row.get("version")}
        steps.append(RecallStep(
            stage="lexical_recall",
            channel="lexical",
            in_count=len(confirmed_memories),
            out_count=len(recalled),
            cost_ms=(perf_counter() - t_lex) * 1000.0,
            detail={"prefs_count": pref_count, "candidates_count": len(candidates)},
        ))

        if relationship_id:
            if memory_scope == "personal":
                candidate_scopes: tuple[str, ...] = (self.personal_scope(user_id),)
            elif memory_scope == "shared":
                candidate_scopes = (self.shared_scope(relationship_id),)
            else:
                candidate_scopes = (self.personal_scope(user_id), self.shared_scope(relationship_id))
        else:
            candidate_scopes = () if memory_scope == "shared" else (self.personal_scope(user_id),)

        t_vec = perf_counter()
        qvec = None
        vector_degraded = ""
        vector_skipped = False
        vector_skip_reason = ""
        need_query_vec = bool(candidates) or (force_older_expand and bool(candidate_scopes))
        if (need_query_vec and semantic_query(embed_text) and self._vector_store
                and self._embedder and self._settings.embedding_configured):
            try:
                qvec = await self.embed_query_scoped(
                    query=embed_text, user_id=user_id, relationship_id=relationship_id,
                )
                if qvec and candidates:
                    hits = await self._vector_store.rank_ledger(
                        self._SEMANTIC_COLLECTION, list(qvec), list(candidates.values())
                    )
                    authorized = {"ledger:" + m.mem_id: m.content for m in recalled}
                    for key, content, sim in hits:
                        if key in candidates and authorized.get(key) == content and math.isfinite(sim):
                            scores[key] = sim

            except Exception as exc:
                vector_degraded = type(exc).__name__
                logger.warning("Ledger ranking unavailable (%s)", vector_degraded)
        else:
            vector_skipped = True
            if not need_query_vec:
                vector_skip_reason = "no_candidates"
            elif not semantic_query(embed_text):
                vector_skip_reason = "short_or_literal_query"
            else:
                vector_skip_reason = "embedding_unconfigured"
        steps.append(RecallStep(
            stage="vector_recall",
            channel=self._vector_backend,
            in_count=len(candidates),
            out_count=len(scores),
            cost_ms=(perf_counter() - t_vec) * 1000.0,
            degraded=vector_degraded,
            detail={
                "backend": self._vector_backend,
                "skipped": vector_skipped,
                **({"reason": vector_skip_reason} if vector_skip_reason else {}),
                **({"error_type": vector_degraded} if vector_degraded else {}),
            },
        ))

        # Only a full initial page (or caller-signaled `force_older_expand=True`) can have
        # older candidates. Reuse the same embedding across authorized scopes (including solo
        # personal scope when relationship_id is None — B4 fix) and keep authorization failures fatal.
        t_older = perf_counter()
        if force_older_expand:
            scopes = list(candidate_scopes)
        else:
            scopes = (
                [scope for scope in candidate_scopes
                 if sum(c["scope_id"] == scope for c in candidates.values()) >= 32]
                if len(candidates) >= 32
                else []
            )
        if scopes:
            older_diag: dict[str, Any] = {}
            older_limit = 20 if rerank_active else 12
            time_filter_expr: FilterExpr | None = None
            if (
                self._settings.memory_time_filter_enabled
                and parsed.time_window is not None
                and not parsed.is_attribute_query
            ):
                time_filter_expr = build_event_window_filter(
                    datetime_to_epoch_ms(parsed.time_window.start),
                    datetime_to_epoch_ms(parsed.time_window.end),
                )
            extra = await self._older_candidates(
                keyword, qvec or None, scopes, list(candidates), user_id, relationship_id, chat_lease,
                coarse_threshold, aliases=resolved_aliases, diag=older_diag, limit_per_scope=older_limit,
                filter_expr=time_filter_expr,
            )
            # If event-time SQL pushdown returned 0 verified rows cleanly, retry once without
            # time_filter_expr so rescheduled events or mis-parsed time words never hard-kill recall.
            if (
                not extra
                and time_filter_expr is not None
                and not older_diag.get("degraded")
                and older_diag.get("reason") not in ("store_unavailable", "incomplete_lease")
            ):
                fallback_diag: dict[str, Any] = {}
                extra = await self._older_candidates(
                    keyword, qvec or None, scopes, list(candidates), user_id, relationship_id, chat_lease,
                    coarse_threshold, aliases=resolved_aliases, diag=fallback_diag, limit_per_scope=older_limit,
                    filter_expr=None,
                )
                older_diag.update(fallback_diag)
            for row, sim in extra:
                mid = row["id"]
                shared = row["scope_type"] == "shared"
                is_chat_row = (not shared) and row.get("field") == "chat"
                raw_ver = row.get("version")
                ledger_ver = raw_ver if type(raw_ver) is int and raw_ver > 0 else None
                row_imp = normalize_importance_category(row.get("importance_category"))
                row_tier = normalize_memory_tier(row.get("memory_tier"))
                recalled.append(RecalledMemory(
                    mem_id=mid, domain="shared_fact" if shared else "personal_inferred",
                    content=row["content"].strip(), score=0.0, memory_type=row["field"],
                    source="supabase_ledger",
                    updated_at=_ledger_time(row.get("updated_at")),
                    event_at=_ledger_time(row.get("event_at")),
                    importance_category=row_imp,
                    memory_tier=row_tier,
                    can_draft=is_chat_row,
                    ledger_version=ledger_ver,
                    owner_id=str(row["owner_id"]) if row.get("owner_id") else None,
                    relationship_id=str(row["relationship_id"]) if row.get("relationship_id") else None,
                    scope_type=row.get("scope_type"),
                    field_name=row.get("field"),
                    companion_global=(not shared) and (row.get("companion_global") is True),
                ))
                decays[mid] = tiered_recency_decay(
                    recalled[-1].updated_at,
                    importance_category=recalled[-1].importance_category,
                    memory_type=recalled[-1].memory_type,
                    domain=recalled[-1].domain,
                    field_name=recalled[-1].field_name,
                    now=now,
                )
                if is_chat_row:
                    chat_mem_ids.add(mid)
                if sim is not None and math.isfinite(sim):
                    scores["ledger:" + mid] = sim
            steps.append(RecallStep(
                stage="older_expand",
                channel="older",
                in_count=len(candidates),
                out_count=len(extra),
                cost_ms=(perf_counter() - t_older) * 1000.0,
                degraded=str(older_diag.get("degraded") or ""),
                detail={
                    "triggered": True,
                    "scope_count": len(scopes),
                    "solo": relationship_id is None,
                    **({"older_fetched": older_diag["older_fetched"]} if "older_fetched" in older_diag else {}),
                    **({"older_verified": older_diag["older_verified"]} if "older_verified" in older_diag else {}),
                    **({"reason": older_diag["reason"]} if "reason" in older_diag else {}),
                },
            ))
        else:
            steps.append(RecallStep(
                stage="older_expand",
                channel="older",
                in_count=len(candidates),
                out_count=0,
                cost_ms=(perf_counter() - t_older) * 1000.0,
                detail={"triggered": False, "skipped": True, "solo": relationship_id is None},
            ))

        t_fuse = perf_counter()
        non_prefs = [m for m in recalled if m.domain != "personal_preference"]
        rank_pool = recalled if rerank_preferences else non_prefs
        fuse_coarse_threshold = _coarse_semantic_threshold(
            self._settings.embedding_model,
            rerank_active=rerank_active,
            small_pool=len(non_prefs) <= 20,
        )
        doc_tokens = [tokenize_zh_search(m.content) for m in rank_pool] if fusion_mode != "legacy" else []
        bm25_raw_list = bm25_scores(parsed.tokens, doc_tokens) if (fusion_mode != "legacy" and rank_pool) else [0.0] * len(rank_pool)
        q_token_set = set(parsed.tokens)
        bj_now = (now.astimezone(BEIJING_TZ) if (now and now.tzinfo) else (now.replace(tzinfo=BEIJING_TZ) if now else datetime.now(BEIJING_TZ)))

        signal_rows: list[CandidateSignals] = []
        time_matched_ids: set[str] = set()
        alias_hit_ids: set[str] = set()
        for idx, item in enumerate(rank_pool):
            semantic = scores.get("ledger:" + item.mem_id)
            legacy_lex = lexical_relevance(
                keyword, item.content, _overlap(query_terms, item.content), has_vector=semantic is not None,
            )
            if embed_text != keyword:
                stripped_lex = lexical_relevance(
                    embed_text, item.content, _overlap(embed_terms, item.content), has_vector=semantic is not None,
                )
                legacy_lex = max(legacy_lex, stripped_lex)

            alias_hit = False
            if resolved_aliases:
                text_lower = item.content.lower()
                if keyword.lower() not in text_lower and any(a in text_lower for a in resolved_aliases):
                    alias_hit = True
                    alias_hit_ids.add(item.mem_id)

            matched_set = (q_token_set & set(doc_tokens[idx])) if (fusion_mode != "legacy" and q_token_set) else set()
            matched_terms = len(matched_set)
            has_ascii_match = any(tok.isascii() and len(tok) >= 3 for tok in matched_set)

            time_boost = 0.0
            time_standalone = 0.0
            if self._settings.memory_time_filter_enabled and parsed.time_window is not None:
                event_matches = item.event_at is not None and parsed.time_window.contains(item.event_at)
                content_matches = content_matches_time_window(
                    item.content,
                    parsed.time_window,
                    now=bj_now,
                    reference_time=item.updated_at or bj_now,
                )
                if event_matches or content_matches:
                    time_matched_ids.add(item.mem_id)
                    time_boost = 0.08 if event_matches else 0.06
                    if not parsed.time_stripped:
                        time_standalone = 0.35 if event_matches else 0.32
                    elif event_matches and (matched_terms >= 1 or legacy_lex > 0.0):
                        time_standalone = 0.32
            signal_rows.append(
                CandidateSignals(
                    item_id=item.mem_id,
                    legacy_lexical=legacy_lex,
                    bm25_raw=bm25_raw_list[idx],
                    bm25_matched_terms=matched_terms,
                    query_unique_terms=len(q_token_set),
                    has_ascii_match=has_ascii_match,
                    vector_score=semantic,
                    alias_hit=alias_hit,
                    time_boost=time_boost,
                    time_standalone_score=time_standalone,
                )
            )

        fused_map = fuse_candidates(
            signal_rows,
            mode=fusion_mode,
            strict_vector_threshold=strict_threshold,
            coarse_vector_threshold=fuse_coarse_threshold,
        )
        words: dict[str, float] = {}
        meanings: dict[str, float] = {}
        bm25_hits = 0
        for item in rank_pool:
            fs = fused_map[item.mem_id]
            item.score = fs.uncalibrated_score
            if fs.lexical_signal > 0.0:
                words[item.mem_id] = fs.lexical_signal
            if fs.bm25_admitted:
                bm25_hits += 1
            if fs.vector_signal > 0.0:
                meanings[item.mem_id] = fs.vector_signal
            if fs.winning_channel == "semantic":
                item.source = f"{self._vector_backend}_semantic"
        bonus = agreement_bonus(words, meanings)

        # Exact per-domain dedup before rerank (never collapses personal and shared provenance).
        # On forget/cleanup turns (`preserve_chat_refs=True`), keep distinct forgettable personal
        # memory IDs separate even when two entries share identical text.
        deduped: dict[tuple[str, str, str], RecalledMemory] = {}
        for item in recalled:
            keep_distinct_id = (
                preserve_chat_refs
                and item.domain not in ("shared_fact", "shared_ltm", "personal_preference")
                and (item.can_draft or item.field_name in ("chat", "inferred"))
            )
            key = (item.domain, item.content.strip().lower(), item.mem_id if keep_distinct_id else "")
            prev = deduped.get(key)
            if prev is None:
                deduped[key] = item
                continue
            item_key = (
                1 if item.can_draft else 0,
                fused_map[item.mem_id].coarse_score if item.mem_id in fused_map else item.score,
                item.score,
            )
            prev_key = (
                1 if prev.can_draft else 0,
                fused_map[prev.mem_id].coarse_score if prev.mem_id in fused_map else prev.score,
                prev.score,
            )
            if item_key > prev_key:
                deduped[key] = item
        steps.append(RecallStep(
            stage="fuse",
            channel="hybrid",
            in_count=len(recalled),
            out_count=len(deduped),
            cost_ms=(perf_counter() - t_fuse) * 1000.0,
            detail={
                "fusion_mode": fusion_mode,
                "lexical_hits": len(words),
                "bm25_hits": bm25_hits,
                "vector_hits": len(meanings),
                "time_boost_hits": len(time_matched_ids),
                "deduped_count": len(deduped),
            },
        ))

        if rerank_preferences:
            prefs: list[RecalledMemory] = []
            deduped_others = list(deduped.values())
        else:
            prefs = [m for m in deduped.values() if m.domain == "personal_preference"]
            deduped_others = [m for m in deduped.values() if m.domain != "personal_preference"]

        # Optional async cloud cross-encoder rerank (strictly respects memory_rerank_include_chat=False).
        calibrated = False
        reranked_pool: list[RecalledMemory] = []
        held_back_chat: list[RecalledMemory] = []
        if rerank_active and reranker is not None:
            t_rerank = perf_counter()
            include_chat = bool(self._settings.memory_rerank_include_chat)
            eligible: list[RecalledMemory] = []
            pref_fallback_candidates: list[RecalledMemory] = []
            for m in deduped_others:
                if (m.mem_id in chat_mem_ids) and not include_chat:
                    held_back_chat.append(m)
                    continue
                if fused_map[m.mem_id].coarse_score > 0.0:
                    eligible.append(m)
                elif rerank_preferences and m.domain == "personal_preference":
                    pref_fallback_candidates.append(m)
            eligible.sort(
                key=lambda m: (fused_map[m.mem_id].coarse_score, m.score),
                reverse=True,
            )
            if pref_fallback_candidates and len(eligible) < 20:
                eligible.extend(pref_fallback_candidates[: 20 - len(eligible)])
            rerank_batch = eligible[:20]

            if not rerank_batch:
                reason = "chat_excluded" if held_back_chat else "no_coarse_candidates"
                steps.append(RecallStep(
                    stage="rerank",
                    channel=reranker.dialect,
                    in_count=0,
                    out_count=0,
                    cost_ms=(perf_counter() - t_rerank) * 1000.0,
                    detail={
                        "skipped": True,
                        "calibrated": False,
                        "reason": reason,
                        "rerank_dialect": reranker.dialect,
                        "rerank_excluded_chat": len(held_back_chat),
                    },
                ))
            else:
                # Retain the original time phrase (keyword) so the Cross-Encoder can judge temporal relevance.
                rerank_query = keyword or embed_text
                if resolved_aliases:
                    extra_aliases = [a for a in resolved_aliases if a and a not in rerank_query]
                    if extra_aliases:
                        rerank_query = f"{rerank_query} {' '.join(extra_aliases)}"
                rr = await reranker.rerank(rerank_query, [m.content for m in rerank_batch])
                if rr.calibrated and len(rr.scores) == len(rerank_batch):
                    for item, r_score in zip(rerank_batch, rr.scores):
                        boosted = r_score + (0.04 if item.mem_id in time_matched_ids else 0.0)
                        item.score = min(1.0, max(0.0, boosted))
                    rerank_batch.sort(key=lambda m: m.score, reverse=True)
                    reranked_pool = rerank_batch
                    calibrated = True
                steps.append(RecallStep(
                    stage="rerank",
                    channel=rr.dialect,
                    in_count=len(rerank_batch),
                    out_count=len(reranked_pool) if calibrated else len(rerank_batch),
                    cost_ms=(perf_counter() - t_rerank) * 1000.0,
                    degraded=rr.error_type,
                    detail={
                        "calibrated": calibrated,
                        "rerank_dialect": rr.dialect,
                        "rerank_excluded_chat": len(held_back_chat),
                        **({"error_type": rr.error_type} if rr.error_type else {}),
                        **({"reason": rr.reason} if rr.reason else {}),
                    },
                ))

        t_thresh = perf_counter()
        secondary_reordered = 0
        if calibrated:
            passed_rr, thr_detail = apply_threshold(
                reranked_pool,
                calibrated=True,
                min_score=self._settings.memory_rerank_min_score,
                min_score_ratio=self._settings.memory_rerank_min_score_ratio,
                min_results=0,
            )
            if alias_hit_ids:
                kept_ids = {m.mem_id for m in passed_rr}
                alias_extras = [
                    m for m in reranked_pool
                    if m.mem_id in alias_hit_ids
                    and m.mem_id not in kept_ids
                    and m.score >= self._settings.memory_rerank_min_score
                ]
                if alias_extras:
                    passed_rr = sorted([*passed_rr, *alias_extras], key=lambda m: m.score, reverse=True)
            passed_rr, sec_detail = secondary_rank_with_detail(
                passed_rr,
                calibrated=True,
                score_band=0.05,
                tau_days=30.0,
                now=now,
            )
            secondary_reordered = int(sec_detail.get("secondary_reordered", 0))
            local_chat_hits = sorted(
                (m for m in held_back_chat if m.score >= 0.25),
                key=lambda m: rank_score(m.score, decays[m.mem_id]),
                reverse=True,
            )
            relevant_ordered = (
                sorted([*passed_rr, *local_chat_hits], key=lambda m: m.score, reverse=True)
                if local_chat_hits
                else passed_rr
            )
            others = relevant_ordered
            used_threshold = self._settings.memory_rerank_min_score
        else:
            others = sorted(
                deduped_others,
                key=lambda m: (
                    m.score >= 0.25,
                    rank_score(m.score, decays[m.mem_id]) + bonus.get(m.mem_id, 0.0),
                ),
                reverse=True,
            )
            passed_uncal, thr_detail = apply_threshold(
                others,
                calibrated=False,
                min_score=0.25,
                min_score_ratio=0.0,
                min_results=0,
            )
            passed_ids = {m.mem_id for m in passed_uncal}
            relevant_ordered = [m for m in others if m.mem_id in passed_ids]
            used_threshold = 0.25

        relevant_count = len(relevant_ordered)
        steps.append(RecallStep(
            stage="threshold",
            channel="",
            in_count=len(reranked_pool) if calibrated else len(others),
            out_count=relevant_count,
            cost_ms=(perf_counter() - t_thresh) * 1000.0,
            detail={
                "relevant_count": relevant_count,
                "threshold": used_threshold,
                "calibrated": calibrated,
                **({"secondary_reordered": secondary_reordered} if calibrated else {}),
            },
        ))

        t_pack = perf_counter()
        dedup_dropped = 0
        pack_detail: dict[str, Any] = {}
        if self._settings.memory_pack_enabled:
            deduped_rel, dedup_dropped = deduplicate_near_duplicates(
                relevant_ordered,
                preserve_chat_refs=preserve_chat_refs,
            )
            packed_rel, pack_detail = pack_recalled_memories(
                parsed.tokens,
                deduped_rel,
                max_tokens=1800,
                top_k=top_k,
                now=now,
            )
        else:
            packed_rel = relevant_ordered[:top_k]

        if calibrated:
            packed = prefs + packed_rel
        else:
            sub_threshold = [m for m in others if m.score < 0.25][:max(0, top_k - len(packed_rel))]
            packed = prefs + packed_rel + sub_threshold

        steps.append(RecallStep(
            stage="pack",
            channel="",
            in_count=len(deduped),
            out_count=len(packed),
            cost_ms=(perf_counter() - t_pack) * 1000.0,
            detail={
                "top_k": top_k,
                "prefs_count": len(prefs),
                "dedup_dropped": dedup_dropped,
                "pack_enabled": self._settings.memory_pack_enabled,
                **({"budget_tokens": pack_detail["budget_tokens"]} if "budget_tokens" in pack_detail else {}),
                **({"packed_tokens": pack_detail["packed_tokens"]} if "packed_tokens" in pack_detail else {}),
            },
        ))

        if trajectory is not None:
            trajectory.extend(steps)
        try:
            record_recall(
                steps,
                total_ms=(perf_counter() - total_start) * 1000.0,
                relevant_count=relevant_count,
            )
        except Exception:
            pass
        return packed

    async def expand_personal_memories_for_consolidation(
        self,
        *,
        query: str,
        user_id: str,
        relationship_id: str | None,
        existing_memories: list[dict[str, Any]],
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Expand a full 25-row consolidation window with up to `limit` verified personal memories.

        Strictly isolated to `personal:{user_id}` confirmed portraits and revalidated
        against PostgreSQL (`extend_chat_recall`) with version + SHA-256 checks.
        Degrades cleanly to `[]` if vector store or embeddings are unavailable.
        """
        safe_limit = max(0, min(int(limit), 8))
        cleaned_query = (query or "").strip()
        if not safe_limit or not cleaned_query or not user_id:
            return []
        if not self._supabase or not isinstance(self._vector_store, PGVectorBaseVectorStore):
            return []

        exclude_ids = {str(row["id"]) for row in existing_memories if row.get("id")}
        exclude_docs = [f"ledger:{mid}" for mid in sorted(exclude_ids)]
        personal_scope = self.personal_scope(user_id)

        qvec: list[float] | None = None
        if self._embedder and self._settings.embedding_configured and semantic_query(cleaned_query):
            try:
                qvec = await self.embed_query_scoped(
                    query=cleaned_query,
                    user_id=user_id,
                    relationship_id=relationship_id,
                )
            except Exception as exc:
                logger.warning("Consolidation expansion embedding degraded (%s)", type(exc).__name__)
                qvec = None

        threshold = _coarse_semantic_threshold(
            self._settings.embedding_model,
            rerank_active=bool(self._settings.memory_rerank_configured),
        )
        try:
            hints = await self._vector_store.rank_scope_hints(
                self._SEMANTIC_COLLECTION,
                qvec or None,
                [personal_scope],
                exclude_docs,
                threshold,
                keyword=cleaned_query[:240],
                limit_per_scope=min(16, safe_limit * 2),
            )
        except Exception as exc:
            logger.warning("Consolidation expansion hints unavailable (%s)", type(exc).__name__)
            return []
        if not hints:
            return []

        verified_rows: list[dict[str, Any]] = []
        seen_ids = set(exclude_ids)
        # extend_chat_recall caps kept_personal at 6 per standalone call; slice into
        # at most 2 bounded calls to reach up to 8 verified personal portraits.
        for offset in (0, 6):
            if len(verified_rows) >= safe_limit:
                break
            chunk = hints[offset : offset + 12]
            if not chunk:
                break
            try:
                rows = await self._supabase.rpc_as_admin(
                    "extend_chat_recall",
                    {
                        "p_owner": user_id,
                        "p_relationship": relationship_id,
                        "p_request": None,
                        "p_token": None,
                        "p_candidates": [{"id": h["id"], "version": h["version"]} for h in chunk],
                    },
                )
            except Exception as exc:
                logger.warning("Consolidation expansion revalidation failed (%s)", type(exc).__name__)
                break
            if not isinstance(rows, list):
                break
            by_id = {h["id"]: h for h in chunk}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                mid = str(row.get("id") or "")
                hint = by_id.get(mid)
                if not mid or mid in seen_ids or not hint:
                    continue
                if hint.get("version") != row.get("version"):
                    continue
                if (
                    row.get("scope_type") != "personal"
                    or row.get("owner_id") != user_id
                    or row.get("field") != "inferred"
                    or row.get("relationship_id") not in (None, relationship_id)
                ):
                    continue
                content = str(row.get("content") or "").strip()
                if (
                    not content
                    or hint.get("scope_id") != personal_scope
                    or hashlib.sha256(content.encode()).hexdigest() != hint.get("content_sha256")
                ):
                    continue
                seen_ids.add(mid)
                verified_rows.append(
                    {
                        "id": mid,
                        "version": row["version"],
                        "content": content,
                        "type": row.get("memory_type") or "pattern",
                        "state": "confirmed",
                        **({"created_at": row["created_at"]} if row.get("created_at") else {}),
                        **({"updated_at": row["updated_at"]} if row.get("updated_at") else {}),
                        **({"user_authored": bool(row["user_authored"])} if "user_authored" in row else {}),
                    }
                )
                if len(verified_rows) >= safe_limit:
                    break
        return verified_rows
