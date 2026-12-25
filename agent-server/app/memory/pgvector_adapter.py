"""BaseVectorStore adapters bridging openJiuwen LongTermMemory to PostgreSQL pgvector (and in-memory fallback).

Why this adapter exists:
`openjiuwen.core.memory.LongTermMemory.register_store(vector_store=...)` requires a subclass of
`openjiuwen.core.foundation.store.base_vector_store.BaseVectorStore`, whereas `openjiuwen`'s built-in
`PGVectorStore` inherits from `retrieval.vector_store.base.VectorStore`. This adapter bridges that
gap directly against `private.openjiuwen_memory_vectors` (Supabase PostgreSQL + pgvector HNSW),
and provides an in-memory hybrid cosine + token-overlap fallback when `DATABASE_URL` is absent.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from typing import Any, Dict, List, Optional, Union

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openjiuwen.core.common.exception.codes import StatusCode
from openjiuwen.core.common.exception.errors import build_error
from openjiuwen.core.foundation.store.base_vector_store import (
    BaseVectorStore,
    CollectionSchema,
    VectorSearchResult,
)
from openjiuwen.core.foundation.store.vector.utils import convert_cosine_distance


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


class InMemoryBaseVectorStore(BaseVectorStore):
    """Zero-dependency async BaseVectorStore for local tests & offline Docker fallback."""

    def __init__(self) -> None:
        self._schemas: dict[str, CollectionSchema] = {}
        self._metadata: dict[str, dict[str, Any]] = {}
        self._docs: dict[str, dict[str, dict[str, Any]]] = {}

    async def create_collection(
        self,
        collection_name: str,
        schema: Union[CollectionSchema, Dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        parsed = schema if isinstance(schema, CollectionSchema) else CollectionSchema.from_dict(schema)
        self._schemas[collection_name] = parsed
        self._docs.setdefault(collection_name, {})
        self._metadata.setdefault(collection_name, {})

    async def delete_collection(self, collection_name: str, **kwargs: Any) -> None:
        self._schemas.pop(collection_name, None)
        self._docs.pop(collection_name, None)
        self._metadata.pop(collection_name, None)

    async def collection_exists(self, collection_name: str, **kwargs: Any) -> bool:
        return collection_name in self._docs

    async def get_schema(self, collection_name: str, **kwargs: Any) -> CollectionSchema:
        if collection_name not in self._schemas:
            raise ValueError(f"Collection not found: {collection_name}")
        return self._schemas[collection_name]

    async def add_docs(
        self,
        collection_name: str,
        docs: List[Dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        bucket = self._docs.setdefault(collection_name, {})
        for raw in docs:
            doc = dict(raw)
            doc_id = str(doc.get("id") or uuid.uuid4())
            doc["id"] = doc_id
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
        vector_field: str,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> List[VectorSearchResult]:
        bucket = self._docs.get(collection_name, {})
        scored: list[VectorSearchResult] = []
        for doc in bucket.values():
            if not _matches_filters(doc, filters):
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
        bucket = self._docs.get(collection_name, {})
        for doc_id in ids:
            bucket.pop(str(doc_id), None)

    async def delete_docs_by_filters(
        self, collection_name: str, filters: Dict[str, Any], **kwargs: Any
    ) -> None:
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
        return None

    async def update_collection_metadata(
        self, collection_name: str, metadata: Dict[str, Any]
    ) -> None:
        self._metadata.setdefault(collection_name, {}).update(metadata)

    async def get_collection_metadata(self, collection_name: str) -> Dict[str, Any]:
        return dict(self._metadata.get(collection_name, {}))


class PGVectorBaseVectorStore(BaseVectorStore):
    """Supabase PostgreSQL + pgvector implementation of openJiuwen's BaseVectorStore."""

    def __init__(self, engine: AsyncEngine, *, agreement_projection: dict[str, Any] | None = None) -> None:
        self._engine = engine
        # During a rolling model change, a different worker may have registered
        # its own projection. Check tagged vectors against this reader as well.
        self._projection = json.dumps(agreement_projection) if agreement_projection else None

    @staticmethod
    def _vector_literal(vec: list[float]) -> str:
        return "[" + ",".join(f"{float(v):.8f}" for v in vec) + "]"

    async def create_collection(
        self,
        collection_name: str,
        schema: Union[CollectionSchema, Dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        schema_dict = schema.to_dict() if isinstance(schema, CollectionSchema) else dict(schema)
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
        async with self._engine.connect() as conn:
            row = await conn.execute(
                text("select 1 from private.openjiuwen_vector_collections where collection_name = :name"),
                {"name": collection_name},
            )
            return row.first() is not None

    async def get_schema(self, collection_name: str, **kwargs: Any) -> CollectionSchema:
        async with self._engine.connect() as conn:
            row = await conn.execute(
                text("select schema_json from private.openjiuwen_vector_collections where collection_name = :name"),
                {"name": collection_name},
            )
            rec = row.first()
            if rec is None:
                raise ValueError(f"Collection not found: {collection_name}")
            raw = rec[0] if isinstance(rec[0], dict) else json.loads(rec[0])
            return CollectionSchema.from_dict(raw)

    async def add_docs(
        self,
        collection_name: str,
        docs: List[Dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        if not docs:
            return
        rows = self._doc_rows(collection_name, docs)
        async with self._engine.begin() as conn:
            await conn.execute(self._upsert_docs, rows)

    def _doc_rows(self, collection_name: str, docs: List[Dict[str, Any]]) -> list[dict[str, Any]]:
        rows_payload: list[dict[str, Any]] = []
        for doc in docs:
            doc_id = str(doc.get("id") or uuid.uuid4())
            vec = _extract_vector(doc)
            if not vec:
                raise build_error(
                    StatusCode.STORE_VECTOR_DOC_INVALID,
                    error_msg=f"Document '{doc_id}' must contain a non-empty vector field",
                )
            content = str(doc.get("text") or doc.get("content") or "")
            meta = dict(doc.get("metadata") or {}) if isinstance(doc.get("metadata"), dict) else {}
            for k, v in doc.items():
                if k not in ("id", "embedding", "vector", "vec", "text", "content", "metadata"):
                    meta[k] = v
            scope_id = str(doc.get("scope_id") or meta.get("scope_id") or "")
            user_id = str(doc.get("user_id") or meta.get("user_id") or "")
            rows_payload.append(
                {
                    "col": collection_name,
                    "doc_id": doc_id,
                    "scope_id": scope_id,
                    "user_id": user_id,
                    "content": content,
                    "vec": self._vector_literal(vec),
                    "meta": json.dumps(meta, ensure_ascii=False, default=str),
                }
            )
        return rows_payload

    _upsert_docs = text(
        """
            insert into private.openjiuwen_memory_vectors
              (collection_name, doc_id, scope_id, user_id, content, embedding, metadata, updated_at)
            values
              (:col, :doc_id, :scope_id, :user_id, :content, cast(:vec as extensions.vector), cast(:meta as jsonb), now())
            on conflict (collection_name, doc_id) do update set
              scope_id = excluded.scope_id,
              user_id = excluded.user_id,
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
            rows = await conn.execute(text("""
                select v.doc_id, v.content,
                       v.embedding <=> cast(:qvec as extensions.vector) as distance
                from jsonb_to_recordset(cast(:ids as jsonb))
                    as a(doc_id text, scope_id text, version bigint)
                join private.openjiuwen_memory_vectors v
                  on v.collection_name = :col and v.doc_id = a.doc_id
                 and v.scope_id = a.scope_id
                where (a.version is null or v.metadata->>'ledger_version' is null
                   or v.metadata->>'ledger_version' = a.version::text)
                  and (v.metadata->'agreement_projection' is null
                    or v.metadata->'agreement_projection' = cast(:projection as jsonb))
            """), {"ids": json.dumps(candidates), "col": collection, "qvec": self._vector_literal(qvec),
                   "projection": self._projection})
            # The SDK's search score maps orthogonal vectors to 0.5. Ledger
            # thresholds are defined in cosine units, where orthogonal means 0.
            return [(doc_id, content, max(-1.0, min(1.0, 1.0 - distance)))
                    for doc_id, content, distance in rows if distance is not None and math.isfinite(distance)]

    async def rank_scope_hints(
        self, collection: str, qvec: list[float] | None, scope_ids: list[str],
        exclude: list[str], min_similarity: float, keyword: str = "",
        *, aliases: tuple[str, ...] = (), limit_per_scope: int = 12,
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

        params = {"col": collection, "scopes": scope_ids, "exclude": exclude, "projection": self._projection}
        keyword = keyword.strip()
        primary = "strpos(lower(v.content), lower(:keyword)) > 0"
        alternatives = []
        if 2 <= len(keyword) <= 128 and 1 <= len(aliases) <= 4:
            for i, alias in enumerate(aliases):
                if 2 <= len(alias.strip()) <= 32:
                    params[f"alias{i}"] = alias.strip()
                    alternatives.append(f"strpos(lower(v.content), lower(:alias{i})) > 0")
        literal = "false"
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
            # Order by an expression, not a bare distance operator: the global
            # HNSW index could discard an entire scope before its filter runs.
            metric = "(v.embedding <=> cast(:qvec as extensions.vector)) + 0.0"
            match = ""
            order = "distance"
            has_literal = "h.literal > 0" if alternatives else "h.literal"
            threshold = f"where {has_literal} or (h.distance between 0 and 2 and 1.0 - h.distance >= :minimum)"
            if 2 <= len(keyword) <= 128:
                # Enabling vectors must not remove literal matches from older
                # pages. Keep one scoped scan and the existing per-scope cap.
                params["keyword"] = keyword
                literal = primary
                order = "literal desc, distance"
                if alternatives:
                    # Prefer primary literals within the same 12-slot budget.
                    literal = f"case when {primary} then 2 when {' or '.join(alternatives)} then 1 else 0 end"

        # Each indexable scope gets its own bounded sort. Hash only the winners.
        # Never include an unversioned legacy vector in the discovery path.
        query = text(f"""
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
                     {match}
                   order by {order}, v.doc_id
                   limit {safe_limit}
              ) h
              {threshold}
             order by h.{order}, h.doc_id
        """)
        async with self._engine.connect() as conn:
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
                await conn.execute(self._upsert_docs, safe_rows)
        return len(safe_rows), pruned, len(docs) - len(safe_rows)

    async def search(
        self,
        collection_name: str,
        query_vector: List[float],
        vector_field: str,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> List[VectorSearchResult]:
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

        sql = f"""
            select
              doc_id,
              scope_id,
              user_id,
              content,
              metadata,
              (embedding <=> cast(:qvec as extensions.vector)) as raw_distance
            from private.openjiuwen_memory_vectors
            where {' and '.join(where_clauses)}
            order by embedding <=> cast(:qvec as extensions.vector) asc
            limit :top_k
        """
        async with self._engine.connect() as conn:
            rows = (await conn.execute(text(sql), params)).fetchall()

        results: list[VectorSearchResult] = []
        for doc_id, scope_id, user_id, content, meta, raw_dist in rows:
            meta_dict = meta if isinstance(meta, dict) else (json.loads(meta) if meta else {})
            norm_score = (
                max(0.0, min(1.0, convert_cosine_distance(float(raw_dist))))
                if raw_dist is not None
                else 0.0
            )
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
        raise build_error(
            StatusCode.STORE_VECTOR_SCHEMA_INVALID,
            error_msg=(
                f"PGVectorBaseVectorStore.update_schema does not support live migrations "
                f"for collection={collection_name!r} ({len(operations)} pending operation(s))"
            ),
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
