"""Unit tests for same-domain near-duplicate dedup, Chinese Mixed-Score budget packing, and multi-keyword snippets."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.agents import chat_context as ctx
from app.memory.dual_domain import RecalledMemory
from app.memory.packing import (
    best_multi_keyword_snippet,
    deduplicate_near_duplicates,
    pack_recalled_memories,
)
from app.memory.ranking import tokenize_zh_search


def test_dedup_strictly_buckets_by_domain_and_avoids_notion_false_collapse():
    items = [
        # Same domain true near-duplicate -> collapses to editable/higher-score representative
        RecalledMemory(mem_id="p1", domain="personal_inferred", content="周末喜欢去公园散步", score=0.80, can_draft=False),
        RecalledMemory(mem_id="p2", domain="personal_inferred", content="我平时周末喜欢去公园散步", score=0.78, can_draft=True),
        # Cross-domain identical text -> MUST NEVER be collapsed with personal!
        RecalledMemory(mem_id="s1", domain="shared_fact", content="周末喜欢去公园散步", score=0.79),
        # Unrelated Chinese notes that happen to share English word "Notion" -> MUST BOTH BE KEPT!
        RecalledMemory(mem_id="n1", domain="personal_inferred", content="平时用 Notion 管理工作项目任务清单", score=0.72),
        RecalledMemory(mem_id="n2", domain="personal_inferred", content="昨天在 Notion 上记录了买菜和做饭食谱", score=0.70),
        # Conflicting numbers -> MUST BOTH BE KEPT!
        RecalledMemory(mem_id="f1", domain="personal_inferred", content="钢琴课学费每月800元", score=0.85),
        RecalledMemory(mem_id="f2", domain="personal_inferred", content="钢琴课学费每月900元", score=0.82),
        # Conflicting negation polarity -> MUST BOTH BE KEPT!
        RecalledMemory(mem_id="g1", domain="personal_inferred", content="点菜时不吃香菜", score=0.84),
        RecalledMemory(mem_id="g2", domain="personal_inferred", content="点菜时喜欢吃香菜", score=0.81),
    ]
    kept, dropped = deduplicate_near_duplicates(items)
    kept_ids = [m.mem_id for m in kept]
    assert dropped == 1
    assert "p2" in kept_ids and "p1" not in kept_ids  # editable can_draft preferred
    assert "s1" in kept_ids  # shared_fact provenance preserved
    assert "n1" in kept_ids and "n2" in kept_ids  # zero Notion false-collapse bug
    assert "f1" in kept_ids and "f2" in kept_ids  # numeric conflict preserved
    assert "g1" in kept_ids and "g2" in kept_ids  # polarity conflict preserved


def test_dedup_uses_cosine_threshold_within_same_domain():
    items = [
        RecalledMemory(mem_id="a", domain="personal_inferred", content="点菜时不吃香菜", score=0.85),
        RecalledMemory(mem_id="b", domain="personal_inferred", content="吃饭别放香菜", score=0.90),
        RecalledMemory(mem_id="c", domain="shared_fact", content="吃饭别放香菜", score=0.88),
    ]
    vectors = {
        "a": [1.0, 0.0],
        "b": [0.99, 0.14],  # cosine = 0.99 >= 0.92
        "c": [0.99, 0.14],  # different domain -> must NOT collapse!
    }
    kept, dropped = deduplicate_near_duplicates(items, vectors=vectors, cosine_threshold=0.92)
    assert dropped == 1
    assert [m.mem_id for m in kept] == ["b", "c"]


def test_pack_recalled_memories_mixed_score_budget_and_order_restoration():
    now = datetime(2026, 6, 10, tzinfo=timezone.utc)
    q_tokens = tokenize_zh_search("周末露营清单和防晒")
    items = [
        # Very long lower-density entry (90 tokens) vs compact high-density entries (15 tokens each)
        RecalledMemory(
            mem_id="verbose",
            domain="personal_inferred",
            content="平时聊天记录：" + ("随便记一下各种日常流水和杂项说明。" * 8),
            score=0.72,
            updated_at=now - timedelta(days=40),
        ),
        RecalledMemory(
            mem_id="camp-1",
            domain="personal_inferred",
            content="周末露营清单必带帐篷和防晒霜",
            score=0.70,
            updated_at=now - timedelta(days=1),
        ),
        RecalledMemory(
            mem_id="camp-2",
            domain="personal_inferred",
            content="露营防晒偏好清爽型喷雾",
            score=0.68,
            updated_at=now - timedelta(days=2),
        ),
    ]
    # Tight budget (60 chars/tokens): cannot fit verbose + camp-1 + camp-2, picks high-value camp-1 + camp-2
    # without deleting a single Chinese word (zero English telegraphic compression).
    packed, detail = pack_recalled_memories(
        q_tokens,
        items,
        max_tokens=50,
        top_k=3,
        now=now,
        count_tokens=len,
    )
    assert [m.mem_id for m in packed] == ["camp-1", "camp-2"]
    assert packed[0].content == items[1].content
    assert packed[1].content == items[2].content
    assert detail["packed_tokens"] <= 50

    # Even if single #1 item exceeds budget, never returns empty when items is non-empty
    packed_one, _ = pack_recalled_memories(q_tokens, [items[0]], max_tokens=10, top_k=3, count_tokens=len)
    assert [m.mem_id for m in packed_one] == ["verbose"]


def test_best_multi_keyword_snippet_and_chat_context_upgrade():
    # Single keyword "膨润土" appears alone near start, while ALL 3 keywords cluster near pos 180
    text = (
        "开头提到过膨润土这个词，但后面聊了很多别的日常琐事。"
        + "中间夹杂着天气记录和工作日程安排。" * 8
        + "最终决定给猫咪囤膨润土猫砂并参加团购优惠活动。"
        + "结尾是一些无关的杂项备注。" * 5
    )
    snip = best_multi_keyword_snippet(text, ("猫砂", "膨润土", "团购"), 48)
    assert "猫砂" in snip and "膨润土" in snip and "团购" in snip
    assert all(piece in text for piece in snip.split("…"))

    # Upgraded chat_context._snippet picks the dense multi-keyword cluster AND preserves later correction!
    text_with_edit = (
        "先提到膨润土。"
        + "日常流水账记录。" * 18
        + "猫咪最适合膨润土猫砂团购装。"
        + "继续讨论运费和配送方式。" * 18
        + "更正：改成买豆腐混合猫砂。"
    )
    ctx_snip = ctx._snippet(text_with_edit, 76, ("猫砂", "膨润土", "团购"))
    assert "膨润土猫砂团购" in ctx_snip
    assert "更正：改成买豆腐混合猫砂。" in ctx_snip
    assert all(piece in text_with_edit for piece in ctx_snip.split("…"))


def test_dedup_never_merges_chat_memory_and_offline_inferred_portrait() -> None:
    chat_item = RecalledMemory(
        mem_id="mem-chat-run",
        domain="personal_inferred",
        content="每晚九点去河边夜跑",
        score=0.82,
        memory_type="chat",
        field_name="chat",
        can_draft=True,
    )
    inferred_item = RecalledMemory(
        mem_id="mem-inf-run",
        domain="personal_inferred",
        content="习惯每晚九点去河边夜跑",
        score=0.79,
        memory_type="inferred",
        field_name="inferred",
        can_draft=False,
    )
    kept, dropped = deduplicate_near_duplicates([chat_item, inferred_item])
    assert dropped == 0
    assert {m.mem_id for m in kept} == {"mem-chat-run", "mem-inf-run"}
