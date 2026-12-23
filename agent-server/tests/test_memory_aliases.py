"""Explicit topic alternatives, with synthetic ledger rows and no model calls."""

import hashlib
import os
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import PGVectorBaseVectorStore
from app.memory.relevance import recall_aliases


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


async def test_aliases_require_literal_phrases_and_stay_separate_from_coverage_and_cosine():
    svc, rows = setup("今年不参与演出", "周末去看了话剧", "上周的音乐会很精彩", "讨论音乐的聚会", "无关内容")
    assert not await matches(svc, rows, "演出 话剧 音乐会")
    svc._embedder.reset_mock()
    svc.vector_store.rank_ledger.return_value[-1] = ("ledger:" + rows[-1]["id"], "无关内容", .649)
    hits = await matches(svc, rows, "演出 | 话剧 | 音乐会")
    assert [h.content for h in hits] == [r["content"] for r in rows[:3]]
    assert not hits[0].evidence_limit and all("核实" in h.evidence_limit for h in hits[1:])
    svc._embedder.embed_query.assert_awaited_once_with("演出")


@pytest.mark.parametrize("invalid", ["", "秒", "!!!", "那个时间", "地点", "待办", "学费", "问" * 33])
def test_invalid_or_generic_alternatives_do_not_broaden_recall(invalid):
    assert recall_aliases("家用账单|" + invalid) == ("家用账单", ())


async def test_four_or_five_phrases_still_use_one_embedding_and_overflow_keeps_only_the_primary():
    svc, rows = setup("婚庆影楼交付电子底片", "相馆发来选片通知")
    for query in ("摄影|拍摄|拍照|影楼", "摄影|拍摄|拍照|影楼|相馆", "摄影|拍摄|拍照|影楼|相馆|写真"):
        svc._embedder.reset_mock()
        hits = await matches(svc, rows, query)
        assert len(hits) == {3: 1, 4: 2, 5: 0}[query.count("|")]
        assert all(h.evidence_limit for h in hits)
        svc._embedder.embed_query.assert_awaited_once_with("摄影")


@pytest.mark.parametrize("lease", [None, ("req", ""), (" ", "token")])
async def test_pipe_remains_literal_outside_a_chat_lease(lease):
    query = "收支|记账"
    svc, rows = setup("备份文件名是收支|记账", "昨天还没开始记账")
    hits = await matches(svc, rows, query, lease)
    assert [hit.mem_id for hit in hits] == [rows[0]["id"]]
    svc._embedder.embed_query.assert_awaited_once_with(query)


async def test_invalid_alternative_cannot_cancel_the_primary_measurement():
    svc, rows = setup("门票多少钱要再确认")
    assert not await matches(svc, rows, "门票多少钱|几点")


async def test_alternatives_do_not_widen_scope_or_bind_unrelated_amounts():
    svc, rows = setup("调律报价120元", "调律报价130元", "调律报价140元", "调律报价150元", "钢琴维护预算300元")
    rows[1].update(owner_id="peer")
    rows[2].update(relationship_id="elsewhere")
    rows[3].update(scope_type="shared", relationship_id="here")
    query = "钢琴维护|调律"
    hits = await matches(svc, rows, query, evidence_question="钢琴维护多少钱？", memory_scope="personal")
    assert [hit.content for hit in hits] == [rows[4]["content"], rows[0]["content"]]
    assert not hits[0].evidence_limit and "数值" in hits[1].evidence_limit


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
    hits = await matches(svc, rows, "自行车|单车")
    assert [h.mem_id for h in hits] == [older[0]["id"]] and hits[0].evidence_limit
    store.rank_scope_hints.assert_awaited_once()
    assert store.rank_scope_hints.await_args.kwargs == {"keyword": "自行车", "aliases": ("单车",)}
    rpc.assert_awaited_once()
    assert rpc.await_args.args[1]["p_token"] == "token"
    rpc.side_effect = RuntimeError("STALE_CONTEXT")
    with pytest.raises(RuntimeError, match="STALE_CONTEXT"):
        await matches(svc, rows, "自行车|单车")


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
