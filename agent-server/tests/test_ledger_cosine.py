"""The ledger uses raw cosine. Scope hints remain opaque until separately authorized."""
from contextlib import asynccontextmanager
import hashlib
import math
import os
from uuid import UUID, uuid4

import pytest

from app.memory.pgvector_adapter import InMemoryBaseVectorStore, PGVectorBaseVectorStore


class Distances:
    @asynccontextmanager
    async def connect(self):
        yield self

    async def execute(self, statement, params):
        return [(str(i), "memory", value) for i, value in enumerate(
            (0.0, 0.2, 0.75, 1.0, 1.3, 2.0, float("nan"), float("inf"), float("-inf"), None)
        )]


async def test_authorized_ledger_returns_same_raw_cosine_on_both_backends():
    pg = PGVectorBaseVectorStore(Distances())
    mem = InMemoryBaseVectorStore()
    expected = [1.0, 0.8, 0.25, 0.0, -0.3, -1.0]
    docs = [dict(id=str(i), scope_id="personal:a", content="memory",
                 embedding=[c, math.sqrt(1.0 - c*c)]) for i, c in enumerate(expected)]
    docs.append(dict(id="bad", scope_id="personal:a", content="invalid", embedding=[math.nan, 1.0]))
    await mem.add_docs("test", docs)
    args = [dict(doc_id=d["id"], scope_id=d["scope_id"], version=2) for d in docs]
    for backend in (pg, mem):
        rows = await backend.rank_ledger("test", [1.0, 0.0], args)
        assert [key for key, _, _ in rows] == [str(i) for i in range(len(expected))]
        assert [score for _, _, score in rows] == pytest.approx(expected)


@pytest.mark.parametrize("scopes", [[], ["personal:a", "personal:b"], ["unknown:a"], ["shared:"]])
async def test_invalid_scope_lists_do_not_search(scopes):
    pg = PGVectorBaseVectorStore(None)
    assert await pg.rank_scope_hints("test", [1.0], scopes, [], 0.5) == []


@pytest.mark.parametrize("keyword", ["", "   ", "一", " 字 ", "a" * 129])
async def test_invalid_keyword_does_not_issue_sql(keyword):
    pg = PGVectorBaseVectorStore(None)
    assert await pg.rank_scope_hints("test", None, ["personal:a"], [], 0.5, keyword) == []


@pytest.mark.skipif(os.getenv("PERF_SYNTHETIC") != "yes", reason="isolated PostgreSQL fixture only")
async def test_projected_agreement_vectors_require_the_current_reader_model():
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(os.environ["PERF_FIXTURE_DSN"],
                                 connect_args={"server_settings": {"search_path": "public,extensions"}})
    projection = {"version": 1, "model": "text-embedding-v3", "dim": 1024}
    name = "agreement-model-test"
    store = PGVectorBaseVectorStore(engine, agreement_projection=projection)
    vec = [1.] + [0.] * 1023
    mid = str(UUID(int=602))
    doc_id = "ledger:" + mid
    args = [dict(doc_id=doc_id, scope_id="shared:r", version=1)]
    try:
        await store.update_collection_metadata(name, {"other": 17})
        await store.update_collection_metadata(name, {"agreement_projection": projection})
        await store.update_collection_metadata(name, {"agreement_projection": projection})
        assert await store.get_collection_metadata(name) == {"other": 17, "agreement_projection": projection}
        await store.add_docs(name, [dict(id=doc_id, scope_id="shared:r", content="共同约定（待完成）：散步",
                                         embedding=vec, metadata={"ledger_version": 1, "content_hash": "digest",
                                                                  "agreement_projection": projection})])
        assert (await store.list_doc_fingerprints(name))[doc_id] == "digest"
        assert (await store.rank_ledger(name, vec, args))[0][0] == doc_id
        assert (await store.rank_scope_hints(name, vec, ["shared:r"], [], 0.5))[0]["id"] == mid
        for wrong in (None, dict(projection, model="other"), dict(projection, dim=512)):
            reader = PGVectorBaseVectorStore(engine, agreement_projection=wrong)
            assert (await reader.list_doc_fingerprints(name))[doc_id] == ""
            assert not await reader.rank_ledger(name, vec, args)
            assert not await reader.rank_scope_hints(name, vec, ["shared:r"], [], 0.5)
    finally:
        await store.delete_collection(name)
        await engine.dispose()


@pytest.mark.skipif(os.getenv("PERF_SYNTHETIC") != "yes", reason="isolated PostgreSQL fixture only")
async def test_scope_hints_rank_each_domain_exactly_and_return_no_content():
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(os.environ["PERF_FIXTURE_DSN"],
                                 connect_args={"server_settings": {"search_path": "public,extensions"}})
    store = PGVectorBaseVectorStore(engine)
    query = [1.0] + [0.0] * 1023
    collection = f"scope-hints-{uuid4()}"
    scopes = ["personal:a", "shared:r"]
    body = "  一条模拟记忆  "

    def document(i, scope, cos=1.0, ver=3):
        return dict(id="ledger:" + str(UUID(int=i)), scope_id=scope, content=body,
                    embedding=[cos, math.sqrt(1.0 - cos*cos)] + [0.0] * 1022,
                    metadata={} if ver is None else {"ledger_version": ver})

    try:
        # Closer unrelated documents must not exhaust the shared HNSW candidate budget.
        docs = [document(i, "personal:elsewhere") for i in range(200, 265)]
        docs += [document(i, scopes[0], ver=v)
                 for i, v in enumerate((None, 0, -1, "bad", 9223372036854775808), 300)]
        docs += [dict(document(400, scopes[0]), id="ledger:not-a-uuid"),
                 dict(document(401, scopes[0]), id="distilled:" + str(UUID(int=401)))]
        docs += [document(i, scopes[i % 2], 0.95 - 0.01*i) for i in range(30)]
        await store.add_docs(collection, docs)
        await store.add_docs("another-collection", [document(500, scopes[0])])
        excluded = [document(0, scopes[0])["id"]]
        hits = await store.rank_scope_hints(collection, query, scopes, excluded, 0.5)
        assert [int(UUID(h["id"])) for h in hits] == list(range(1, 25))
        for i, item in enumerate(hits, 1):
            assert item == {"id": str(UUID(int=i)), "scope_id": scopes[i % 2], "version": 3,
                            "score": pytest.approx(0.95 - 0.01*i, abs=1e-5),
                            "content_sha256": hashlib.sha256(body.encode()).hexdigest()}
        high = await store.rank_scope_hints(collection, query, scopes[:1], [], 0.915)
        assert [int(UUID(h["id"])) for h in high] == [0, 2]
        assert not await store.rank_scope_hints(collection, query, scopes, [], 0.99)
        # The literal fallback must not interpret wildcards or return unversioned vectors.
        hints = await store.rank_scope_hints(collection, None, scopes, excluded, 0.99, "模拟")
        assert len(hints) == 24 and all(h["score"] is None for h in hints)
        assert all(int(UUID(h["id"])) in range(1, 30) for h in hints)
        assert all(sum(h["scope_id"] == scope for h in hints) == 12 for scope in scopes)
        literal = dict(document(501, scopes[0]), content="测试 A%_B")
        await store.add_docs(collection, [
            literal, dict(document(502, scopes[0]), content="AaaB"),
            dict(document(503, scopes[0], ver=None), content="A%_B"),
        ])
        # Below the cosine cutoff the literal match must still be available.
        mixed = await store.rank_scope_hints(collection, [-x for x in query], scopes, [], 0.99, "a%_b")
        assert [(m["id"], m["score"]) for m in mixed] == [(str(UUID(int=501)), -1.0)]
        matches = await store.rank_scope_hints(collection, None, scopes, [], 0.99, "a%_b")
        assert matches == [dict(id=str(UUID(int=501)), version=3, scope_id=scopes[0], score=None,
                                content_sha256=hashlib.sha256(literal["content"].encode()).hexdigest())]
    finally:
        await engine.dispose()
