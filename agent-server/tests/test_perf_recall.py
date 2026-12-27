import asyncio
from unittest.mock import AsyncMock
import os

import pytest
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import InMemoryBaseVectorStore, PGVectorBaseVectorStore


async def test_one_embedding_both_domains_no_unauthorized_data():
    svc = DualDomainMemoryService(Settings(_env_file=None, embedding_api_key="fake"))
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1., 0.]
    svc._ltm = AsyncMock()
    svc._initialized = True
    store = svc._vector_store = InMemoryBaseVectorStore()
    await store.create_collection(svc._SEMANTIC_COLLECTION, {})
    await store.add_docs(svc._SEMANTIC_COLLECTION, [
        dict(id="ledger:" + k, scope_id=s, content=k, embedding=[1.,0.])
        for k,s in [("a","personal:u"),("b","shared:r"),("c","shared:r2"),("d","personal:u")]])
    async def recall(rows):
        return await svc.recall_for_chat(query="sample query", user_id="u", relationship_id="r",
                                         confirmed_memories=rows)
    await recall([dict(id="x", content="foo",field="tone")])
    svc._embedder.embed_query.assert_not_awaited()
    rows = [dict(id="a",content="a"),dict(id="b",content="b",field="shared"),
            dict(id="c",content="c",scope_type="shared",relationship_id="r2")]
    hits = await recall(rows)
    assert {h.mem_id for h in hits if h.source.endswith("_semantic")} == {"a","b"}
    svc._embedder.embed_query.assert_awaited_once()
    svc._ltm.search_user_mem.assert_not_awaited()
    svc._embedder.embed_query.side_effect = TimeoutError()
    assert len(await recall(rows)) == 2


@pytest.mark.skipif(os.getenv("PERF_SYNTHETIC") != "yes", reason="disposable container only")
async def test_real_pgvector_scope_and_version():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy import text
    engine = create_async_engine(os.environ["PERF_FIXTURE_DSN"],
        connect_args={"server_settings":{"search_path":"public,extensions"}})
    store = PGVectorBaseVectorStore(engine)
    vec = [1.] * 1024
    await store.add_docs("fixture", [dict(id="ledger:test",scope_id="personal:a",content="ok",
                                       embedding=vec,metadata={"ledger_version":3,"content_hash":"same"})])
    async def rank(scope, ver):
        return await store.rank_ledger("fixture",vec,[dict(doc_id="ledger:test",scope_id=scope,version=ver)])
    for version, expected in [(3, "same"), (4, "")]:
        fp = await store.list_doc_fingerprints("fixture", doc_ids=["ledger:test"],
                                               versions={"ledger:test": version})
        assert fp == {"ledger:test": expected}
    assert not await rank("personal:b",3)
    assert not await rank("personal:a",4)
    results = await asyncio.gather(*(rank("personal:a",3) for _ in range(20)))
    assert all(len(r)==1 and r[0][2] > .99 for r in results)
    await engine.dispose()
