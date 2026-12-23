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
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from openjiuwen.core.foundation.store import InMemoryKVStore
from openjiuwen.core.foundation.store.db.default_db_store import DefaultDbStore
from openjiuwen.core.foundation.store.kv.db_based_kv_store import DbBasedKVStore
from openjiuwen.core.memory import LongTermMemory, MemoryEngineConfig

from app.auth import SupabaseBridge
from app.config import Settings
from app.memory.relevance import (
    agreement_bonus, lexical_relevance, lexical_topic, measurement_subjects, needs_subject,
    ownership_bonus, rank_score, recall_aliases, recall_topic, required_measurement, semantic_query,
    semantic_threshold,
)
from app.llm import build_embedding, build_model_configs
from app.memory.pgvector_adapter import (
    InMemoryBaseVectorStore,
    PGVectorBaseVectorStore,
    compute_vector_doc_fingerprint,
)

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


def recency_decay(updated_at: str | datetime | None, *, half_life_days: float = 45.0) -> float:
    """Exponential Ebbinghaus-style salience decay in [0.25, 1.0]."""
    dt = _ledger_time(updated_at)
    if dt is None:
        return 0.85
    age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    decayed = math.exp(-math.log(2.0) * age_days / half_life_days)
    return max(0.25, min(1.0, decayed))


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
    evidence_limit: str | None = None
    alias_only: bool = False
    can_draft: bool = False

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


def _chat_leads(
    rows: list[RecalledMemory], ids: set[str], question: str, topic: str,
) -> None:
    """Find short anchors shared by a user question, the chosen query and a saved quote."""
    # Chinese compounds often share just one substantive character with
    # a more general category. Never search on function words alone.
    ignored = set("我你他她它们的了过一下在是有也就很都没不想要把给让怎么还记得说这那之前最近以前吗呢什么帮知道喜欢平时常")

    def anchors(text: str) -> set[str]:
        return set(re.findall(r"[\u3400-\u9fff]", text[:600])) - ignored

    # An alternative can match a whole phrase above. Do not pool isolated
    # characters across alternatives to make an unrelated quote look relevant.
    asked = anchors(question)
    terms = [anchors(term) for term in topic.split()]
    shared = [(term & asked, len(term)) for term in terms if term & asked]
    simple = re.fullmatch(r"[\u3400-\u9fff]{2,}", topic)
    head, tail = topic[:2], topic[-2:]
    boundary = re.compile(re.escape(head) + r"(?:$|[^\u3400-\u9fff]|[" + "".join(sorted(ignored)) + "])")
    use_head = simple and len(topic) >= 4 and head in question and len(anchors(head)) == 2
    use_tail = simple and len(topic) >= 4 and tail in question and len(anchors(tail)) == 2 and not needs_subject(tail)
    weak = []
    for row in rows:
        if row.mem_id not in ids or row.evidence_limit:
            continue
        words = anchors(row.content)
        # A two-character subject can appear before an attribute or after a
        # qualifier. A shared prefix inside a different compound is not enough.
        pair = (
            (use_head and head in row.content and (needs_subject(topic[2:]) or boundary.search(row.content)))
            or (use_tail and tail in row.content)
        )
        if row.score >= 0.25:
            # Short quotes can cross the cosine threshold on one stray character.
            if not simple or topic in row.content:
                continue
            if not pair and len(terms[0] & words) * 2 > len(terms[0]):
                continue
            row.score = 0.0
        best = 2 if pair else 0
        for common, size in shared:
            count = len(common & words)
            # Keep a short category clue when the user names only one
            # character of it. A longer topic needs more than half its
            # anchors so a shared prefix alone generally cannot qualify.
            if count * 2 > size or (size == 2 and len(common) == count == 1):
                best = max(best, count)
        if best:
            weak.append((best, row))
    for count, item in sorted(weak, key=lambda entry: entry[0], reverse=True)[:2]:
        item.score = min(0.29, 0.25 + 0.01 * count)
        item.evidence_limit = "仅部分文字相同，核对原话的对象和条件，不相关就忽略，不足以直接判定要修改的记录。"


class DualDomainMemoryService:
    """Orchestrates openJiuwen LongTermMemory with 知间's dual-domain privacy & decay rules."""

    def __init__(self, settings: Settings, *, supabase: SupabaseBridge | None = None) -> None:
        self._settings = settings
        self._supabase = supabase
        self._ltm: LongTermMemory | None = None
        self._vector_store: PGVectorBaseVectorStore | InMemoryBaseVectorStore | None = None
        self._embedder: Any = None
        self._pending_embeddings: dict[_EmbeddingKey, _EmbeddingBatch] = {}
        self._pg_engine: AsyncEngine | None = None
        self._vector_backend: str = "lexical_only"
        self._agreement_projection = {
            "version": 1, "model": settings.embedding_model, "dim": settings.embedding_dim,
        }
        self._projection_registered = False
        self._initialized = False

    _SEMANTIC_COLLECTION = "zhijian_semantic_memories"

    @property
    def vector_backend(self) -> str:
        return self._vector_backend

    @property
    def vector_store(self) -> PGVectorBaseVectorStore | InMemoryBaseVectorStore | None:
        return self._vector_store

    @property
    def ltm_ready(self) -> bool:
        return self._initialized and self._ltm is not None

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
        """Initialize openJiuwen LongTermMemory (pgvector when DATABASE_URL is set, else in-memory)."""
        if self._initialized:
            return
        if not self._settings.llm_configured:
            logger.info("LLM not configured; DualDomainMemoryService running in lexical rerank mode.")
            self._vector_backend = "lexical_only"
            return

        client_cfg, req_cfg = build_model_configs(self._settings, temperature=0.2, max_tokens=1024)
        embed_pair = build_embedding(self._settings)
        embedder = embed_pair[1] if embed_pair else None

        ltm = LongTermMemory()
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
            kv_store = DbBasedKVStore(self._pg_engine)
            db_store = DefaultDbStore(self._pg_engine)
            vector_store = PGVectorBaseVectorStore(self._pg_engine, agreement_projection=self._agreement_projection)
            self._vector_backend = "pgvector"
        else:
            kv_store = InMemoryKVStore()
            db_store = None
            vector_store = InMemoryBaseVectorStore()
            self._vector_backend = "in_memory_vector" if embedder else "lexical_only"

        await ltm.register_store(
            kv_store=kv_store,
            vector_store=vector_store,
            db_store=db_store,
            embedding_model=embedder,
        )
        ltm.set_config(
            MemoryEngineConfig(
                default_model_cfg=req_cfg,
                default_model_client_cfg=client_cfg,
            )
        )
        self._ltm = ltm
        self._vector_store = vector_store
        self._embedder = embedder
        self._initialized = True
        logger.info("openJiuwen LongTermMemory initialized (backend=%s)", self._vector_backend)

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

        valid_entries: list[tuple[str, int | None, str, str, str, str, str, str]] = []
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
            valid_entries.append((doc_id, version, scope_id, owner_id, content, mem_type, updated_at, fingerprint))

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
            entry for entry in valid_entries if existing_fingerprints.get(entry[0]) != entry[-1]
        ]
        unchanged = len(valid_entries) - len(entries_to_embed)

        docs: list[dict[str, Any]] = []
        if entries_to_embed:
            # The PostgreSQL formatter supplies a live progress prefix. Only the
            # embedding ignores it. Keep display text and change detection exact.
            inputs: dict[_EmbeddingKey, str] = {}
            projected: dict[str, str] = {}
            for doc_id, _, scope_id, owner_id, content, mem_type, _, fingerprint in entries_to_embed:
                key = fingerprint
                if not owner_id and mem_type == "shared_fact" and scope_id.startswith("shared:"):
                    stable = _AGREEMENT_STATUS.sub("共同约定：", content)
                    if stable != content:
                        key = compute_vector_doc_fingerprint(scope_id, owner_id, stable)
                        projected[doc_id] = key
                        content = stable
                inputs[key] = content
            vectors = await self._embed_batch(inputs)
            for doc_id, version, scope_id, owner_id, content, mem_type, updated_at, fingerprint in entries_to_embed:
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
                        "content": content,
                        "embedding": list(vector),
                        "metadata": {
                            **projection,
                            "memory_type": mem_type,
                            "updated_at": updated_at,
                            "ledger_version": version,
                            "content_hash": fingerprint,
                            "source": "supabase_ledger",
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
        if self._pg_engine is not None:
            await self._pg_engine.dispose()
            self._pg_engine = None

    async def _older_candidates(
        self, query: str, qvec: list[float] | None, scopes: list[str], exclude: list[str],
        user_id: str, relationship_id: str, lease: tuple[str, str] | None, threshold: float,
        aliases: tuple[str, ...] = (),
    ) -> list[tuple[dict[str, Any], float | None]]:
        """Ask the ledger to authorize hints. Vector storage never supplies prompt text."""
        if not self._supabase or not isinstance(self._vector_store, PGVectorBaseVectorStore):
            return []
        if lease is not None and not all(lease):
            return []
        try:
            hints = await self._vector_store.rank_scope_hints(
                self._SEMANTIC_COLLECTION, qvec, scopes, exclude, threshold, keyword=query.strip(),
                aliases=aliases,
            )
        except Exception as exc:
            logger.warning("Older memory ranking unavailable (%s)", type(exc).__name__)
            return []
        if not hints:
            return []
        # Active conversations require both lease fields. Only the standalone
        # endpoint performs read-only authorization with both fields null.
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
            if row.get("scope_type") == "shared" and row.get("relationship_id") == relationship_id:
                scope = self.shared_scope(relationship_id)
            elif (row.get("scope_type") == "personal" and row.get("owner_id") == user_id
                  and row.get("relationship_id") in (None, relationship_id)):
                scope = self.personal_scope(user_id)
            else:
                continue
            content = (row.get("content") or "").strip()
            if (scope not in scopes or scope != hint["scope_id"] or not content
                    or hashlib.sha256(content.encode()).hexdigest() != hint["content_sha256"]):
                continue
            verified.append((row, hint["score"]))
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
        evidence_question: str | None = None,
        chat_question: str | None = None,
    ) -> list[RecalledMemory]:
        """Rank current authorized memories, scoped to the user and optional relationship.

        When `relationship_id` is None (pure personal solo assistant), strictly restricts recall
        to the user's personal scope (`personal:{user_id}`) and never reads any shared/space memory.
        """
        recalled: list[RecalledMemory] = []

        candidates: dict[str, dict[str, Any]] = {}
        scores: dict[str, float] = {}
        decays: dict[str, float] = {}
        chat_ids: set[str] = set()
        # Only the chat tool propagates the caveat on an alternative match.
        # The standalone endpoint may use a literal pipe in its search text.
        aliases: tuple[str, ...] = ()
        if chat_lease and len(chat_lease) == 2 and all(isinstance(p, str) and p.strip() for p in chat_lease):
            query, aliases = recall_aliases(query)
        measurement = required_measurement(evidence_question or query)
        query = recall_topic(query)
        unbound = needs_subject(query)
        keyword = lexical_topic(query)
        query_terms = _char_bigrams(keyword)
        subjects = measurement_subjects(keyword)
        threshold = semantic_threshold(self._settings.embedding_model)
        # 1) Score & filter Supabase-authorized memories (guarantees user consent/revocation compliance)
        for idx, row in enumerate(confirmed_memories):
            content = str(row.get("content") or row.get("answer") or "").strip()
            if not content:
                continue
            kind = str(row.get("kind") or row.get("memory_type") or row.get("source") or "inferred")
            field_name = str(row.get("field") or "")
            is_shared = "shared" in kind or field_name == "shared" or row.get("scope_type") == "shared"
            if memory_scope is not None and memory_scope != ("shared" if is_shared else "personal"):
                continue
            if row.get("relationship_id") and str(row["relationship_id"]) != relationship_id:
                continue
            if is_shared and not relationship_id:
                continue
            if not is_shared and row.get("owner_id") and str(row["owner_id"]) != user_id:
                continue
            # Explicit user onboarding preferences always remain available to LLM prompt
            # with high baseline relevance, tagged distinctly as personal_preference.
            is_pref = (
                kind in ("preference", "profile", "user_preference")
                or field_name in ("care", "conflict", "tone", "avoid", "focus")
                or "question_key" in row
            )
            score = (0.75 + 0.25 * _overlap(query_terms, content)) if is_pref else 0.0
            domain = (
                "personal_preference"
                if is_pref
                else ("shared_fact" if is_shared else "personal_inferred")
            )
            recalled.append(
                RecalledMemory(
                    mem_id=str(row.get("id") or f"sb_{idx}"),
                    domain=domain,
                    content=content,
                    score=score,
                    memory_type=kind,
                    source="supabase_ledger",
                    updated_at=_ledger_time(row.get("updated_at")),
                )
            )

            if not is_pref:
                decays[recalled[-1].mem_id] = recency_decay(recalled[-1].updated_at or row.get("created_at"))
            if field_name == "chat" and chat_question and chat_lease:
                chat_ids.add(recalled[-1].mem_id)
            # Private chat excerpts never enter the shared vector pipeline.
            if not is_pref and field_name != "chat" and not unbound and row.get("id"):
                scope = self.shared_scope(str(relationship_id)) if is_shared else self.personal_scope(user_id)
                key = "ledger:" + str(row["id"])
                candidates[key] = {"doc_id": key, "scope_id": scope, "version": row.get("version")}

        # The ledger is the only source ingested by the worker. The SDK's second
        # search embeds again before even checking that its own collections exist.
        qvec = None
        if (candidates and semantic_query(query) and self._vector_store
                and self._embedder and self._settings.embedding_configured):
            try:
                qvec = await self.embed_query_scoped(
                    query=query, user_id=user_id, relationship_id=relationship_id,
                )
                if qvec:
                    hits = await self._vector_store.rank_ledger(
                        self._SEMANTIC_COLLECTION, list(qvec), list(candidates.values())
                    )
                    authorized = {"ledger:" + m.mem_id: m.content for m in recalled}
                    for key, content, sim in hits:
                        if key in candidates and authorized.get(key) == content and math.isfinite(sim):
                            scores[key] = sim

            except Exception as exc:
                logger.warning("Ledger ranking unavailable (%s)", type(exc).__name__)

        # Only a full initial page can have older candidates. Reuse the same
        # embedding across both scopes and keep authorization failures fatal.
        if relationship_id and len(candidates) >= 32:
            scopes = [scope for scope in (self.personal_scope(user_id), self.shared_scope(relationship_id))
                      if sum(c["scope_id"] == scope for c in candidates.values()) >= 32]
            if scopes:
                extra = await self._older_candidates(
                    keyword, qvec or None, scopes, list(candidates), user_id, relationship_id, chat_lease, threshold,
                    aliases=aliases,
                )
                for row, sim in extra:
                    mid = row["id"]
                    shared = row["scope_type"] == "shared"
                    recalled.append(RecalledMemory(
                        mem_id=mid, domain="shared_fact" if shared else "personal_inferred",
                        content=row["content"].strip(), score=0.0, memory_type=row["field"],
                        source="supabase_ledger",
                        updated_at=_ledger_time(row.get("updated_at")),
                    ))
                    decays[mid] = recency_decay(recalled[-1].updated_at)
                    if sim is not None and math.isfinite(sim):
                        scores["ledger:" + mid] = sim

        words: dict[str, float] = {}
        meanings: dict[str, float] = {}
        unverified_subjects: set[str] = set()
        for item in recalled:
            if item.domain == "personal_preference" or unbound:
                continue
            semantic = scores.get("ledger:" + item.mem_id)
            item.score = lexical_relevance(
                keyword, item.content, _overlap(query_terms, item.content), has_vector=semantic is not None,
            )
            if item.score:
                words[item.mem_id] = item.score
            if semantic is not None and semantic >= threshold:
                meanings[item.mem_id] = semantic
                if semantic > item.score:
                    item.score = semantic
                    item.source = f"{self._vector_backend}_semantic"
            if subjects and not any(term in item.content for term in subjects):
                unverified_subjects.add(item.mem_id)
                item.evidence_limit = "未核实是同一对象，不可把这里的数值用于所问对象。"
            elif measurement and not measurement.search(item.content):
                item.evidence_limit = "仅支持相关背景，缺少所问的明确数值，不可据此推算。"
            # The standalone API does not expose the warning. Keep uncertain
            # measurements out of that path even for high semantic matches.
            if item.evidence_limit and evidence_question is None:
                item.score = 0.0
            elif aliases:
                # Alternatives only add literal leads. They neither boost the
                # primary vector score nor count towards rank agreement.
                text_lower = item.content.lower()
                if keyword.lower() not in text_lower and any(a in text_lower for a in aliases):
                    item.score = max(0.30, item.score)
                    if measurement:
                        unverified_subjects.add(item.mem_id)
                    if not item.evidence_limit:
                        item.alias_only = not measurement
                        item.evidence_limit = (
                            "仅命中其他表述，未核实是同一对象，不可直接套用数值。"
                            if measurement else "仅命中其他表述，只作线索，需核实对象和事实。"
                        )
        if chat_ids and chat_question and not unbound and not measurement:
            # User excerpts have no semantic vector. Keep a few weaker literal
            # leads separate from direct matches, never as proof of identity.
            _chat_leads(recalled, chat_ids, chat_question, keyword)
        bonus = agreement_bonus(words, meanings)

        # Deduplicate by normalized text while keeping highest score
        deduped: dict[str, RecalledMemory] = {}
        for item in recalled:
            key = item.content.strip().lower()
            prev = deduped.get(key)
            if prev is None or item.score > prev.score:
                deduped[key] = item

        # Always keep user preferences + top_k highest-scoring contextual memories
        prefs = [m for m in deduped.values() if m.domain == "personal_preference"]
        others = sorted(
            (m for m in deduped.values() if m.domain != "personal_preference"),
            key=lambda m: (
                m.score >= 0.25 and not m.evidence_limit,
                m.score >= 0.25 and m.mem_id not in unverified_subjects,
                rank_score(m.score, decays[m.mem_id]) + bonus.get(m.mem_id, 0.0)
                + (ownership_bonus(query, m.content) if m.domain == "personal_inferred" else 0.0),
            ),
            reverse=True,
        )
        return prefs + others[:top_k]
