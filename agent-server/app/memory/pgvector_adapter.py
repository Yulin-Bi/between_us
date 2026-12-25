"""Native async PostgreSQL pgvector (and in-memory fallback) storage adapters for 知间.

Aligned with openJiuwen/agent-memory @ 69f6442 (including PR #742):
- jiuwen_memory/storage/vector_impl/pgvector_vector.py (extension_schema, explicit OPERATOR,
  HNSW/IVFFlat iterative_scan & ef_search/probes tuning, jsonb_path_ops filter pushdown)
- jiuwen_memory/storage/_pg.py (compile_pg_filter, version tuple parsing, identifier quoting)

Architecture & privacy invariants for 知间:
- Completely decoupled from legacy `openjiuwen.core.foundation.store.base_vector_store.BaseVectorStore`.
- Strictly native `async` on 知间's shared SQLAlchemy `AsyncEngine` (NEVER spawns a sync
  `_LoopRunner` thread or a duplicate `asyncpg.Pool`).
- `reconcile_ledger_docs` acquires `public.verify_confirmed_memory_versions` advisory shared
  lock and performs pruning + upserts inside the SAME PostgreSQL transaction.
- `rank_scope_hints` returns opaque hints only; text is never trusted until re-verified by
  PostgreSQL RLS + `extend_chat_recall`.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.memory.filter_expr import (
    FilterExpr,
    SYSTEM_IMPORTANCE_CATEGORY_FIELD,
    SYSTEM_LIFECYCLE_FIELD,
    SYSTEM_T_EVENT_FIELD,
    SYSTEM_T_INVALID_FIELD,
    SYSTEM_TIER_FIELD,
    T_EVENT_UNKNOWN,
    T_INVALID_OPEN,
    compile_pg_filter,
    datetime_to_epoch_ms,
    evaluate_filter_expr,
)
from app.memory.importance import derive_importance_category, derive_memory_tier

_VALID_INDEX_TYPES = frozenset({"hnsw", "ivfflat", "none"})
_SCHEMA_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_VERSION_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)")


@dataclass(slots=True)
class VectorSearchResult:
    """Lightweight vector search hit detached from legacy openJiuwen store models."""

    score: float
    fields: dict[str, Any]


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def parse_pgvector_version(raw: str | None) -> tuple[int, ...] | None:
    if not isinstance(raw, str):
        return None
    match = _VERSION_RE.match(raw)
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _convert_cosine_distance(distance: float) -> float:
    """Normalize pgvector cosine distance [0, 2] to [0, 1] (orthogonal distance 1.0 -> 0.5)."""
    return max(0.0, min(1.0, 1.0 - float(distance) / 2.0))


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _extract_vector(doc: dict[str, Any]) -> list[float]:
    for key in ("embedding", "vector", "vec"):
        val = doc.get(key)
        if isinstance(val, list) and val:
            return [float(x) for x in val]
    return []


def _extract_unit_id(doc_id: str, doc: dict[str, Any], meta: dict[str, Any]) -> str | None:
    for candidate in (doc.get("unit_id"), meta.get("unit_id")):
        if isinstance(candidate, str) and _UUID_RE.fullmatch(candidate.strip()):
            return candidate.strip().lower()
    if doc_id.startswith("ledger:"):
        tail = doc_id[7:].strip()
        if _UUID_RE.fullmatch(tail):
            return tail.lower()
    return None


def _extract_scope_dims(
    scope_id: str, user_id: str, doc: dict[str, Any], meta: dict[str, Any]
) -> tuple[str, str, str]:
    scope_space = str(doc.get("scope_space") or meta.get("scope_space") or "").strip()
    scope_user = str(doc.get("scope_user") or meta.get("scope_user") or "").strip()
    scope_channel = str(doc.get("scope_channel") or meta.get("scope_channel") or "ledger").strip() or "ledger"
    if not scope_space and scope_id.startswith("shared:"):
        scope_space = scope_id[7:].strip()
    if not scope_user:
        if scope_id.startswith("personal:"):
            scope_user = scope_id[9:].strip()
        elif user_id:
            scope_user = user_id.strip()
    return scope_space, scope_user, scope_channel


def _normalize_system_metadata(
    doc: dict[str, Any],
    meta: dict[str, Any],
    *,
    scope_id: str,
) -> dict[str, Any]:
    """Project bitemporal sentinels & tier/importance/lifecycle without clobbering existing keys."""
    out = dict(meta)
    mem_type = str(out.get("memory_type") or doc.get("memory_type") or "semantic")
    domain = "shared_fact" if scope_id.startswith("shared:") else "personal_inferred"
    context_tag = out.get("context_tag") or doc.get("context_tag")

    if SYSTEM_T_EVENT_FIELD not in out or isinstance(out[SYSTEM_T_EVENT_FIELD], bool) or not isinstance(out[SYSTEM_T_EVENT_FIELD], int):
        ev_ms = datetime_to_epoch_ms(doc.get("event_at") if "event_at" in doc else out.get("event_at"))
        out[SYSTEM_T_EVENT_FIELD] = ev_ms if ev_ms is not None else T_EVENT_UNKNOWN

    if SYSTEM_T_INVALID_FIELD not in out or isinstance(out[SYSTEM_T_INVALID_FIELD], bool) or not isinstance(out[SYSTEM_T_INVALID_FIELD], int):
        inv_ms = datetime_to_epoch_ms(doc.get("valid_until") if "valid_until" in doc else out.get("valid_until"))
        out[SYSTEM_T_INVALID_FIELD] = inv_ms if inv_ms is not None else T_INVALID_OPEN

    if not out.get(SYSTEM_TIER_FIELD):
        out[SYSTEM_TIER_FIELD] = derive_memory_tier(
            memory_type=mem_type,
            domain=domain,
            explicit=doc.get("memory_tier") or out.get("memory_tier"),
            context_tag=str(context_tag) if context_tag else None,
        )

    if not out.get(SYSTEM_IMPORTANCE_CATEGORY_FIELD):
        out[SYSTEM_IMPORTANCE_CATEGORY_FIELD] = derive_importance_category(
            memory_type=mem_type,
            domain=domain,
            explicit=doc.get("importance_category") or out.get("importance_category"),
            context_tag=str(context_tag) if context_tag else None,
        )

    if not out.get(SYSTEM_LIFECYCLE_FIELD):
        out[SYSTEM_LIFECYCLE_FIELD] = str(doc.get("lifecycle_state") or out.get("lifecycle_state") or "active")

    return out


def compute_vector_doc_fingerprint(scope_id: str, user_id: str, content: str) -> str:
    """Canonical SHA-256 fingerprint used to skip re-embedding unchanged memories."""
    canonical = f"{scope_id}\x1f{user_id}\x1f{content.strip()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _matches_filters(doc: dict[str, Any], filters: Optional[Dict[str, Any]]) -> bool:
    if not filters:
        return True
    meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    for k, expected in filters.items():
        actual = doc.get(k) if k in doc else meta.get(k)
        if actual != expected:
            return False
    return True


class InMemoryBaseVectorStore:
    """Zero-dependency native async vector store for local tests & offline fallback."""

    def __init__(self) -> None:
        self._schemas: dict[str, dict[str, Any]] = {}
        self._metadata: dict[str, dict[str, Any]] = {}
        self._docs: dict[str, dict[str, dict[str, Any]]] = {}

    async def create_collection(
        self,
        collection_name: str,
        schema: Dict[str, Any],
        **kwargs: Any,
    ) -> None:
        del kwargs
        schema_dict = schema.to_dict() if hasattr(schema, "to_dict") else dict(schema)
        self._schemas[collection_name] = schema_dict
        self._docs.setdefault(collection_name, {})
        self._metadata.setdefault(collection_name, {})

    async def delete_collection(self, collection_name: str, **kwargs: Any) -> None:
        del kwargs
        self._schemas.pop(collection_name, None)
        self._docs.pop(collection_name, None)
        self._metadata.pop(collection_name, None)

    async def collection_exists(self, collection_name: str, **kwargs: Any) -> bool:
        del kwargs
        return collection_name in self._docs

    async def get_schema(self, collection_name: str, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        if collection_name not in self._schemas:
            raise ValueError(f"Collection not found: {collection_name}")
        return dict(self._schemas[collection_name])

    async def add_docs(
        self,
        collection_name: str,
        docs: List[Dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        del kwargs
        bucket = self._docs.setdefault(collection_name, {})
        for raw in docs:
            doc = dict(raw)
            doc_id = str(doc.get("id") or uuid.uuid4())
            doc["id"] = doc_id
            meta = dict(doc.get("metadata") or {}) if isinstance(doc.get("metadata"), dict) else {}
            scope_id = str(doc.get("scope_id") or meta.get("scope_id") or "")
            user_id = str(doc.get("user_id") or meta.get("user_id") or "")
            unit_id = _extract_unit_id(doc_id, doc, meta)
            scope_space, scope_user, scope_channel = _extract_scope_dims(scope_id, user_id, doc, meta)
            doc["unit_id"] = unit_id
            doc["scope_space"] = scope_space
            doc["scope_user"] = scope_user
            doc["scope_channel"] = scope_channel
            doc["metadata"] = _normalize_system_metadata(doc, meta, scope_id=scope_id)
            bucket[doc_id] = doc

    async def rank_ledger(
        self, collection: str, qvec: list[float], candidates: list[dict[str, Any]]
    ) -> list[tuple[str, str, float]]:
        rows = []
        bucket = self._docs.get(collection, {})
        for item in candidates:
            doc = bucket.get(item["doc_id"])
            if not doc or doc.get("scope_id") != item["scope_id"]:
                continue
            version = (doc.get("metadata") or {}).get("ledger_version")
            if version is not None and item["version"] not in (None, version):
                continue
            cosine = _cosine_similarity(qvec, _extract_vector(doc))
            if math.isfinite(cosine):
                rows.append((item["doc_id"], doc.get("content", ""), max(-1.0, min(1.0, cosine))))
        return rows

    async def search(
        self,
        collection_name: str,
        query_vector: List[float],
        vector_field: str = "embedding",
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
        *,
        filter_expr: FilterExpr | None = None,
        **kwargs: Any,
    ) -> List[VectorSearchResult]:
        del kwargs
        bucket = self._docs.get(collection_name, {})
        scored: list[VectorSearchResult] = []
        for doc in bucket.values():
            if not _matches_filters(doc, filters):
                continue
            if filter_expr is not None:
                meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
                if not evaluate_filter_expr(meta, filter_expr):
                    continue
            vec = doc.get(vector_field) if isinstance(doc.get(vector_field), list) else _extract_vector(doc)
            score = _cosine_similarity(query_vector, vec)
            fields = {k: v for k, v in doc.items() if k != vector_field}
            scored.append(VectorSearchResult(score=score, fields=fields))
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:top_k]

    async def delete_docs_by_ids(
        self, collection_name: str, ids: List[str], **kwargs: Any
    ) -> None:
        del kwargs
        bucket = self._docs.get(collection_name, {})
        for doc_id in ids:
            bucket.pop(str(doc_id), None)

    async def delete_docs_by_filters(
        self, collection_name: str, filters: Dict[str, Any], **kwargs: Any
    ) -> None:
        del kwargs
        bucket = self._docs.get(collection_name, {})
        to_remove = [doc_id for doc_id, doc in bucket.items() if _matches_filters(doc, filters)]
        for doc_id in to_remove:
            bucket.pop(doc_id, None)

    async def list_collection_names(self) -> List[str]:
        return list(self._docs.keys())

    async def list_doc_ids(self, collection_name: str, *, prefix: str = "") -> List[str]:
        bucket = self._docs.get(collection_name, {})
        if not prefix:
            return list(bucket.keys())
        return [doc_id for doc_id in bucket.keys() if doc_id.startswith(prefix)]

    async def list_doc_fingerprints(
        self,
        collection_name: str,
        *,
        prefix: str = "",
        doc_ids: Optional[List[str]] = None,
        versions: dict[str, int | None] | None = None,
    ) -> Dict[str, str]:
        bucket = self._docs.get(collection_name, {})
        allowed_ids = set(doc_ids) if doc_ids is not None else None
        result: dict[str, str] = {}
        for doc_id, doc in bucket.items():
            if allowed_ids is not None and doc_id not in allowed_ids:
                continue
            if prefix and not doc_id.startswith(prefix):
                continue
            meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
            if versions and versions.get(doc_id) not in (None, meta.get("ledger_version")):
                result[doc_id] = ""
                continue
            fp = meta.get("content_hash")
            if isinstance(fp, str) and fp:
                result[doc_id] = fp
            else:
                scope_id = str(doc.get("scope_id") or meta.get("scope_id") or "")
                user_id = str(doc.get("user_id") or meta.get("user_id") or "")
                content = str(doc.get("content") or doc.get("text") or "")
                result[doc_id] = compute_vector_doc_fingerprint(scope_id, user_id, content)
        return result

    async def update_schema(self, collection_name: str, operations: List[Any]) -> None:
        del collection_name, operations
        return None

    async def update_collection_metadata(
        self, collection_name: str, metadata: Dict[str, Any]
    ) -> None:
        self._metadata.setdefault(collection_name, {}).update(metadata)

    async def get_collection_metadata(self, collection_name: str) -> Dict[str, Any]:
        return dict(self._metadata.get(collection_name, {}))


class PGVectorBaseVectorStore:
    """Native async Supabase PostgreSQL + pgvector store on 知间's shared SQLAlchemy AsyncEngine."""

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        agreement_projection: dict[str, Any] | None = None,
        extension_schema: str = "extensions",
        index_type: str = "hnsw",
        hnsw_ef_search: int = 40,
        hnsw_max_scan_tuples: int = 20000,
        ivfflat_probes: int = 10,
        ivfflat_max_probes: int | None = None,
        pgvector_version: tuple[int, ...] | None = None,
    ) -> None:
        cleaned_schema = (extension_schema or "").strip()
        if not cleaned_schema or not _SCHEMA_IDENT_RE.fullmatch(cleaned_schema):
            raise ValueError(f"Invalid pgvector extension_schema: {extension_schema!r}")
        cleaned_index = (index_type or "hnsw").strip().lower()
        if cleaned_index not in _VALID_INDEX_TYPES:
            raise ValueError(
                f"Unsupported pgvector index_type {index_type!r}; expected one of {sorted(_VALID_INDEX_TYPES)}"
            )
        if ivfflat_max_probes is not None and (
            isinstance(ivfflat_max_probes, bool) or not isinstance(ivfflat_max_probes, int) or ivfflat_max_probes <= 0
        ):
            raise ValueError(f"Invalid pgvector ivfflat_max_probes: {ivfflat_max_probes!r}")
        self._engine = engine
        # During a rolling model change, a different worker may have registered
        # its own projection. Check tagged vectors against this reader as well.
        self._projection = json.dumps(agreement_projection) if agreement_projection else None
        self._extension_schema = cleaned_schema
        self._index_type = cleaned_index
        self._hnsw_ef_search = max(1, min(1000, int(hnsw_ef_search)))
        self._hnsw_max_scan_tuples = max(100, int(hnsw_max_scan_tuples))
        self._ivfflat_probes = max(1, min(1000, int(ivfflat_probes)))
        self._ivfflat_max_probes = int(ivfflat_max_probes) if ivfflat_max_probes is not None else None
        self._pgvector_version: tuple[int, ...] | None = pgvector_version

    @property
    def extension_schema(self) -> str:
        return self._extension_schema

    @property
    def index_type(self) -> str:
        return self._index_type

    @property
    def pgvector_version(self) -> tuple[int, ...] | None:
        return self._pgvector_version

    @property
    def _vector_type_ref(self) -> str:
        return f"{_quote_ident(self._extension_schema)}.vector"

    @property
    def _cosine_operator_ref(self) -> str:
        return f"OPERATOR({_quote_ident(self._extension_schema)}.<=>)"

    @property
    def supports_hnsw_iterative_scan(self) -> bool:
        return (
            self._index_type == "hnsw"
            and self._pgvector_version is not None
            and self._pgvector_version >= (0, 8, 0)
        )

    @property
    def supports_ivfflat_iterative_scan(self) -> bool:
        return (
            self._index_type == "ivfflat"
            and self._pgvector_version is not None
            and self._pgvector_version >= (0, 8, 0)
        )

    async def probe_pgvector_version(self) -> tuple[int, ...] | None:
        """Probe the installed pgvector extension version on the shared async engine."""
        if self._engine is None:
            return None
        try:
            async with self._engine.connect() as conn:
                raw = await conn.scalar(
                    text("select extversion from pg_catalog.pg_extension where extname = 'vector'")
                )
        except Exception:
            return self._pgvector_version
        parsed = parse_pgvector_version(str(raw) if raw is not None else None)
        if parsed is not None:
            self._pgvector_version = parsed
        return self._pgvector_version

    async def _apply_knn_settings(self, conn: Any, *, top_k: int) -> None:
        """Apply transaction-local pgvector scan parameters (auto-reset on transaction end)."""
        if self.supports_hnsw_iterative_scan:
            actual_ef = min(1000, max(self._hnsw_ef_search, int(top_k) * 4))
            await conn.execute(text(f"SET LOCAL hnsw.ef_search = {int(actual_ef)}"))
            await conn.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
            await conn.execute(
                text(f"SET LOCAL hnsw.max_scan_tuples = {int(self._hnsw_max_scan_tuples)}")
            )
            return
        if self._index_type == "ivfflat":
            await conn.execute(text(f"SET LOCAL ivfflat.probes = {int(self._ivfflat_probes)}"))
            if self.supports_ivfflat_iterative_scan:
                # pgvector 0.8+ ivfflat.iterative_scan only accepts `off` and `relaxed_order`
                # (unlike hnsw.iterative_scan, `strict_order` is rejected by PostgreSQL).
                await conn.execute(text("SET LOCAL ivfflat.iterative_scan = relaxed_order"))
                if self._ivfflat_max_probes is not None:
                    await conn.execute(
                        text(f"SET LOCAL ivfflat.max_probes = {int(self._ivfflat_max_probes)}")
                    )
            return
        if self._index_type == "none":
            await conn.execute(text("SET LOCAL enable_indexscan = off"))

    def _needs_knn_tx_settings(self) -> bool:
        return self.supports_hnsw_iterative_scan or self._index_type in ("ivfflat", "none")

    @staticmethod
    def _vector_literal(vec: list[float]) -> str:
        return "[" + ",".join(f"{float(v):.8f}" for v in vec) + "]"

    async def create_collection(
        self,
        collection_name: str,
        schema: Dict[str, Any],
        **kwargs: Any,
    ) -> None:
        del kwargs
        schema_dict = schema.to_dict() if hasattr(schema, "to_dict") else dict(schema)
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    insert into private.openjiuwen_vector_collections (collection_name, schema_json, updated_at)
                    values (:name, cast(:schema as jsonb), now())
                    on conflict (collection_name) do update
                      set schema_json = excluded.schema_json, updated_at = now()
                    """
                ),
                {"name": collection_name, "schema": json.dumps(schema_dict, ensure_ascii=False)},
            )

    async def delete_collection(self, collection_name: str, **kwargs: Any) -> None:
        del kwargs
        async with self._engine.begin() as conn:
            await conn.execute(
                text("delete from private.openjiuwen_memory_vectors where collection_name = :name"),
                {"name": collection_name},
            )
            await conn.execute(
                text("delete from private.openjiuwen_vector_collections where collection_name = :name"),
                {"name": collection_name},
            )

    async def collection_exists(self, collection_name: str, **kwargs: Any) -> bool:
        del kwargs
        async with self._engine.connect() as conn:
            row = await conn.execute(
                text("select 1 from private.openjiuwen_vector_collections where collection_name = :name"),
                {"name": collection_name},
            )
            return row.first() is not None

    async def get_schema(self, collection_name: str, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        async with self._engine.connect() as conn:
            row = await conn.execute(
                text("select schema_json from private.openjiuwen_vector_collections where collection_name = :name"),
                {"name": collection_name},
            )
            rec = row.first()
            if rec is None:
                raise ValueError(f"Collection not found: {collection_name}")
            return rec[0] if isinstance(rec[0], dict) else json.loads(rec[0])

    async def add_docs(
        self,
        collection_name: str,
        docs: List[Dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        del kwargs
        if not docs:
            return
        rows = self._doc_rows(collection_name, docs)
        async with self._engine.begin() as conn:
            await conn.execute(self._build_upsert_sql(), rows)

    def _doc_rows(self, collection_name: str, docs: List[Dict[str, Any]]) -> list[dict[str, Any]]:
        rows_payload: list[dict[str, Any]] = []
        for doc in docs:
            doc_id = str(doc.get("id") or uuid.uuid4())
            vec = _extract_vector(doc)
            if not vec:
                raise ValueError(f"Document '{doc_id}' must contain a non-empty vector field")
            content = str(doc.get("text") or doc.get("content") or "")
            meta = dict(doc.get("metadata") or {}) if isinstance(doc.get("metadata"), dict) else {}
            for k, v in doc.items():
                if k not in (
                    "id", "embedding", "vector", "vec", "text", "content", "metadata",
                    "unit_id", "scope_space", "scope_user", "scope_channel",
                ):
                    meta[k] = v
            scope_id = str(doc.get("scope_id") or meta.get("scope_id") or "")
            user_id = str(doc.get("user_id") or meta.get("user_id") or "")
            unit_id = _extract_unit_id(doc_id, doc, meta)
            scope_space, scope_user, scope_channel = _extract_scope_dims(scope_id, user_id, doc, meta)
            normalized_meta = _normalize_system_metadata(doc, meta, scope_id=scope_id)
            rows_payload.append(
                {
                    "col": collection_name,
                    "doc_id": doc_id,
                    "scope_id": scope_id,
                    "user_id": user_id,
                    "unit_id": unit_id,
                    "scope_space": scope_space,
                    "scope_user": scope_user,
                    "scope_channel": scope_channel,
                    "content": content,
                    "vec": self._vector_literal(vec),
                    "meta": json.dumps(normalized_meta, ensure_ascii=False, default=str),
                }
            )
        return rows_payload

    def _build_upsert_sql(self):
        return text(
            f"""
            insert into private.openjiuwen_memory_vectors
              (collection_name, doc_id, scope_id, user_id, unit_id, scope_space, scope_user, scope_channel, content, embedding, metadata, updated_at)
            values
              (:col, :doc_id, :scope_id, :user_id, cast(:unit_id as uuid), :scope_space, :scope_user, :scope_channel, :content, cast(:vec as {self._vector_type_ref}), cast(:meta as jsonb), now())
            on conflict (collection_name, doc_id) do update set
              scope_id = excluded.scope_id,
              user_id = excluded.user_id,
              unit_id = excluded.unit_id,
              scope_space = excluded.scope_space,
              scope_user = excluded.scope_user,
              scope_channel = excluded.scope_channel,
              content = excluded.content,
              embedding = excluded.embedding,
              metadata = excluded.metadata,
              updated_at = now()
            """
        )

    async def rank_ledger(
        self, collection: str, qvec: list[float], candidates: list[dict[str, Any]]
    ) -> list[tuple[str, str, float]]:
        """Return raw cosine for the authorized set, just like the in-memory ledger."""
        if not candidates:
            return []
        async with self._engine.connect() as conn:
            rows = await conn.execute(
                text(
                    f"""
                select v.doc_id, v.content,
                       (v.embedding {self._cosine_operator_ref} cast(:qvec as {self._vector_type_ref})) as distance
                from jsonb_to_recordset(cast(:ids as jsonb))
                    as a(doc_id text, scope_id text, version bigint)
                join private.openjiuwen_memory_vectors v
                  on v.collection_name = :col and v.doc_id = a.doc_id
                 and v.scope_id = a.scope_id
                where (a.version is null or v.metadata->>'ledger_version' is null
                   or v.metadata->>'ledger_version' = a.version::text)
                  and (v.metadata->'agreement_projection' is null
                    or v.metadata->'agreement_projection' = cast(:projection as jsonb))
            """
                ),
                {
                    "ids": json.dumps(candidates),
                    "col": collection,
                    "qvec": self._vector_literal(qvec),
                    "projection": self._projection,
                },
            )
            return [
                (doc_id, content, max(-1.0, min(1.0, 1.0 - distance)))
                for doc_id, content, distance in rows
                if distance is not None and math.isfinite(distance)
            ]

    async def rank_scope_hints(
        self,
        collection: str,
        qvec: list[float] | None,
        scope_ids: list[str],
        exclude: list[str],
        min_similarity: float,
        keyword: str = "",
        *,
        aliases: tuple[str, ...] = (),
        limit_per_scope: int = 12,
        filter_expr: FilterExpr | None = None,
    ) -> list[dict[str, Any]]:
        """Return opaque hints. Only a fresh authorization check can supply their text."""
        if not 1 <= len(scope_ids) <= 2:
            return []
        safe_limit = max(1, min(int(limit_per_scope), 20))
        kinds = set()
        for scope in scope_ids:
            kind, _, owner = scope.partition(":")
            if kind not in ("personal", "shared") or kind in kinds or not owner.strip():
                return []
            kinds.add(kind)

        params: dict[str, Any] = {
            "col": collection,
            "scopes": scope_ids,
            "exclude": exclude,
            "projection": self._projection,
        }
        filter_clause = ""
        if filter_expr is not None:
            compiled_sql, filter_params = compile_pg_filter(
                filter_expr, metadata_col="v.metadata", param_prefix="flt"
            )
            if compiled_sql:
                # Outer AND strictly isolates any OR branch inside filter_expr from scope predicates.
                filter_clause = f"and ({compiled_sql})"
                params.update(filter_params)

        keyword = keyword.strip()
        primary = "strpos(lower(v.content), lower(:keyword)) > 0"
        alternatives = []
        if 2 <= len(keyword) <= 128 and 1 <= len(aliases) <= 4:
            for i, alias in enumerate(aliases):
                if 2 <= len(alias.strip()) <= 32:
                    params[f"alias{i}"] = alias.strip()
                    alternatives.append(f"strpos(lower(v.content), lower(:alias{i})) > 0")
        literal = "false"
        use_knn_tx = False
        if qvec is None:
            if not 2 <= len(keyword) <= 128:
                return []
            params["keyword"] = keyword
            metric = "null::double precision"
            match = "and (" + " or ".join([primary, *alternatives]) + ")"
            literal = primary if alternatives else "false"
            order = "literal desc, updated_at desc" if alternatives else "updated_at desc"
            threshold = ""
        else:
            if not qvec or not math.isfinite(min_similarity) or not all(map(math.isfinite, qvec)):
                return []
            params.update(qvec=self._vector_literal(qvec), minimum=min_similarity)
            base_distance = f"(v.embedding {self._cosine_operator_ref} cast(:qvec as {self._vector_type_ref}))"
            if self.supports_hnsw_iterative_scan or self._index_type in ("ivfflat", "none"):
                # pgvector >= 0.8.0 HNSW iterative_scan (or configured ivfflat/none):
                # remove the legacy `+ 0.0` hack so filtered KNN can use the index safely.
                metric = base_distance
                use_knn_tx = True
            else:
                # Legacy pgvector (< 0.8.0) compatibility fallback:
                # order by expression so a non-iterative global HNSW scan cannot drop a scope.
                metric = f"{base_distance} + 0.0"
            match = ""
            order = "distance"
            has_literal = "h.literal > 0" if alternatives else "h.literal"
            threshold = f"where {has_literal} or (h.distance between 0 and 2 and 1.0 - h.distance >= :minimum)"
            if 2 <= len(keyword) <= 128:
                params["keyword"] = keyword
                literal = primary
                order = "literal desc, distance"
                if alternatives:
                    literal = f"case when {primary} then 2 when {' or '.join(alternatives)} then 1 else 0 end"

        outer_order = f"h.{order}"
        if qvec is not None and self.supports_ivfflat_iterative_scan:
            if order == "distance":
                outer_order = "h.distance + 0"
            elif order == "literal desc, distance":
                outer_order = "h.literal desc, h.distance + 0"

        query = text(
            f"""
            select substr(h.doc_id, 8), h.ver::bigint, s.scope_id, 1.0 - h.distance,
                   encode(sha256(convert_to(h.content, 'UTF8')), 'hex')
              from unnest(cast(:scopes as text[])) as s(scope_id)
              cross join lateral (
                  select v.doc_id, v.content, v.updated_at, v.metadata->>'ledger_version' as ver,
                         {metric} as distance, {literal} as literal
                    from private.openjiuwen_memory_vectors v
                   where v.collection_name = :col and v.scope_id = s.scope_id
                     and (v.metadata->'agreement_projection' is null
                       or v.metadata->'agreement_projection' = cast(:projection as jsonb))
                     and v.doc_id <> all(cast(:exclude as text[]))
                     and v.doc_id ~ '^ledger:[0-9a-f]{{8}}-([0-9a-f]{{4}}-){{3}}[0-9a-f]{{12}}$'
                     and case when v.metadata->>'ledger_version' ~ '^[1-9][0-9]{{0,18}}$'
                              then (v.metadata->>'ledger_version')::numeric <= 9223372036854775807
                              else false end
                     {filter_clause}
                     {match}
                   order by {order}, v.doc_id
                   limit {safe_limit}
              ) h
              {threshold}
             order by {outer_order}, h.doc_id
        """
        )
        async with self._engine.connect() as conn:
            if use_knn_tx:
                async with conn.begin():
                    await self._apply_knn_settings(conn, top_k=safe_limit)
                    rows = await conn.execute(query, params)
                    return [
                        dict(id=mid, version=version, scope_id=scope, score=score, content_sha256=digest)
                        for mid, version, scope, score, digest in rows
                    ]
            rows = await conn.execute(query, params)
            return [
                dict(id=mid, version=version, scope_id=scope, score=score, content_sha256=digest)
                for mid, version, scope, score, digest in rows
            ]

    async def reconcile_ledger_docs(
        self,
        collection_name: str,
        docs: list[dict[str, Any]],
        prune_ids: list[str],
    ) -> tuple[int, int, int]:
        """Apply ledger changes while holding the same transaction lock as memory edits."""
        pending = {doc["id"]: doc["metadata"]["ledger_version"] for doc in docs}
        rows = self._doc_rows(collection_name, [doc for doc in docs if pending[doc["id"]] is not None])
        checks = [
            {"id": doc_id.removeprefix("ledger:"), "version": version}
            for doc_id, version in pending.items() if version is not None
        ] + [
            {"id": doc_id.removeprefix("ledger:"), "version": None}
            for doc_id in prune_ids if doc_id.startswith("ledger:")
        ]
        async with self._engine.begin() as conn:
            # This RPC takes the AI state advisory lock for the current transaction.
            # Its results and every write below use this same connection and transaction.
            allowed = await conn.scalar(
                text("select public.verify_confirmed_memory_versions(cast(:items as jsonb))"),
                {"items": json.dumps(checks)},
            )
            if isinstance(allowed, str):
                allowed = json.loads(allowed)
            if not isinstance(allowed, list):
                raise ValueError("Invalid confirmed memory IDs returned by PostgreSQL")
            allowed_doc_ids = {f"ledger:{mid}" for mid in allowed}
            safe_rows = [row for row in rows if row["doc_id"] in allowed_doc_ids]
            stale = [doc_id for doc_id in prune_ids if doc_id not in allowed_doc_ids]
            if stale:
                result = await conn.execute(
                    text("delete from private.openjiuwen_memory_vectors where collection_name = :col and doc_id = any(:ids)"),
                    {"col": collection_name, "ids": stale},
                )
                pruned = result.rowcount
            else:
                pruned = 0
            if safe_rows:
                await conn.execute(self._build_upsert_sql(), safe_rows)
        return len(safe_rows), pruned, len(docs) - len(safe_rows)

    async def search(
        self,
        collection_name: str,
        query_vector: List[float],
        vector_field: str = "embedding",
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
        *,
        filter_expr: FilterExpr | None = None,
        **kwargs: Any,
    ) -> List[VectorSearchResult]:
        del vector_field, kwargs
        where_clauses = ["collection_name = :col"]
        params: dict[str, Any] = {
            "col": collection_name,
            "qvec": self._vector_literal(query_vector),
            "top_k": int(top_k),
        }
        if filters:
            extra_meta: dict[str, Any] = {}
            for k, v in filters.items():
                if k == "scope_id":
                    where_clauses.append("scope_id = :f_scope_id")
                    params["f_scope_id"] = str(v)
                elif k == "user_id":
                    where_clauses.append("user_id = :f_user_id")
                    params["f_user_id"] = str(v)
                else:
                    extra_meta[k] = v
            if extra_meta:
                where_clauses.append("metadata @> cast(:f_meta as jsonb)")
                params["f_meta"] = json.dumps(extra_meta, ensure_ascii=False, default=str)

        if filter_expr is not None:
            compiled_sql, filter_params = compile_pg_filter(
                filter_expr, metadata_col="metadata", param_prefix="flt"
            )
            if compiled_sql:
                where_clauses.append(f"({compiled_sql})")
                params.update(filter_params)

        op = self._cosine_operator_ref
        vec_type = self._vector_type_ref
        inner_sql = f"""
            select
              doc_id,
              scope_id,
              user_id,
              content,
              metadata,
              (embedding {op} cast(:qvec as {vec_type})) as raw_distance
            from private.openjiuwen_memory_vectors
            where {' and '.join(where_clauses)}
            order by embedding {op} cast(:qvec as {vec_type}) asc
            limit :top_k
        """
        if self.supports_ivfflat_iterative_scan:
            # Explicit re-ordering on materialized CTE per pgvector docs:
            # `+ 0` prevents PostgreSQL 17+ from eliding the final sort under `relaxed_order`.
            sql = f"""
            with relaxed_results as materialized (
                {inner_sql}
            )
            select doc_id, scope_id, user_id, content, metadata, raw_distance
            from relaxed_results
            order by raw_distance + 0 asc, doc_id asc
            """
        else:
            sql = inner_sql
        async with self._engine.connect() as conn:
            if self._needs_knn_tx_settings():
                async with conn.begin():
                    await self._apply_knn_settings(conn, top_k=int(top_k))
                    rows = (await conn.execute(text(sql), params)).fetchall()
            else:
                rows = (await conn.execute(text(sql), params)).fetchall()

        results: list[VectorSearchResult] = []
        for doc_id, scope_id, user_id, content, meta, raw_dist in rows:
            meta_dict = meta if isinstance(meta, dict) else (json.loads(meta) if meta else {})
            norm_score = _convert_cosine_distance(float(raw_dist)) if raw_dist is not None else 0.0
            fields: dict[str, Any] = {
                **meta_dict,
                "id": doc_id,
                "text": content,
                "content": content,
                "scope_id": scope_id,
                "user_id": user_id,
                "metadata": meta_dict,
            }
            results.append(VectorSearchResult(score=norm_score, fields=fields))
        return results

    async def delete_docs_by_ids(
        self, collection_name: str, ids: List[str], **kwargs: Any
    ) -> None:
        del kwargs
        if not ids:
            return
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "delete from private.openjiuwen_memory_vectors where collection_name = :col and doc_id = any(:ids)"
                ),
                {"col": collection_name, "ids": [str(x) for x in ids]},
            )

    async def delete_docs_by_filters(
        self, collection_name: str, filters: Dict[str, Any], **kwargs: Any
    ) -> None:
        del kwargs
        if not filters:
            return
        where_clauses = ["collection_name = :col"]
        params: dict[str, Any] = {"col": collection_name}
        extra_meta: dict[str, Any] = {}
        for k, v in filters.items():
            if k == "scope_id":
                where_clauses.append("scope_id = :f_scope_id")
                params["f_scope_id"] = str(v)
            elif k == "user_id":
                where_clauses.append("user_id = :f_user_id")
                params["f_user_id"] = str(v)
            else:
                extra_meta[k] = v
        if extra_meta:
            where_clauses.append("metadata @> cast(:f_meta as jsonb)")
            params["f_meta"] = json.dumps(extra_meta, ensure_ascii=False, default=str)
        async with self._engine.begin() as conn:
            await conn.execute(
                text(f"delete from private.openjiuwen_memory_vectors where {' and '.join(where_clauses)}"),
                params,
            )

    async def list_collection_names(self) -> List[str]:
        async with self._engine.connect() as conn:
            rows = (await conn.execute(text("select collection_name from private.openjiuwen_vector_collections"))).fetchall()
            return [r[0] for r in rows]

    async def list_doc_ids(self, collection_name: str, *, prefix: str = "") -> List[str]:
        async with self._engine.connect() as conn:
            if prefix:
                rows = (
                    await conn.execute(
                        text(
                            "select doc_id from private.openjiuwen_memory_vectors "
                            "where collection_name = :col and doc_id like :pfx"
                        ),
                        {"col": collection_name, "pfx": f"{prefix}%"},
                    )
                ).fetchall()
            else:
                rows = (
                    await conn.execute(
                        text(
                            "select doc_id from private.openjiuwen_memory_vectors "
                            "where collection_name = :col"
                        ),
                        {"col": collection_name},
                    )
                ).fetchall()
            return [str(r[0]) for r in rows]

    async def list_doc_fingerprints(
        self,
        collection_name: str,
        *,
        prefix: str = "",
        doc_ids: Optional[List[str]] = None,
        versions: dict[str, int | None] | None = None,
    ) -> Dict[str, str]:
        if doc_ids == []:
            return {}
        sql = (
            "select doc_id, metadata->>'ledger_version', "
            "case when metadata->'agreement_projection' is null "
            "or metadata->'agreement_projection' = cast(:projection as jsonb) "
            "then metadata->>'content_hash' end "
            "from private.openjiuwen_memory_vectors where collection_name = :col"
        )
        params: dict[str, Any] = {"col": collection_name, "projection": self._projection}
        if doc_ids is not None:
            sql += " and doc_id = any(:doc_ids)"
            params["doc_ids"] = doc_ids
        elif prefix:
            sql += " and doc_id like :pfx"
            params["pfx"] = f"{prefix}%"
        async with self._engine.connect() as conn:
            rows = await conn.execute(text(sql), params)
            result: dict[str, str] = {}
            for key, version, fingerprint in rows:
                # Keep stale keys for pruning. An unchanged text with a new
                # ledger version must also be refreshed to remain rankable.
                expected = versions.get(key) if versions else None
                matches = version is not None and (expected is None or str(expected) == version)
                result[key] = (fingerprint or "") if matches else ""
            return result

    async def update_schema(self, collection_name: str, operations: List[Any]) -> None:
        if not operations:
            return None
        raise ValueError(
            f"PGVectorBaseVectorStore.update_schema does not support live migrations "
            f"for collection={collection_name!r} ({len(operations)} pending operation(s))"
        )

    async def update_collection_metadata(
        self, collection_name: str, metadata: Dict[str, Any]
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    insert into private.openjiuwen_vector_collections (collection_name, metadata_json, updated_at)
                    values (:name, cast(:meta as jsonb), now())
                    on conflict (collection_name) do update
                      set metadata_json = coalesce(private.openjiuwen_vector_collections.metadata_json, '{}'::jsonb)
                                          || excluded.metadata_json,
                          updated_at = now()
                      where private.openjiuwen_vector_collections.metadata_json is distinct from
                            coalesce(private.openjiuwen_vector_collections.metadata_json, '{}'::jsonb) || excluded.metadata_json
                    """
                ),
                {"name": collection_name, "meta": json.dumps(metadata, ensure_ascii=False)},
            )

    async def get_collection_metadata(self, collection_name: str) -> Dict[str, Any]:
        async with self._engine.connect() as conn:
            row = await conn.execute(
                text("select metadata_json from private.openjiuwen_vector_collections where collection_name = :name"),
                {"name": collection_name},
            )
            rec = row.first()
            if rec is None or rec[0] is None:
                return {}
            return rec[0] if isinstance(rec[0], dict) else json.loads(rec[0])
