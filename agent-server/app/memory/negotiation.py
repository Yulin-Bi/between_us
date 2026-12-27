"""Supplement a claimed proposal with older facts from its own shared ledger."""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from app.auth import SupabaseBridge
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import PGVectorBaseVectorStore
from app.memory.relevance import semantic_query, semantic_threshold

logger = logging.getLogger(__name__)
_RANK_SECONDS = 1.5


async def negotiation_facts(
    memory: DualDomainMemoryService,
    supabase: SupabaseBridge,
    settings: Settings,
    lease: dict[str, Any],
    *,
    topic: str,
    recent: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    # Only the public topic from the successful claim may leave this boundary.
    # No brief, revision feedback, preference, or caller-supplied space ID.
    topic = topic.strip()
    if (len(recent) != 3 or not semantic_query(topic)
            or not settings.embedding_configured or memory.vector_backend != "pgvector"):
        return recent
    store = memory.vector_store
    if not isinstance(store, PGVectorBaseVectorStore):
        return recent
    params = {f"p_{k}": lease[k] for k in ("actor", "nid", "version", "request_id")}
    scope = await supabase.rpc_as_admin("extend_negotiation_recall", {**params, "p_candidates": None})
    if not scope:
        return recent
    rid = scope["relationship_id"]
    shared = memory.shared_scope(rid)
    candidates = []
    try:
        async with asyncio.timeout(_RANK_SECONDS):
            vector = await memory.embed_query_scoped(user_id=lease["actor"], relationship_id=rid, query=topic)
            if vector:
                minimum = semantic_threshold(settings.embedding_model)
                hints = await store.rank_scope_hints(
                    memory._SEMANTIC_COLLECTION, vector, [shared], scope["exclude"], minimum
                )
                candidates = [
                    {"id": h["id"], "version": h["version"], "content_sha256": h["content_sha256"]}
                    for h in hints[:12]
                    if h["scope_id"] == shared and math.isfinite(h["score"]) and minimum <= h["score"] <= 1
                ]
    except Exception as exc:
        logger.warning("Negotiation ranking unavailable (%s)", type(exc).__name__)

    # Ranking is optional. Recheck the lease, grants and all original inputs
    # even on a timeout; never swallow an authorization failure after waiting.
    extra = await supabase.rpc_as_admin("extend_negotiation_recall", {**params, "p_candidates": candidates})
    if not isinstance(extra, list):
        raise ValueError("Invalid negotiation recall")
    # Only tag text from the reauthorized RPC. Vector metadata is not model input.
    older = [
        {"content": row["content"], "older": True}
        for row in extra if isinstance(row, dict) and isinstance(row.get("content"), str)
    ]
    return older + recent
