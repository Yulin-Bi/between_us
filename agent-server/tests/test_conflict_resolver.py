"""Unit tests for conservative conflict classification chain (Phase 2 Task 3.1)."""

from __future__ import annotations

from datetime import datetime, timezone

from app.memory.conflict_resolver import (
    MAX_CONFLICT_REASON_CHARS,
    USER_AUTHORED_CAUTION,
    classify_conflict,
)

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def test_temporal_correction_on_explicit_change_or_newer_attribute_shift():
    prev = {
        "id": "m1",
        "content": "我习惯每天早上七点去公园慢跑",
        "updated_at": "2026-11-01T08:00:00Z",
    }
    cand = {
        "content": "现在改成晚上八点去室内健身房慢跑了",
        "evidence": [{"table": "personal_items", "id": "s1", "quote": "现在改成晚上八点去室内健身房慢跑"}],
    }
    res = classify_conflict(cand, prev, "2026-12-20T10:00:00Z", prev["updated_at"], now=NOW)
    assert res.allow_candidate is True
    assert res.conflict_kind == "temporal_correction"
    assert res.recommended_action == "review_replace"
    assert res.user_authored_caution is False
    assert 4 <= len(res.conflict_reason) <= MAX_CONFLICT_REASON_CHARS


def test_temporal_correction_on_newer_timestamp_with_polarity_flip():
    prev = {
        "id": "m1",
        "content": "我平时喝咖啡习惯每天三杯",
        "updated_at": "2026-10-01T08:00:00Z",
    }
    cand = {"content": "我平时喝咖啡习惯每天两杯"}
    res = classify_conflict(cand, prev, "2026-12-10T08:00:00Z", prev["updated_at"], now=NOW)
    assert res.allow_candidate is True
    assert res.conflict_kind == "temporal_correction"
    assert res.recommended_action == "review_replace"


def test_stale_older_statement_is_blocked_from_overwriting_newer_memory():
    prev = {
        "id": "m1",
        "content": "现在改成晚上八点去室内健身房慢跑了",
        "updated_at": "2026-12-20T10:00:00Z",
    }
    cand = {"content": "我习惯早上七点去公园慢跑"}
    res = classify_conflict(cand, prev, "2026-11-01T08:00:00Z", prev["updated_at"], now=NOW)
    assert res.allow_candidate is False
    assert res.recommended_action == "block_stale"
    assert "早于" in res.conflict_reason


def test_both_valid_different_scope_for_disjoint_contexts():
    cases = [
        ("工作日习惯喝黑咖啡提神", "周末更喜欢喝燕麦拿铁放松"),
        ("夏天平时喜欢喝冰美式", "冬天更喜欢喝热红茶暖胃"),
        ("在家喜欢安静看书听轻音乐", "在办公室习惯戴降噪耳机专注工作"),
        ("独处时喜欢自己慢慢散步", "和朋友聚会时喜欢一起去爬山"),
    ]
    for prev_text, cand_text in cases:
        res = classify_conflict(
            {"content": cand_text},
            {"content": prev_text},
            "2026-12-20T08:00:00Z",
            "2026-12-01T08:00:00Z",
            now=NOW,
        )
        assert res.allow_candidate is True
        assert res.conflict_kind == "both_valid_different_scope", (prev_text, cand_text)
        assert res.recommended_action == "review_keep_both"


def test_explicit_override_beats_different_scope_and_stays_temporal_correction():
    prev = {"content": "以前工作日早上习惯在公司喝黑咖啡"}
    cand = {"content": "现在改为周末在家也不再喝咖啡，彻底戒掉咖啡了"}
    res = classify_conflict(cand, prev, "2026-12-20T08:00:00Z", "2026-11-01T08:00:00Z", now=NOW)
    assert res.allow_candidate is True
    assert res.conflict_kind == "temporal_correction"


def test_complementary_refinement_without_contradiction():
    prev = {"content": "我平时喜欢在河边公园慢跑"}
    cand = {"content": "我平时喜欢在河边公园慢跑，跑完后还会听十分钟播客并拉伸放松"}
    res = classify_conflict(cand, prev, None, None, now=NOW)
    assert res.allow_candidate is True
    assert res.conflict_kind == "complementary"
    assert res.recommended_action == "review_keep_both"


def test_factual_conflict_fallback_never_misclassifies_contradictions_as_complementary():
    prev = {"content": "我平时喝咖啡偏爱深度烘焙美式"}
    cand = {"content": "我平时喝咖啡偏爱浅度烘焙手冲单品"}
    res = classify_conflict(cand, prev, None, None, now=NOW)
    assert res.allow_candidate is True
    assert res.conflict_kind == "factual_conflict"
    assert res.recommended_action == "review_replace"


def test_user_authored_flag_appends_caution_within_200_chars():
    prev = {
        "id": "m-edited",
        "content": "我平时喜欢清淡少油的饮食",
        "user_authored": True,
        "updated_at": "2026-11-01T08:00:00Z",
    }
    cand = {"content": "最近改为喜欢吃微辣口味的川菜"}
    res = classify_conflict(cand, prev, "2026-12-20T08:00:00Z", prev["updated_at"], now=NOW)
    assert res.allow_candidate is True
    assert res.user_authored_caution is True
    assert USER_AUTHORED_CAUTION in res.conflict_reason
    assert len(res.conflict_reason) <= MAX_CONFLICT_REASON_CHARS
    assert "\n" not in res.conflict_reason and "\x00" not in res.conflict_reason
