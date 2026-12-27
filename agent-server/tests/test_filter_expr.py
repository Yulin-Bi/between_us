"""Unit tests for Phase 3 safe FilterExpr AST, scope guards, SQL compilation, and bitemporal sentinels."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.memory.filter_expr import (
    FilterClause,
    FilterGroup,
    FilterLogic,
    FilterOp,
    SYSTEM_LIFECYCLE_FIELD,
    SYSTEM_T_EVENT_FIELD,
    SYSTEM_T_INVALID_FIELD,
    T_EVENT_UNKNOWN,
    T_INVALID_OPEN,
    and_merge,
    build_event_window_filter,
    compile_pg_filter,
    datetime_to_epoch_ms,
    evaluate_filter_expr,
    validate_filter_expr,
)


@pytest.mark.parametrize(
    "forbidden_field",
    [
        "scope",
        "scope_id",
        "scope_space",
        "scope_user",
        "scope_channel",
        "scope_custom",
        "owner_id",
        "relationship_id",
        "user_id",
        "user",
        "space",
        "tenant",
        "system_metadata.owner_id",
        "system_metadata.scope_id",
        "user_metadata.relationship_id",
        "metadata.tier",
        "metadata",
        "",
        "  tier ",
        "tier\n--",
    ],
)
def test_scope_and_invalid_fields_are_strictly_rejected(forbidden_field: str) -> None:
    clause = FilterClause(field=forbidden_field, op=FilterOp.EQ, value="x")
    with pytest.raises(ValueError):
        validate_filter_expr(clause)
    with pytest.raises(ValueError):
        compile_pg_filter(clause)


def test_and_merge_prevents_user_or_from_diluting_security_predicates() -> None:
    sys_lifecycle = FilterClause(SYSTEM_LIFECYCLE_FIELD, FilterOp.EQ, "active")
    sys_valid = FilterClause(SYSTEM_T_INVALID_FIELD, FilterOp.GT, 1_700_000_000_000)
    user_or = FilterGroup(
        FilterLogic.OR,
        [
            FilterClause("system_metadata.tier", FilterOp.EQ, "core"),
            FilterClause("system_metadata.tier", FilterOp.EQ, "semantic"),
        ],
    )
    merged = and_merge(user_or, [sys_lifecycle, sys_valid])
    assert isinstance(merged, FilterGroup)
    assert merged.logic is FilterLogic.AND
    assert len(merged.children) == 3
    assert merged.children[2] == user_or

    # A superseded core memory MUST be rejected even though it matches the user OR branch.
    superseded_core = {
        SYSTEM_LIFECYCLE_FIELD: "superseded",
        SYSTEM_T_INVALID_FIELD: T_INVALID_OPEN,
        "system_metadata.tier": "core",
    }
    assert evaluate_filter_expr(superseded_core, merged) is False

    # An active core memory with open validity passes.
    active_core = {
        SYSTEM_LIFECYCLE_FIELD: "active",
        SYSTEM_T_INVALID_FIELD: T_INVALID_OPEN,
        "system_metadata.tier": "core",
    }
    assert evaluate_filter_expr(active_core, merged) is True


def test_compile_pg_filter_is_strictly_parameterized_and_preserves_scalar_vs_array_semantics() -> None:
    malicious_value = "core'; DROP TABLE private.memory_units; --"
    expr = FilterGroup(
        FilterLogic.AND,
        [
            FilterClause("system_metadata.tier", FilterOp.EQ, malicious_value),
            FilterClause("system_metadata.importance_category", FilterOp.IN, ["identity", "rule"]),
            FilterClause("tags", FilterOp.CONTAINS, "travel"),
            FilterClause("system_metadata.t_event", FilterOp.GTE, 1_700_000_000_000),
            FilterGroup(
                FilterLogic.NOT,
                [FilterClause("system_metadata.lifecycle", FilterOp.EQ, "superseded")],
            ),
        ],
    )
    sql, params = compile_pg_filter(expr, metadata_col="v.metadata", param_prefix="flt")
    # Never interpolates raw values or field names into SQL text.
    assert "DROP TABLE" not in sql
    assert "system_metadata.tier" not in sql
    assert "travel" not in sql
    assert "1700000000000" not in sql
    assert malicious_value in params.values()
    assert "system_metadata.tier" in params.values()
    assert "v.metadata @> jsonb_build_object(" in sql
    assert "jsonb_typeof(v.metadata -> CAST(" in sql
    assert "= 'array'" in sql
    assert "= 'number'" in sql
    assert all(k.startswith("flt_") for k in params)

    # Reject unsafe column/prefix identifiers too.
    with pytest.raises(ValueError):
        compile_pg_filter(expr, metadata_col="v.metadata; drop table x")
    with pytest.raises(ValueError):
        compile_pg_filter(expr, param_prefix="flt;1")


def test_scalar_eq_in_never_matches_array_and_array_contains_never_matches_scalar() -> None:
    meta_array = {"tags": ["coffee", "travel"]}
    meta_scalar = {"tags": "coffee_travel"}
    meta_bool_vs_int = {"flag": True, "count": 1}

    assert evaluate_filter_expr(meta_array, FilterClause("tags", FilterOp.CONTAINS, "coffee")) is True
    assert evaluate_filter_expr(meta_array, FilterClause("tags", FilterOp.EQ, "coffee")) is False
    assert evaluate_filter_expr(meta_array, FilterClause("tags", FilterOp.IN, ["coffee"])) is False
    assert evaluate_filter_expr(meta_array, FilterClause("tags", FilterOp.NE, "coffee")) is True
    assert evaluate_filter_expr(meta_array, FilterClause("tags", FilterOp.NOT_IN, ["coffee"])) is True

    # Scalar MUST NOT degrade CONTAINS to substring or equality.
    assert evaluate_filter_expr(meta_scalar, FilterClause("tags", FilterOp.CONTAINS, "coffee")) is False
    assert evaluate_filter_expr(meta_scalar, FilterClause("tags", FilterOp.CONTAINS, "coffee_travel")) is False
    assert evaluate_filter_expr(meta_scalar, FilterClause("tags", FilterOp.EQ, "coffee_travel")) is True

    # JSON type strictness: bool True != int 1.
    assert evaluate_filter_expr(meta_bool_vs_int, FilterClause("flag", FilterOp.EQ, 1)) is False
    assert evaluate_filter_expr(meta_bool_vs_int, FilterClause("count", FilterOp.EQ, True)) is False
    assert evaluate_filter_expr(meta_bool_vs_int, FilterClause("flag", FilterOp.EQ, True)) is True
    assert evaluate_filter_expr(meta_bool_vs_int, FilterClause("count", FilterOp.EQ, 1)) is True


def test_bitemporal_sentinels_and_event_window_filter_always_allow_unknown_event_time() -> None:
    assert T_EVENT_UNKNOWN == 0
    assert T_INVALID_OPEN == 253402300799000

    start_ms = datetime_to_epoch_ms(datetime(2026, 5, 1, tzinfo=timezone.utc))
    end_ms = datetime_to_epoch_ms(datetime(2026, 6, 1, tzinfo=timezone.utc))
    assert start_ms is not None and end_ms is not None

    window_filter = build_event_window_filter(start_ms, end_ms)
    assert isinstance(window_filter, FilterGroup)
    assert window_filter.logic is FilterLogic.OR
    assert len(window_filter.children) == 2

    # In-window event passes.
    in_window = {SYSTEM_T_EVENT_FIELD: datetime_to_epoch_ms(datetime(2026, 5, 15, tzinfo=timezone.utc))}
    assert evaluate_filter_expr(in_window, window_filter) is True

    # Out-of-window explicit event is filtered out.
    out_of_window = {SYSTEM_T_EVENT_FIELD: datetime_to_epoch_ms(datetime(2025, 1, 10, tzinfo=timezone.utc))}
    assert evaluate_filter_expr(out_of_window, window_filter) is False

    # Undated memory (projected as T_EVENT_UNKNOWN = 0) MUST pass!
    undated = {SYSTEM_T_EVENT_FIELD: T_EVENT_UNKNOWN}
    assert evaluate_filter_expr(undated, window_filter) is True

    # Compiled SQL contains both numeric range comparisons and EQ 0 sentinel.
    sql, params = compile_pg_filter(window_filter, metadata_col="v.metadata", param_prefix="ev")
    assert " OR " in sql and " AND " in sql
    assert start_ms in params.values()
    assert end_ms in params.values()
    assert T_EVENT_UNKNOWN in params.values()

    # Invalid window bounds raise ValueError.
    with pytest.raises(ValueError):
        build_event_window_filter(end_ms, start_ms)
