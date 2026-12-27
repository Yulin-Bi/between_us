"""Structured synonym aliases, scope isolation, and bound SQL safety for memory recall."""

import hashlib
import os
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import PGVectorBaseVectorStore


def setup(*texts):
    svc = DualDomainMemoryService(
        Settings(_env_file=None, embedding_api_key="fixture", embedding_model="text-embedding-v3"),
        supabase=AsyncMock(),
    )
    rows = [dict(id=str(uuid4()), owner_id="me", scope_type="personal", version=2, content=t)
            for t in texts]
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1., 0.]
    svc._vector_store = Mock(spec=PGVectorBaseVectorStore)
    svc._vector_store.rank_ledger.return_value = [("ledger:" + r["id"], r["content"], .54) for r in rows]
    return svc, rows


async def matches(svc, rows, query, lease=("req", "token"), **kwargs):
    hits = await svc.recall_for_chat(
        query=query, user_id="me", relationship_id="here", confirmed_memories=rows,
        chat_lease=lease, **kwargs,
    )
    return [hit for hit in hits if hit.score >= .25]


async def test_aliases_match_cleanly_and_obey_account_and_space_scope():
    svc, rows = setup("调律报价120元", "调律报价130元", "调律报价140元", "调律报价150元", "钢琴维护预算300元")
    rows[1].update(owner_id="peer")
    rows[2].update(relationship_id="elsewhere")
    rows[3].update(scope_type="shared", relationship_id="here")
    hits = await matches(svc, rows, "钢琴维护", aliases=("调律",), memory_scope="personal")
    assert {hit.content for hit in hits} == {rows[4]["content"], rows[0]["content"]}
    assert all(not hit.evidence_limit for hit in hits)


async def test_older_aliases_keep_the_same_snapshot_version_and_authorization_checks():
    svc, rows = setup(*(f"草稿{i}" for i in range(32)))
    svc._embedder.embed_query.side_effect = TimeoutError()
    older = [dict(rows[0], id=str(uuid4()), field="inferred", content=f"单车骑行{i}") for i in range(4)]
    store = svc.vector_store
    store.rank_scope_hints.return_value = [
        dict(id=r["id"], version=2, score=None, scope_id="personal:me",
             content_sha256=hashlib.sha256(r["content"].encode()).hexdigest()) for r in older
    ]
    rpc = svc._supabase.rpc_as_admin
    rpc.return_value = [older[0], dict(older[1], version=3), dict(older[2], content="单车骑行有变")]
    hits = await matches(svc, rows, "自行车", aliases=("单车",))
    assert [h.mem_id for h in hits] == [older[0]["id"]]
    store.rank_scope_hints.assert_awaited_once()
    assert store.rank_scope_hints.await_args.kwargs == {"keyword": "自行车", "aliases": ("单车",)}
    rpc.assert_awaited_once()
    assert rpc.await_args.args[1]["p_token"] == "token"
    rpc.side_effect = RuntimeError("STALE_CONTEXT")
    with pytest.raises(RuntimeError, match="STALE_CONTEXT"):
        await matches(svc, rows, "自行车", aliases=("单车",))


@pytest.mark.parametrize("query", [None, [1., 0.]])
async def test_sql_uses_bound_substrings_in_one_scoped_scan(query):
    engine = Mock()
    engine.connect.return_value = AsyncMock()
    conn = engine.connect.return_value.__aenter__.return_value
    conn.execute.return_value = []
    aliases = ("A%_B", "O'Neill", "行程单", "发票")
    store = PGVectorBaseVectorStore(engine)
    await store.rank_scope_hints("test", query, ["personal:me"], [], .65, "订单", aliases=aliases)
    conn.execute.assert_awaited_once()
    sql, params = conn.execute.await_args.args
    assert str(sql).count("limit 12") == 1 and "v.scope_id = s.scope_id" in str(sql)
    for i, alias in enumerate(aliases):
        assert alias not in str(sql) and params[f"alias{i}"] == alias
        assert f"strpos(lower(v.content), lower(:alias{i}))" in str(sql)


@pytest.mark.skipif(os.getenv("PERF_SYNTHETIC") != "yes", reason="isolated PostgreSQL fixture only")
async def test_older_literals_in_pgvector_with_and_without_embedding():
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(os.environ["PERF_FIXTURE_DSN"],
                                 connect_args={"server_settings": {"search_path": "public,extensions"}})
    store = PGVectorBaseVectorStore(engine)
    name = "aliases-" + str(uuid4())
    vec = [1.] + [0.] * 1023
    docs = [dict(id="ledger:" + str(uuid4()), scope_id="personal:me", content=t,
                 embedding=vec, metadata={"ledger_version": 1})
            for t in ("车票", "A%_B", "A123B", "O'Neill", "车票作废")]
    docs[-1]["scope_id"] = "personal:other"
    try:
        await store.add_docs(name, docs)
        for query in (None, [-v for v in vec]):
            hits = await store.rank_scope_hints(
                name, query, ["personal:me"], [], .65, "车票", aliases=("a%_b", "O'Neill"),
            )
            assert {h["id"] for h in hits} == {docs[i]["id"][7:] for i in (0, 1, 3)}
            assert hits[0]["id"] == docs[0]["id"][7:]
    finally:
        await store.delete_collection(name)
        await engine.dispose()
