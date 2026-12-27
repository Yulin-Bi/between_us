"""Regression tests for Batch 1B memory recall UX fixes (ranking, query parsing, dual_domain)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.pgvector_adapter import PGVectorBaseVectorStore
from app.memory.query_parser import BEIJING_TZ, parse_chinese_time_window, parse_memory_query
from app.memory.ranking import apply_threshold
from app.memory.recall_trace import RecallStep
from app.memory.reranker import AsyncAPIReranker


# ---------------------------------------------------------------------------
# 1. query_parser: time-phrase priority & pure-time generic recall queries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected_range"),
    [
        # Anchor: 2026-06-10 14:00+08:00
        ("我今天突然想起去年12月去日本的事", (date(2025, 12, 1), date(2025, 12, 31))),
        ("明天见老朋友，帮我回忆2024年8月露营的记录", (date(2024, 8, 1), date(2024, 8, 31))),
        ("这周整理一下2025-12-01的体检结果", (date(2025, 12, 1), date(2025, 12, 1))),
        ("我今天突然想起上个月去医院的事", (date(2026, 5, 1), date(2026, 5, 31))),
        ("明天开会前帮我查一下上周讨论的方案", (date(2026, 6, 1), date(2026, 6, 7))),
        ("这两天想翻一下2024年8月露营照片", (date(2024, 8, 1), date(2024, 8, 31))),
        ("今天突然想起去年去云南旅行的记录", (date(2025, 1, 1), date(2025, 12, 31))),
    ],
)
def test_explicit_absolute_and_past_time_phrases_override_utterance_time_words(
    query: str, expected_range: tuple[date, date],
):
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    win = parse_chinese_time_window(query, now=anchor)
    assert win is not None
    assert win.date_range() == expected_range


@pytest.mark.parametrize(
    "query",
    [
        "我去年12月有什么记忆？",
        "上个月发生了什么事",
        "帮我回忆一下去年12月的记录",
        "今天有什么安排？",
        "上周有哪些事情",
    ],
)
def test_pure_time_with_generic_recall_nouns_keeps_time_stripped_false(query: str):
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    parsed = parse_memory_query(query, now=anchor)
    assert parsed.time_window is not None
    assert parsed.time_stripped is False
    assert parsed.semantic_text == parsed.sanitized


@pytest.mark.asyncio
async def test_pure_time_generic_query_surfaces_event_at_memories_via_time_standalone():
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    svc = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        {
            "id": "m-dec25",
            "scope_type": "personal",
            "owner_id": "u1",
            "event_at": "2025-12-15T12:00:00+08:00",
            "content": "去北海道滑雪泡温泉住了松风旅馆",
        },
        {
            "id": "m-other",
            "scope_type": "personal",
            "owner_id": "u1",
            "event_at": "2026-03-10T12:00:00+08:00",
            "content": "春天去公园野餐放风筝",
        },
    ]
    out = await svc.recall_for_chat(
        query="我去年12月有什么记忆？",
        user_id="u1",
        relationship_id=None,
        confirmed_memories=rows,
        now=anchor,
    )
    hits = [m.mem_id for m in out if m.score >= 0.25]
    assert hits == ["m-dec25"]


# ---------------------------------------------------------------------------
# 2. dual_domain: rerank_query retains time phrase + small-pool coarse threshold
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rerank_query_retains_original_time_phrase_while_embedding_strips_it():
    captured_rerank_queries: list[str] = []
    captured_embed_queries: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        captured_rerank_queries.append(body["query"])
        docs = body["documents"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": i, "relevance_score": 0.91 if "12月" in d else 0.30}
                    for i, d in enumerate(docs)
                ]
            },
        )

    settings = Settings(
        _env_file=None,
        embedding_api_key="test-emb",
        embedding_model="text-embedding-v4",
        memory_rerank_enabled=True,
        memory_rerank_dialect="cohere",
        memory_rerank_base_url="https://rr.invalid/v1",
        memory_rerank_api_key="test-rr",
        memory_rerank_model="qwen3-rerank",
        memory_rerank_min_score=0.15,
        memory_rerank_min_score_ratio=0.40,
    )
    svc = DualDomainMemoryService(settings)

    async def fake_embed(text: str):
        captured_embed_queries.append(text)
        return [0.5, 0.5]

    svc._embedder = SimpleNamespace(embed_query=fake_embed)
    svc._vector_store = SimpleNamespace(
        rank_ledger=AsyncMock(
            return_value=[
                ("ledger:m1", "2025年12月去日本滑雪泡温泉", 0.60),
                ("ledger:m2", "平时喜欢吃日式拉面", 0.58),
            ]
        )
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=client,
    )
    rows = [
        {"id": "m1", "scope_type": "personal", "owner_id": "u1", "content": "2025年12月去日本滑雪泡温泉"},
        {"id": "m2", "scope_type": "personal", "owner_id": "u1", "content": "平时喜欢吃日式拉面"},
    ]
    anchor = datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ)
    try:
        out = await svc.recall_for_chat(
            query="去年12月去日本玩了什么",
            user_id="u1",
            confirmed_memories=rows,
            now=anchor,
        )
    finally:
        await client.aclose()

    assert captured_embed_queries and "去年12月" not in captured_embed_queries[0]
    assert captured_rerank_queries and "去年12月" in captured_rerank_queries[0]
    # Both m1 (0.95 capped) and m2 (0.30 >= 0.28 protected from 0.40 * 0.95 = 0.38!) survive!
    assert [m.mem_id for m in out] == ["m1", "m2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "paraphrase_sim"),
    [
        ("text-embedding-v4", 0.26),  # small-pool coarse threshold 0.22 (< normal 0.35)
        ("text-embedding-v3", 0.33),  # small-pool coarse threshold 0.30 (< normal 0.45)
    ],
)
async def test_small_pool_relaxes_coarse_threshold_for_rerank_without_leaking_on_degrade(
    model: str, paraphrase_sim: float,
):
    def ok_handler(req: httpx.Request) -> httpx.Response:
        docs = json.loads(req.content.decode())["documents"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": i, "relevance_score": 0.82 if "咖啡因" in d else 0.04}
                    for i, d in enumerate(docs)
                ]
            },
        )

    settings = Settings(
        _env_file=None,
        embedding_api_key="test-emb",
        embedding_model=model,
        memory_rerank_enabled=True,
        memory_rerank_dialect="cohere",
        memory_rerank_base_url="https://rr.invalid/v1",
        memory_rerank_api_key="test-rr",
        memory_rerank_model="qwen3-rerank",
        memory_rerank_min_score=0.15,
    )
    rows = [
        {"id": "m-para", "scope_type": "personal", "owner_id": "u1", "content": "下午喝含咖啡因的饮料会睡不着"},
        {"id": "m-noise", "scope_type": "personal", "owner_id": "u1", "content": "周末去郊外爬山看日出"},
    ]
    svc = DualDomainMemoryService(settings)
    svc._embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[0.5, 0.5]))
    svc._vector_store = SimpleNamespace(
        rank_ledger=AsyncMock(
            return_value=[
                ("ledger:m-para", rows[0]["content"], paraphrase_sim),
                ("ledger:m-noise", rows[1]["content"], 0.15),
            ]
        )
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=client,
    )
    try:
        out = await svc.recall_for_chat(
            query="晚上失眠跟饮品习惯有关吗",
            user_id="u1",
            confirmed_memories=rows,
        )
    finally:
        await client.aclose()
    assert [m.mem_id for m in out] == ["m-para"]

    # If rerank times out, uncalibrated fallback strictly blocks the low-cosine candidate!
    fail_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")))
    )
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=fail_client,
    )
    try:
        out_deg = await svc.recall_for_chat(
            query="晚上失眠跟饮品习惯有关吗",
            user_id="u1",
            confirmed_memories=rows,
        )
    finally:
        await fail_client.aclose()
    assert [m for m in out_deg if m.score >= 0.25] == []


# ---------------------------------------------------------------------------
# 3. dual_domain: force_older_expand & time-filter fallback retry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_force_older_expand_triggers_below_32_and_retries_without_time_filter():
    bridge = AsyncMock()
    settings = Settings(
        _env_file=None,
        embedding_api_key="test-emb",
        embedding_model="text-embedding-v3",
        memory_time_filter_enabled=True,
    )
    svc = DualDomainMemoryService(settings, supabase=bridge)
    store = Mock(spec=PGVectorBaseVectorStore)
    store.rank_ledger = AsyncMock(return_value=[])
    svc._vector_store = store
    svc._vector_backend = "pgvector"
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1.0, 0.0]

    older_row = {
        "id": "older-rescheduled",
        "version": 3,
        "scope_type": "personal",
        "owner_id": "u-solo",
        "relationship_id": None,
        "field": "inferred",
        "content": "原定8月后来改到9月的露营行程改去了莫干山",
        "updated_at": datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat(),
    }
    older_hint = {
        "id": older_row["id"],
        "version": older_row["version"],
        "score": 0.88,
        "scope_id": "personal:u-solo",
        "content_sha256": hashlib.sha256(older_row["content"].encode()).hexdigest(),
    }

    # First call (with time_filter_expr) returns []; retry (without filter_expr) finds older_row!
    captured_filters: list[object] = []

    async def fake_rank_scope_hints(*_args, **kwargs):
        captured_filters.append(kwargs.get("filter_expr"))
        if kwargs.get("filter_expr") is not None:
            return []
        return [older_hint]

    store.rank_scope_hints = AsyncMock(side_effect=fake_rank_scope_hints)
    bridge.rpc_as_admin = AsyncMock(return_value=[older_row])

    # Only 5 candidates (< 32): default force_older_expand=False skips older_expand
    small_rows = [
        {"id": f"init-{i}", "version": 1, "scope_type": "personal", "owner_id": "u-solo", "content": f"记录 {i}"}
        for i in range(5)
    ]
    out_default = await svc.recall_for_chat(
        query="2024年8月露营去哪了",
        user_id="u-solo",
        relationship_id=None,
        confirmed_memories=small_rows,
        now=datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ),
    )
    assert [m for m in out_default if m.score >= 0.25] == []
    assert store.rank_scope_hints.await_count == 0

    # With force_older_expand=True: triggers even with 5 (<32) candidates, retries without time filter!
    traj: list[RecallStep] = []
    out_forced = await svc.recall_for_chat(
        query="2024年8月露营去哪了",
        user_id="u-solo",
        relationship_id=None,
        confirmed_memories=small_rows,
        now=datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ),
        force_older_expand=True,
        trajectory=traj,
    )
    assert len(captured_filters) == 2
    assert captured_filters[0] is not None
    assert captured_filters[1] is None
    assert [m.mem_id for m in out_forced if m.score >= 0.25] == ["older-rescheduled"]
    older_step = next(s for s in traj if s.stage == "older_expand")
    assert older_step.detail["triggered"] is True
    assert older_step.detail["older_verified"] == 1


# ---------------------------------------------------------------------------
# 4. dual_domain: rerank_preferences=True participates in BM25 + Rerank, excluded from pgvector
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rerank_preferences_enters_bm25_and_rerank_while_staying_out_of_pgvector():
    def rr_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        query = body["query"]
        docs = body["documents"]
        results = []
        for idx, doc in enumerate(docs):
            if "安慰" in query and "先陪着我" in doc:
                sc = 0.84
            elif "安慰" in query and "咖啡" in doc:
                sc = 0.05
            else:
                sc = 0.04
            results.append({"index": idx, "relevance_score": sc})
        return httpx.Response(200, json={"results": results})

    settings = Settings(
        _env_file=None,
        embedding_api_key="test-emb",
        embedding_model="text-embedding-v4",
        memory_rerank_enabled=True,
        memory_rerank_dialect="cohere",
        memory_rerank_base_url="https://rr.invalid/v1",
        memory_rerank_api_key="test-rr",
        memory_rerank_model="qwen3-rerank",
        memory_rerank_min_score=0.15,
    )
    svc = DualDomainMemoryService(settings)
    rank_ledger = AsyncMock(return_value=[("ledger:m-coffee", "我平时喝黑咖啡", 0.28)])
    svc._vector_store = SimpleNamespace(rank_ledger=rank_ledger)
    svc._embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[0.5, 0.5]))
    client = httpx.AsyncClient(transport=httpx.MockTransport(rr_handler))
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=client,
    )
    rows = [
        {"id": "m-coffee", "scope_type": "personal", "owner_id": "u1", "content": "我平时喝黑咖啡"},
        {"id": "p-care", "scope_type": "personal", "owner_id": "u1", "kind": "preference", "field": "care", "content": "先陪着我，不急着给建议"},
        {"id": "p-avoid", "scope_type": "personal", "owner_id": "u1", "kind": "preference", "field": "avoid", "content": "不要反复催促我"},
    ]
    try:
        # 1) Relevant query: p-care surfaces via Cross-Encoder, p-avoid dropped, pgvector NEVER saw preferences!
        out_care = await svc.recall_for_chat(
            query="我心情不好的时候怎么安慰我",
            user_id="u1",
            confirmed_memories=rows,
            rerank_preferences=True,
        )
        assert [m.mem_id for m in out_care] == ["p-care"]
        assert out_care[0].domain == "personal_preference"
        assert out_care[0].score == pytest.approx(0.84)
        sent_vec_ids = [c["doc_id"] for c in rank_ledger.await_args.args[2]]
        assert sent_vec_ids == ["ledger:m-coffee"]

        # 2) Unrelated query: NO unconditional 0.75 preference dump!
        out_unrel = await svc.recall_for_chat(
            query="护照放哪儿了",
            user_id="u1",
            confirmed_memories=rows,
            rerank_preferences=True,
        )
        assert out_unrel == []

        # 3) Backwards compatibility: default rerank_preferences=False still keeps unconditional 0.75 prefs
        out_legacy = await svc.recall_for_chat(
            query="护照放哪儿了",
            user_id="u1",
            confirmed_memories=rows,
        )
        pref_legacy = [m for m in out_legacy if m.domain == "personal_preference"]
        assert len(pref_legacy) == 2
        assert all(m.score >= 0.75 for m in pref_legacy)
    finally:
        await client.aclose()


def test_apply_threshold_protects_high_confidence_hits_above_028():
    items = [
        SimpleNamespace(id="h1", score=0.95),
        SimpleNamespace(id="h2", score=0.35),
        SimpleNamespace(id="h3", score=0.28),
        SimpleNamespace(id="low", score=0.25),
    ]
    kept, _ = apply_threshold(items, calibrated=True, min_score=0.15, min_score_ratio=0.40, min_results=0)
    assert [i.id for i in kept] == ["h1", "h2", "h3"]


@pytest.mark.asyncio
async def test_single_bigram_bm25_coarse_admission_rescues_long_query_without_uncalibrated_leak():
    def rr_handler(req: httpx.Request) -> httpx.Response:
        docs = json.loads(req.content.decode())["documents"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": i, "relevance_score": 0.89 if "香菜" in d else 0.03}
                    for i, d in enumerate(docs)
                ]
            },
        )

    settings = Settings(
        _env_file=None,
        memory_rerank_enabled=True,
        memory_rerank_dialect="cohere",
        memory_rerank_base_url="https://rr.invalid/v1",
        memory_rerank_api_key="test-rr",
        memory_rerank_model="qwen3-rerank",
        memory_rerank_min_score=0.15,
    )
    rows = [
        {"id": "m-cilantro", "scope_type": "personal", "owner_id": "u1", "content": "点外卖绝对不要加香菜"},
        {"id": "m-run", "scope_type": "personal", "owner_id": "u1", "content": "周末早上习惯去河边慢跑"},
        {"id": "m-cat", "scope_type": "personal", "owner_id": "u1", "content": "月底记得给猫咪买膨润土猫砂"},
        {"id": "m-book", "scope_type": "personal", "owner_id": "u1", "content": "睡前喜欢看纸质推理小说"},
    ]
    # Long natural query sharing ONLY 1 bigram ("香菜") with m-cilantro
    long_query = "周末家里来客人做饭，我平时对香菜什么态度？"

    svc = DualDomainMemoryService(settings)
    client = httpx.AsyncClient(transport=httpx.MockTransport(rr_handler))
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=client,
    )
    try:
        out_rr = await svc.recall_for_chat(query=long_query, user_id="u1", confirmed_memories=rows)
    finally:
        await client.aclose()
    assert [m.mem_id for m in out_rr] == ["m-cilantro"]

    # With rerank OFF, single-bigram admission does NOT fire -> uncalibrated stays conservative
    svc_off = DualDomainMemoryService(Settings(_env_file=None, memory_rerank_enabled=False))
    out_off = await svc_off.recall_for_chat(query=long_query, user_id="u1", confirmed_memories=rows)
    assert [m for m in out_off if m.score >= 0.25] == []


@pytest.mark.asyncio
async def test_force_older_expand_computes_qvec_when_filtered_page_empty_and_skips_retry_on_timeout():
    bridge = AsyncMock()
    settings = Settings(
        _env_file=None,
        embedding_api_key="test-emb",
        embedding_model="text-embedding-v3",
        memory_time_filter_enabled=True,
    )
    svc = DualDomainMemoryService(settings, supabase=bridge)
    store = Mock(spec=PGVectorBaseVectorStore)
    store.rank_ledger = AsyncMock(return_value=[])
    svc._vector_store = store
    svc._vector_backend = "pgvector"
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [0.6, 0.8]

    older_row = {
        "id": "older-1",
        "version": 1,
        "scope_type": "personal",
        "owner_id": "u-solo",
        "relationship_id": None,
        "field": "inferred",
        "content": "我习惯睡前听雨声白噪音",
    }
    store.rank_scope_hints = AsyncMock(
        return_value=[
            {
                "id": older_row["id"],
                "version": older_row["version"],
                "score": 0.90,
                "scope_id": "personal:u-solo",
                "content_sha256": hashlib.sha256(older_row["content"].encode()).hexdigest(),
            }
        ]
    )
    bridge.rpc_as_admin = AsyncMock(return_value=[older_row])

    # Empty post-filtered confirmed_memories + force_older_expand=True -> STILL embeds qvec for older_expand!
    out = await svc.recall_for_chat(
        query="睡前助眠放松方式",
        user_id="u-solo",
        relationship_id=None,
        confirmed_memories=[],
        force_older_expand=True,
    )
    assert [m.mem_id for m in out if m.score >= 0.25] == ["older-1"]
    svc._embedder.embed_query.assert_awaited_once()
    assert store.rank_scope_hints.await_args.args[1] == [0.6, 0.8]

    # If older_expand degrades with TimeoutError under time_filter_expr, do NOT retry a second time!
    store.rank_scope_hints = AsyncMock(side_effect=TimeoutError("pg timeout"))
    out_to = await svc.recall_for_chat(
        query="2024年8月露营去哪了",
        user_id="u-solo",
        relationship_id=None,
        confirmed_memories=[],
        now=datetime(2026, 6, 10, 14, 0, tzinfo=BEIJING_TZ),
        force_older_expand=True,
    )
    assert out_to == []
    assert store.rank_scope_hints.await_count == 1


@pytest.mark.asyncio
async def test_rerank_preferences_lexical_only_scores_via_bm25_not_unconditional_075():
    svc = DualDomainMemoryService(Settings(_env_file=None, memory_rerank_enabled=False))
    rows = [
        {"id": "p-tone", "scope_type": "personal", "owner_id": "u1", "kind": "preference", "field": "tone", "content": "沟通时希望温和简短"},
        {"id": "p-avoid", "scope_type": "personal", "owner_id": "u1", "kind": "preference", "field": "avoid", "content": "不要反复催促我"},
    ]
    out_hit = await svc.recall_for_chat(
        query="沟通温和简短",
        user_id="u1",
        confirmed_memories=rows,
        rerank_preferences=True,
    )
    hits = [m for m in out_hit if m.score >= 0.25]
    assert [m.mem_id for m in hits] == ["p-tone"]
    assert hits[0].score < 0.75

    out_miss = await svc.recall_for_chat(
        query="护照放哪儿了",
        user_id="u1",
        confirmed_memories=rows,
        rerank_preferences=True,
    )
    assert [m for m in out_miss if m.score >= 0.25] == []
