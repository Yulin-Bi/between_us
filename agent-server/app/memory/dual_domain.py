"""Dual-Domain Privacy Memory Service built on openJiuwen LongTermMemory + MemUpdateChecker.

Enforces strict domain separation:
- Personal private domain: scope_id = "personal:{user_id}"
- Relationship shared domain: scope_id = "shared:{relationship_id}"

Combines:
1. openJiuwen `LongTermMemory` + `PGVectorBaseVectorStore` (semantic vector recall & LLM extraction)
2. openJiuwen `MemUpdateChecker` (LLM semantic conflict / redundancy resolution)
3. Query-aware hybrid reranking (semantic/lexical relevance + exponential time-decay salience)
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from openjiuwen.core.foundation.llm import UserMessage
from openjiuwen.core.foundation.store import InMemoryKVStore
from openjiuwen.core.foundation.store.db.default_db_store import DefaultDbStore
from openjiuwen.core.foundation.store.kv.db_based_kv_store import DbBasedKVStore
from openjiuwen.core.memory import (
    AgentMemoryConfig,
    LongTermMemory,
    MemoryEngineConfig,
    MemoryScopeConfig,
)
from openjiuwen.core.memory.manage.update.mem_update_checker import MemUpdateChecker

from app.config import Settings
from app.llm import build_embedding, build_llm, build_model_configs
from app.memory.pgvector_adapter import (
    InMemoryBaseVectorStore,
    PGVectorBaseVectorStore,
    compute_vector_doc_fingerprint,
)

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]")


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
    q = _char_bigrams(query)
    c = _char_bigrams(content)
    if not q or not c:
        return 0.0
    inter = len(q & c)
    return inter / math.sqrt(len(q) * len(c))


def recency_decay(updated_at: str | datetime | None, *, half_life_days: float = 45.0) -> float:
    """Exponential Ebbinghaus-style salience decay in [0.25, 1.0]."""
    if updated_at is None:
        return 0.85
    if isinstance(updated_at, str):
        try:
            dt = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        except ValueError:
            return 0.85
    else:
        dt = updated_at
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    decayed = math.exp(-math.log(2.0) * age_days / half_life_days)
    return max(0.25, min(1.0, decayed))


@dataclass
class RecalledMemory:
    mem_id: str
    domain: str  # "personal_preference" | "personal_inferred" | "shared_fact" | "openjiuwen_ltm"
    content: str
    score: float
    memory_type: str = "semantic"
    source: str = "supabase"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.mem_id,
            "domain": self.domain,
            "type": self.memory_type,
            "content": self.content,
            "score": round(self.score, 4),
            "source": self.source,
        }


class DualDomainMemoryService:
    """Orchestrates openJiuwen LongTermMemory with 知间's dual-domain privacy & decay rules."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._ltm: LongTermMemory | None = None
        self._vector_store: PGVectorBaseVectorStore | InMemoryBaseVectorStore | None = None
        self._embedder: Any = None
        self._pg_engine: AsyncEngine | None = None
        self._vector_backend: str = "lexical_only"
        self._initialized = False
        self._configured_scopes: set[str] = set()
        self._checker = MemUpdateChecker()

    _SEMANTIC_COLLECTION = "zhijian_semantic_memories"

    @property
    def vector_backend(self) -> str:
        return self._vector_backend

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
            vector_store = PGVectorBaseVectorStore(self._pg_engine)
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

    async def sync_ledger_vectors(
        self,
        active_memories: list[dict[str, Any]],
        *,
        prune_missing: bool = True,
        revalidate_fn: Any | None = None,
    ) -> dict[str, int]:
        """Incrementally synchronize authorized confirmed memories into pgvector and prune revoked ones.

        Only newly added or content-changed memories trigger an Embedding API call; unchanged
        vectors are skipped cleanly. Set `prune_missing=False` when syncing a per-user slice so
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

        active_doc_ids = {entry[0] for entry in valid_entries}
        if prune_missing:
            existing_fingerprints = await self._vector_store.list_doc_fingerprints(
                self._SEMANTIC_COLLECTION, prefix="ledger:"
            )
            existing_ledger_ids = set(existing_fingerprints.keys())
            legacy_distilled_ids = set(
                await self._vector_store.list_doc_ids(self._SEMANTIC_COLLECTION, prefix="distilled:")
            )
            stale_ids = sorted((existing_ledger_ids - active_doc_ids) | legacy_distilled_ids)
        else:
            # Foreground per-user sync: only query fingerprints for this user's active doc IDs
            # instead of scanning the entire vector table.
            existing_fingerprints = (
                await self._vector_store.list_doc_fingerprints(
                    self._SEMANTIC_COLLECTION, doc_ids=sorted(active_doc_ids)
                )
                if active_doc_ids
                else {}
            )
            stale_ids = []

        # Strictly incremental: only embed docs that are new or whose (scope_id, user_id, content) changed
        entries_to_embed = [
            entry for entry in valid_entries if existing_fingerprints.get(entry[0]) != entry[-1]
        ]
        unchanged = len(valid_entries) - len(entries_to_embed)

        docs: list[dict[str, Any]] = []
        if entries_to_embed:
            texts = [entry[4] for entry in entries_to_embed]
            vectors = await self._embedder.embed_documents(texts)
            for (doc_id, version, scope_id, owner_id, content, mem_type, updated_at, fingerprint), vec in zip(
                entries_to_embed, vectors
            ):
                if not vec:
                    continue
                docs.append(
                    {
                        "id": doc_id,
                        "scope_id": scope_id,
                        "user_id": owner_id,
                        "content": content,
                        "embedding": list(vec),
                        "metadata": {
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

    async def upsert_distilled_memories(
        self,
        *,
        user_id: str,
        items: list[dict[str, Any]],
    ) -> int:
        """Index newly consolidated cross-source personal memories into pgvector."""
        if not self._vector_store or not self._embedder or not items:
            return 0
        await self._ensure_semantic_collection()
        scope_id = self.personal_scope(user_id)
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_items: list[tuple[str, str, str, str]] = []
        for item in items:
            content = str(item.get("content") or "").strip()
            if len(content) < 8:
                continue
            digest = hashlib.sha1(f"{user_id}:{content.lower()}".encode("utf-8")).hexdigest()[:16]
            doc_id = f"distilled:{user_id[:8]}:{digest}"
            mem_type = str(item.get("memory_type") or "semantic")
            source_kind = str(item.get("source_kind") or "cross_source")
            clean_items.append((doc_id, content, mem_type, source_kind))
        if not clean_items:
            return 0
        vectors = await self._embedder.embed_documents([c[1] for c in clean_items])
        docs = [
            {
                "id": doc_id,
                "scope_id": scope_id,
                "user_id": user_id,
                "content": content,
                "embedding": list(vec),
                "metadata": {
                    "memory_type": mem_type,
                    "source_kind": source_kind,
                    "updated_at": now_iso,
                    "source": "cross_source_consolidation",
                },
            }
            for (doc_id, content, mem_type, source_kind), vec in zip(clean_items, vectors)
            if vec
        ]
        if docs:
            await self._vector_store.add_docs(self._SEMANTIC_COLLECTION, docs)
        return len(docs)

    async def close(self) -> None:
        if self._pg_engine is not None:
            await self._pg_engine.dispose()
            self._pg_engine = None

    async def _ensure_scope(self, scope_id: str) -> None:
        if not self._ltm or scope_id in self._configured_scopes:
            return
        client_cfg, req_cfg = build_model_configs(self._settings, temperature=0.2, max_tokens=1024)
        embed_pair = build_embedding(self._settings)
        await self._ltm.set_scope_config(
            scope_id=scope_id,
            memory_scope_config=MemoryScopeConfig(
                model_cfg=req_cfg,
                model_client_cfg=client_cfg,
                embedding_cfg=embed_pair[0] if embed_pair else None,
            ),
        )
        self._configured_scopes.add(scope_id)

    async def ingest_personal_turn(
        self,
        *,
        user_id: str,
        session_id: str,
        text: str,
    ) -> dict[str, Any]:
        """Extract & persist personal memory via openJiuwen LongTermMemory (only when user opted in)."""
        if not self.ltm_ready or not self._ltm or not self._settings.embedding_configured:
            return {"ingested": False, "reason": "ltm_or_embedding_unconfigured"}
        scope_id = self.personal_scope(user_id)
        await self._ensure_scope(scope_id)
        agent_mem_cfg = AgentMemoryConfig(
            enable_long_term_mem=True,
            enable_user_profile=True,
            enable_semantic_memory=True,
            enable_episodic_memory=True,
            enable_summary_memory=False,
        )
        result = await self._ltm.add_messages(
            [UserMessage(content=text)],
            agent_config=agent_mem_cfg,
            user_id=user_id,
            scope_id=scope_id,
            session_id=session_id,
            gen_mem=True,
        )
        return {"ingested": True, "scope_id": scope_id, "result": str(result)}

    async def recall_for_chat(
        self,
        *,
        query: str,
        user_id: str,
        relationship_id: str | None = None,
        confirmed_memories: list[dict[str, Any]],
        top_k: int = 6,
    ) -> list[RecalledMemory]:
        """Query-aware dual-domain recall combining Supabase authorized ledger + openJiuwen LTM.

        When `relationship_id` is None (pure personal solo assistant), strictly restricts recall
        to the user's personal scope (`personal:{user_id}`) and never reads any shared/space memory.
        """
        recalled: list[RecalledMemory] = []

        # 1) Score & filter Supabase-authorized memories (guarantees user consent/revocation compliance)
        for idx, row in enumerate(confirmed_memories):
            content = str(row.get("content") or row.get("answer") or "").strip()
            if not content:
                continue
            kind = str(row.get("kind") or row.get("memory_type") or row.get("source") or "inferred")
            field_name = str(row.get("field") or "")
            is_shared = "shared" in kind or field_name == "shared"
            if relationship_id is None and is_shared:
                continue
            # Explicit user onboarding preferences always remain available to LLM prompt
            # with high baseline relevance, tagged distinctly as personal_preference.
            is_pref = (
                kind in ("preference", "profile", "user_preference")
                or field_name in ("care", "conflict", "tone", "avoid", "focus")
                or "question_key" in row
            )
            lex = lexical_overlap_score(query, content)
            decay = recency_decay(row.get("updated_at") or row.get("created_at"))
            score = (0.75 + 0.25 * lex) if is_pref else (0.15 + 0.65 * lex) * decay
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
                )
            )

        # A vector can rank only the current authorized text for its ledger ID.
        authorized_ledger_text: dict[str, str] = {
            str(row.get("id") or "").strip(): str(row.get("content") or row.get("answer") or "").strip()
            for row in confirmed_memories
            if str(row.get("id") or "").strip()
        }
        authorized_texts: set[str] = {
            str(row.get("content") or row.get("answer") or "").strip().lower()
            for row in confirmed_memories
            if str(row.get("content") or row.get("answer") or "").strip()
        }

        # 2) Query pgvector / in-memory semantic vector collection (strict scope_id isolation).
        # Skip embedding API calls for tiny phatic greetings (< 4 non-whitespace chars) or when
        # the user has zero authorized memories in the live ledger.
        meaningful_query = "".join(query.split())
        if (
            len(meaningful_query) >= 4
            and authorized_texts
            and self._vector_store
            and self._embedder
            and self._settings.embedding_configured
        ):
            vec_scopes: list[tuple[str, str]] = [(self.personal_scope(user_id), "personal_ltm")]
            if relationship_id:
                vec_scopes.append((self.shared_scope(relationship_id), "shared_ltm"))
            try:
                qvec = await self._embedder.embed_query(query)
            except Exception as exc:
                logger.warning("Query embedding skipped: %s", exc)
                qvec = None
            if qvec:
                for scope_id, domain in vec_scopes:
                    try:
                        hits = await self._vector_store.search(
                            collection_name=self._SEMANTIC_COLLECTION,
                            query_vector=list(qvec),
                            vector_field="embedding",
                            top_k=top_k,
                            filters={"scope_id": scope_id},
                        )
                        for hit in hits or []:
                            fields = getattr(hit, "fields", None) or {}
                            doc_id = str(fields.get("id") or "").strip()
                            content = str(fields.get("content") or fields.get("text") or "").strip()
                            if not content:
                                continue
                            if doc_id.startswith("ledger:"):
                                if authorized_ledger_text.get(doc_id.removeprefix("ledger:")) != content:
                                    continue
                            elif content.lower() not in authorized_texts:
                                continue
                            sim = float(getattr(hit, "score", 0.0))
                            if sim < 0.48:
                                continue
                            decay = recency_decay(fields.get("updated_at"))
                            recalled.append(
                                RecalledMemory(
                                    mem_id=doc_id,
                                    domain=domain,
                                    content=content,
                                    score=sim * decay,
                                    memory_type=str(fields.get("memory_type") or "semantic"),
                                    source=f"{self._vector_backend}_semantic",
                                )
                            )
                    except Exception as exc:
                        logger.warning("Semantic vector search skipped for scope=%s: %s", scope_id, exc)

        # 3) Query openJiuwen LongTermMemory semantic vector store (also gated by authorized ledger)
        if (
            len(meaningful_query) >= 4
            and authorized_texts
            and self.ltm_ready
            and self._ltm
            and self._settings.embedding_configured
        ):
            scopes: list[tuple[str, str]] = [(self.personal_scope(user_id), "personal_ltm")]
            if relationship_id:
                scopes.append((self.shared_scope(relationship_id), "shared_ltm"))
            for scope_id, domain in scopes:
                try:
                    await self._ensure_scope(scope_id)
                    hits = await self._ltm.search_user_mem(
                        query=query,
                        num=top_k,
                        user_id=user_id,
                        scope_id=scope_id,
                        threshold=0.50,
                    )
                    for hit in hits or []:
                        mem_info = getattr(hit, "mem_info", None)
                        content = getattr(mem_info, "content", "") if mem_info else ""
                        if not content or content.strip().lower() not in authorized_texts:
                            continue
                        recalled.append(
                            RecalledMemory(
                                mem_id=str(getattr(mem_info, "mem_id", "")),
                                domain=domain,
                                content=content,
                                score=float(getattr(hit, "score", 0.5)),
                                memory_type=str(getattr(mem_info, "type", "semantic")),
                                source=f"openjiuwen_{self._vector_backend}",
                            )
                        )
                except Exception as exc:
                    logger.warning("openJiuwen LTM search skipped for scope=%s: %s", scope_id, exc)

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
            key=lambda m: m.score,
            reverse=True,
        )
        return prefs + others[:top_k]

    async def check_semantic_conflicts(
        self,
        new_memories: dict[str, str],
        existing_memories: dict[str, str],
    ) -> list[dict[str, Any]]:
        """Run openJiuwen `MemUpdateChecker` to detect semantic REDUNDANT / CONFLICTING updates."""
        if not self._settings.llm_configured or not new_memories or not existing_memories:
            return []
        llm = build_llm(self._settings, temperature=0.1, max_tokens=1024)
        actions = await self._checker.check(
            new_memories=new_memories,
            old_memories=existing_memories,
            base_chat_model=llm,
            retries=2,
        )
        return [
            {
                "action": getattr(a, "action", str(a)),
                "memory_id": getattr(a, "id", None),
                "content": getattr(a, "memory", None) or getattr(a, "content", None),
            }
            for a in (actions or [])
        ]
