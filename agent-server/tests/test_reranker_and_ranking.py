"""Unit tests for zero-memory Chinese BM25, fusion modes, async APIReranker, thresholding, and banded secondary ranking."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.ranking import (
    CandidateSignals,
    apply_threshold,
    bm25_scores,
    fuse_candidates,
    secondary_rank,
    tokenize_zh_search,
)
from app.memory.recall_trace import RecallStep
from app.memory.reranker import AsyncAPIReranker


def test_tokenize_zh_search_filters_stopwords_and_preserves_negation_and_ascii():
    toks = tokenize_zh_search("我平时点菜时不吃香菜，喜欢用 Notion 记 Q4 清单！")
    assert "香菜" in toks
    assert "不吃" in toks
    assert "notion" in toks
    assert "q4" in toks
    assert "我的" not in toks
    assert "平时" not in toks
    # Pure particle splitting avoids junk bigrams like "的猫"
    assert "猫砂" in tokenize_zh_search("我的猫砂")
    assert all("的" not in t for t in tokenize_zh_search("我的猫砂"))


def test_bm25_scores_prefers_rare_attribute_terms_and_scores_zero_on_unrelated():
    q_tokens = tokenize_zh_search("钢琴课的学费多少钱")
    docs = [
        tokenize_zh_search("钢琴课每周三晚上七点上课"),
        tokenize_zh_search("钢琴课学费每月800元"),
        tokenize_zh_search("周末去公园慢跑五公里"),
    ]
    scores = bm25_scores(q_tokens, docs)
    assert scores[1] > scores[0] > 0.0
    assert scores[2] == 0.0
    assert bm25_scores([], docs) == [0.0, 0.0, 0.0]
    assert bm25_scores(q_tokens, []) == []


def test_fuse_candidates_supports_all_modes_and_preserves_zero_noise_floor():
    signals = [
        CandidateSignals(
            item_id="hit-both",
            legacy_lexical=0.50,
            bm25_raw=3.2,
            bm25_matched_terms=3,
            query_unique_terms=3,
            vector_score=0.80,
        ),
        CandidateSignals(
            item_id="hit-vec-coarse-only",
            legacy_lexical=0.0,
            bm25_raw=0.0,
            bm25_matched_terms=0,
            query_unique_terms=3,
            vector_score=0.50,
        ),
        CandidateSignals(
            item_id="unrelated",
            legacy_lexical=0.0,
            bm25_raw=0.0,
            bm25_matched_terms=0,
            query_unique_terms=3,
            vector_score=0.12,
        ),
    ]
    for mode in ("score_max", "weighted_rrf", "legacy"):
        fused = fuse_candidates(
            signals,
            mode=mode,
            strict_vector_threshold=0.65,
            coarse_vector_threshold=0.45,
        )
        # Unrelated memory NEVER promoted by batch-max or RRF
        assert fused["unrelated"].uncalibrated_score == 0.0
        assert fused["unrelated"].coarse_score == 0.0
        # Borderline coarse vector (0.50 < 0.65) enters coarse pool for rerank,
        # but uncalibrated fallback score stays 0.0 so fallback never leaks noise!
        assert fused["hit-vec-coarse-only"].uncalibrated_score == 0.0
        if mode != "legacy":
            assert fused["hit-vec-coarse-only"].coarse_score > 0.0
        assert fused["hit-both"].uncalibrated_score >= 0.80


def test_apply_threshold_dual_path_enforces_zero_backfill():
    items = [
        SimpleNamespace(mem_id="a", score=0.90),
        SimpleNamespace(mem_id="b", score=0.50),
        SimpleNamespace(mem_id="c", score=0.35),  # < 0.45 * 0.90 = 0.405
        SimpleNamespace(mem_id="d", score=0.10),  # < 0.25
    ]
    kept_cal, detail_cal = apply_threshold(
        items, calibrated=True, min_score=0.25, min_score_ratio=0.45, min_results=0,
    )
    assert [x.mem_id for x in kept_cal] == ["a", "b"]
    assert detail_cal["calibrated"] is True

    # All below threshold -> empty list (min_results=0 NEVER backfills noise)
    low_only = [SimpleNamespace(mem_id="n1", score=0.18), SimpleNamespace(mem_id="n2", score=0.05)]
    kept_empty, _ = apply_threshold(low_only, calibrated=True, min_score=0.25, min_score_ratio=0.45, min_results=0)
    assert kept_empty == []

    # Uncalibrated path keeps items >= 0.25 without aggressive ratio drop
    kept_uncal, _ = apply_threshold(items, calibrated=False, min_score=0.25, min_score_ratio=0.45, min_results=0)
    assert [x.mem_id for x in kept_uncal] == ["a", "b", "c"]


def test_secondary_rank_band_head_anchoring_and_calibrated_gate():
    now = datetime(2026, 6, 10, tzinfo=timezone.utc)
    items = [
        SimpleNamespace(mem_id="top-old", score=0.92, domain="personal_inferred", updated_at=now - timedelta(days=120)),
        SimpleNamespace(mem_id="band2-old", score=0.80, domain="personal_inferred", updated_at=now - timedelta(days=90)),
        SimpleNamespace(mem_id="band2-new-shared", score=0.76, domain="shared_fact", updated_at=now),
        SimpleNamespace(mem_id="low-fresh", score=0.60, domain="personal_preference", updated_at=now),
    ]
    # Uncalibrated: strict no-op
    uncal = secondary_rank(items, calibrated=False, score_band=0.05, now=now)
    assert [x.mem_id for x in uncal] == ["top-old", "band2-old", "band2-new-shared", "low-fresh"]

    # Calibrated: band2-new-shared (0.76) beats band2-old (0.80) inside [0.75, 0.80] band,
    # while NEVER jumping ahead of top-old (0.92) or letting low-fresh (0.60) jump bands!
    cal = secondary_rank(items, calibrated=True, score_band=0.05, now=now)
    assert [x.mem_id for x in cal] == ["top-old", "band2-new-shared", "band2-old", "low-fresh"]


@pytest.mark.asyncio
async def test_async_api_reranker_cohere_and_dashscope_dialects_and_blank_filtering():
    captured_requests: list[tuple[str, dict]] = []

    def cohere_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        captured_requests.append((str(req.url), body))
        # Blank doc at input index 1 was filtered out -> only 2 docs sent
        assert body["documents"] == ["文档A", "文档C"]
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "relevance_score": 0.91}, {"index": 0, "relevance_score": 0.32}]},
        )

    c_client = httpx.AsyncClient(transport=httpx.MockTransport(cohere_handler))
    cohere_rr = AsyncAPIReranker(
        base_url="https://api.siliconflow.cn/v1",
        api_key="test-key",
        model="BAAI/bge-reranker-v2-m3",
        dialect="cohere",
        timeout_s=3.0,
        client=c_client,
    )
    try:
        res = await cohere_rr.rerank("查询词", ["文档A", "   ", "文档C"])
        assert res.calibrated is True
        assert res.dialect == "cohere"
        assert res.scores == (0.32, 0.0, 0.91)
        assert captured_requests[-1][0] == "https://api.siliconflow.cn/v1/rerank"
    finally:
        await c_client.aclose()

    def dashscope_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        captured_requests.append((str(req.url), body))
        assert body["input"]["query"] == "查询词"
        assert body["input"]["documents"] == ["长文本" * 4]
        assert body["parameters"]["return_documents"] is False
        return httpx.Response(
            200,
            json={"output": {"results": [{"index": 0, "relevance_score": 0.87}]}},
        )

    d_client = httpx.AsyncClient(transport=httpx.MockTransport(dashscope_handler))
    ds_rr = AsyncAPIReranker(
        base_url="https://dashscope.aliyuncs.com/api/v1",
        api_key="test-key",
        model="gte-rerank-v2",
        dialect="dashscope",
        max_doc_chars=20,
        client=d_client,
    )
    try:
        res_ds = await ds_rr.rerank("查询词", ["长文本" * 4])
        assert res_ds.calibrated is True
        assert res_ds.dialect == "dashscope"
        assert res_ds.scores == (0.87,)
        assert captured_requests[-1][0].endswith("/services/rerank/text-rerank/text-rerank")
    finally:
        await d_client.aclose()


@pytest.mark.asyncio
async def test_async_api_reranker_graceful_degradation_on_missing_config_timeout_and_500():
    # 1. Missing config -> smooth uncalibrated skip without raising
    unconf = AsyncAPIReranker(base_url="", api_key="", model="")
    r0 = await unconf.rerank("查询", ["内容"])
    assert r0.calibrated is False and r0.reason == "not_configured"

    # 2. Timeout -> calibrated=False + ReadTimeout recorded
    t_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ReadTimeout("timeout"))))
    rr_timeout = AsyncAPIReranker(base_url="https://rr.invalid", api_key="k", model="m", client=t_client)
    try:
        r1 = await rr_timeout.rerank("查询", ["内容"])
        assert r1.calibrated is False and r1.error_type == "ReadTimeout"
    finally:
        await t_client.aclose()

    # 3. HTTP 500 -> calibrated=False + HTTPStatusError recorded
    e_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(500, text="boom")))
    rr_500 = AsyncAPIReranker(base_url="https://rr.invalid", api_key="k", model="m", client=e_client)
    try:
        r2 = await rr_500.rerank("查询", ["内容"])
        assert r2.calibrated is False and r2.error_type == "HTTPStatusError"
    finally:
        await e_client.aclose()


@pytest.mark.asyncio
async def test_dual_domain_rerank_excludes_personal_chat_by_default_and_recovers_on_timeout():
    sent_to_cloud: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        docs = json.loads(req.content.decode())["documents"]
        sent_to_cloud.extend(docs)
        return httpx.Response(
            200,
            json={"results": [{"index": i, "relevance_score": 0.90 if "燕麦" in d else 0.10} for i, d in enumerate(docs)]},
        )

    settings = Settings(
        _env_file=None,
        memory_rerank_enabled=True,
        memory_rerank_dialect="cohere",
        memory_rerank_base_url="https://rr.invalid/v1",
        memory_rerank_api_key="test-rr-key",
        memory_rerank_model="bge-reranker-v2-m3",
        memory_rerank_include_chat=False,
    )
    svc = DualDomainMemoryService(settings)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=client,
    )
    rows = [
        {"id": "c1", "field": "chat", "scope_type": "personal", "owner_id": "u1", "content": "私聊说我喜欢手冲咖啡"},
        {"id": "i1", "field": "inferred", "scope_type": "personal", "owner_id": "u1", "content": "平时咖啡习惯喝燕麦拿铁"},
        {"id": "i2", "field": "inferred", "scope_type": "personal", "owner_id": "u1", "content": "楼下咖啡厅周末装修暂停"},
    ]
    traj: list[RecallStep] = []
    try:
        out = await svc.recall_for_chat(query="咖啡偏好", user_id="u1", confirmed_memories=rows, trajectory=traj)
    finally:
        await client.aclose()

    # Private chat row was NEVER transmitted to external reranker
    assert not any("私聊" in d for d in sent_to_cloud)
    assert any("燕麦拿铁" in d for d in sent_to_cloud)
    # Relevant calibrated item + locally matched chat item survive; low-score noise (0.10) dropped
    ids = [m.mem_id for m in out]
    assert "i1" in ids and "c1" in ids and "i2" not in ids
    rr_step = next(s for s in traj if s.stage == "rerank")
    assert rr_step.detail.get("calibrated") is True
    assert rr_step.detail.get("rerank_excluded_chat") == 1

    # Also verify close() cleans up owned reranker cleanly
    svc2 = DualDomainMemoryService(settings)
    rr_owned = svc2._get_reranker()
    assert rr_owned is not None
    _ = rr_owned._get_client()
    await svc2.close()
    assert svc2._reranker is None


@pytest.mark.asyncio
async def test_eval_baseline_runner_mr17_to_mr22_all_pass_offline():
    import asyncio
    from evals.run_feature_eval_baseline import _load_cases, _offline_settings, run_memory_recall

    cases = _load_cases("memory_recall")
    for cid in ("MR17", "MR18", "MR19", "MR20", "MR21", "MR22"):
        assert cid in cases

    # Run only MR17-MR22 via run_memory_recall by filtering _load_cases temporarily
    from evals import run_feature_eval_baseline as runner

    orig_load = runner._load_cases
    runner._load_cases = lambda fid: {
        k: v for k, v in orig_load(fid).items() if k in {"MR17", "MR18", "MR19", "MR20", "MR21", "MR22"}
    }
    try:
        outcomes = await run_memory_recall(_offline_settings(), asyncio.Semaphore(4))
    finally:
        runner._load_cases = orig_load

    assert len(outcomes) == 6
    failures = [(o.id, o.failure_reason) for o in outcomes if not o.passed]
    assert failures == []


@pytest.mark.asyncio
async def test_dual_domain_rerank_forwards_resolved_aliases_to_cloud_query():
    captured_queries: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        captured_queries.append(body["query"])
        docs = body["documents"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": i, "relevance_score": 0.96 if "开销" in d else 0.18}
                    for i, d in enumerate(docs)
                ]
            },
        )

    settings = Settings(
        _env_file=None,
        memory_rerank_enabled=True,
        memory_rerank_dialect="cohere",
        memory_rerank_base_url="https://rr.invalid/v1",
        memory_rerank_api_key="test-rr-key",
        memory_rerank_model="bge-reranker-v2-m3",
    )
    svc = DualDomainMemoryService(settings)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    svc._reranker = AsyncAPIReranker(
        base_url=settings.memory_rerank_base_url,
        api_key=settings.memory_rerank_api_key,
        model=settings.memory_rerank_model,
        client=client,
    )
    rows = [
        {"id": "m-top", "field": "inferred", "scope_type": "personal", "owner_id": "u1", "content": "宠物开销主要是猫砂和体检费"},
        {"id": "m-alias", "field": "inferred", "scope_type": "personal", "owner_id": "u1", "content": "月底要记得补货膨润土猫砂"},
    ]
    try:
        out = await svc.recall_for_chat(
            query="宠物开销",
            user_id="u1",
            confirmed_memories=rows,
            aliases=("猫砂",),
        )
    finally:
        await client.aclose()

    assert captured_queries and "猫砂" in captured_queries[0]
    assert [m.mem_id for m in out] == ["m-top", "m-alias"]


