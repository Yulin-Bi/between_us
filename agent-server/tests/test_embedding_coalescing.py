"""Only in-flight embedding work can be shared. Never share authorization or results."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import InMemoryBaseVectorStore


@pytest.fixture
def memory():
    service = DualDomainMemoryService(Settings(_env_file=None, embedding_api_key="fixture"))
    service._embedder = AsyncMock()
    service._vector_store = InMemoryBaseVectorStore()
    return service


def row(mid, content="same", owner="a", space=None, version=1):
    return dict(id=mid, owner_id=owner, relationship_id=space, version=version,
                scope_type="shared" if space else "personal", content=content)


@pytest.mark.asyncio
async def test_same_text_batched_per_scope_but_rechecked_per_id_and_version(memory):
    docs = [row("a1"), row("a2", version=3), row("b", owner="b"),
            row("r1", owner=None, space="r"), row("r2", owner=None, space="r"),
            row("s", owner=None, space="s"), row("r3", space="r")]
    embed = memory._embedder.embed_documents
    embed.return_value = [[i, 1.] for i in range(5)]
    verify = AsyncMock(return_value={"a1", "b", "r1", "r2", "s", "r3"})
    result = await memory.sync_ledger_vectors(docs, prune_missing=False, revalidate_fn=verify)
    embed.assert_awaited_once_with(["same"] * 5)
    verify.assert_awaited_once_with([{"id": d["id"], "version": d["version"]} for d in docs])
    assert result["synced"] == 6 and result["stale_dropped"] == 1
    saved = memory.vector_store._docs[memory._SEMANTIC_COLLECTION]
    assert "ledger:a2" not in saved
    assert saved["ledger:r1"]["embedding"] == saved["ledger:r2"]["embedding"] == [2., 1.]
    assert saved["ledger:r1"]["embedding"] is not saved["ledger:r2"]["embedding"]
    assert saved["ledger:b"]["embedding"] == [1., 1.]
    assert saved["ledger:s"]["embedding"] == [3., 1.]
    assert saved["ledger:r3"]["embedding"] == [4., 1.]
    assert not memory._pending_embeddings


@pytest.mark.asyncio
async def test_partial_overlap_keeps_each_document_and_its_own_ticket(memory):
    started, release = asyncio.Event(), asyncio.Event()

    async def embed(values):
        started.set()
        await release.wait()
        return [[len(v), 1.] for v in values]

    memory._embedder.embed_documents.side_effect = embed
    first = asyncio.create_task(memory.sync_ledger_vectors(
        [row("a"), row("b", "second")], prune_missing=False,
    ))
    await asyncio.wait_for(started.wait(), 1)
    started.clear()
    second = asyncio.create_task(memory.sync_ledger_vectors(
        [row("c", "second", version=2), row("d", "new")], prune_missing=False,
    ))
    await asyncio.wait_for(started.wait(), 1)
    release.set()
    assert [r["synced"] for r in await asyncio.gather(first, second)] == [2, 2]
    assert [c.args[0] for c in memory._embedder.embed_documents.await_args_list] == [["same", "second"], ["new"]]
    saved = memory.vector_store._docs[memory._SEMANTIC_COLLECTION]
    assert [saved["ledger:" + mid]["embedding"][0] for mid in "abcd"] == [4, 6, 6, 3]
    assert saved["ledger:c"]["metadata"]["ledger_version"] == 2
    assert not memory._pending_embeddings


@pytest.mark.asyncio
async def test_query_scope_separation_and_independent_authorization(memory):
    memory._embedder.embed_query.return_value = [1., 0.]
    memory._vector_store = AsyncMock()
    memory._vector_store.rank_ledger.return_value = [
        ("ledger:left", "left", 1.), ("ledger:right", "right", 1.),
    ]

    async def recall(mid, owner, space):
        return await memory.recall_for_chat(user_id=owner, relationship_id=space, query="same query",
                                            confirmed_memories=[row(mid, mid, owner)])

    result = await asyncio.gather(recall("left", "a", "r"), recall("right", "a", "r"),
                                  recall("left", "b", "r"), recall("left", "a", "s"))
    assert [[m.mem_id for m in hits] for hits in result] == [["left"], ["right"], ["left"], ["left"]]
    assert memory._embedder.embed_query.await_count == 3
    assert memory.vector_store.rank_ledger.await_count == 4
    assert not memory._pending_embeddings
    await recall("left", "a", "r")
    assert memory._embedder.embed_query.await_count == 4


@pytest.mark.asyncio
async def test_cancel_only_after_the_last_waiter_leaves(memory):
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def blocked(query):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    memory._embedder.embed_query.side_effect = blocked
    first, second = [asyncio.create_task(memory.embed_query_scoped(
        user_id="a", relationship_id=None, query="sample",
    )) for _ in range(2)]
    await asyncio.wait_for(started.wait(), 1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert not cancelled.is_set() and memory._embedder.embed_query.await_count == 1
    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second
    assert cancelled.is_set() and not memory._pending_embeddings


@pytest.mark.asyncio
async def test_shared_failure_is_not_cached_and_never_partially_written(memory):
    memory._embedder.embed_documents.side_effect = [[[1., 0.]], TimeoutError(), [[1., 0.], [0., 1.]]]

    async def sync():
        return await memory.sync_ledger_vectors([row("a"), row("b", "second")], prune_missing=False)

    for error in (ValueError, TimeoutError):
        results = await asyncio.gather(sync(), sync(), return_exceptions=True)
        assert all(isinstance(r, error) for r in results)
        assert not memory._pending_embeddings
        assert not await memory.vector_store.list_doc_ids(memory._SEMANTIC_COLLECTION)
    assert (await sync())["synced"] == 2
    assert memory._embedder.embed_documents.await_count == 3
