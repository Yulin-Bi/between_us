"""Structured safe filter AST, bitemporal sentinels, and parameterized PostgreSQL JSONB compiler.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/type_def/filter.py
- jiuwen_memory/common/type_def/memory_filter.py
- jiuwen_memory/common/type_def/retrieval_filter.py
- jiuwen_memory/common/type_def/memory.py
- jiuwen_memory/storage/_pg.py:compile_pg_filter

Security invariants for 知间:
- Scope/isolation axes (`scope_id`, `scope_space`, `scope_user`, `owner_id`, `relationship_id`, etc.)
  are NEVER allowed inside `FilterExpr`; attempting to pass any scope field immediately raises `ValueError`.
- `and_merge(user_expr, sys_clauses)` always wraps system predicates and user expressions in an outer
  `AND` group without flattening `user_expr`, preventing user `OR` clauses from diluting lifecycle,
  validity, or time-window predicates.
- `compile_pg_filter` produces strictly parameterized SQLAlchemy bind placeholders (`:flt_0`, ...),
  never interpolating field names or literal values into SQL, and strictly preserves scalar vs array
  semantics (`EQ`/`IN` match scalars only; `CONTAINS` matches JSON arrays only).
- `build_event_window_filter` emits `OR(AND(GTE start_ms, LT end_ms), EQ T_EVENT_UNKNOWN)` so
  memories without an explicit `event_at` (projected as `T_EVENT_UNKNOWN = 0`) are never dropped.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

# Bitemporal index sentinels aligned with openJiuwen/agent-memory @ 69f6442.
# Unknown event time (`event_at IS NULL`) projects to `0` so event-window pushdown can
# explicitly allow undated memories via `OR(window, EQ T_EVENT_UNKNOWN)`.
T_EVENT_UNKNOWN: int = 0

# Open-ended validity (`valid_until IS NULL`) projects to 9999-12-31T23:59:59Z in epoch ms
# (strictly < 2^53 so JSON/IEEE-754 double round-trips with zero precision loss).
T_INVALID_OPEN: int = 253402300799000

SYSTEM_T_EVENT_FIELD: str = "system_metadata.t_event"
SYSTEM_T_INVALID_FIELD: str = "system_metadata.t_invalid"
SYSTEM_TIER_FIELD: str = "system_metadata.tier"
SYSTEM_IMPORTANCE_CATEGORY_FIELD: str = "system_metadata.importance_category"
SYSTEM_LIFECYCLE_FIELD: str = "system_metadata.lifecycle"

# Isolation/scope axes travel via dedicated verified arguments and MUST NEVER enter FilterExpr.
FORBIDDEN_SCOPE_FIELDS: frozenset[str] = frozenset(
    {
        "scope",
        "scope_id",
        "scope_space",
        "scope_user",
        "scope_channel",
        "scope_org",
        "scope_agent",
        "scope_session",
        "tenant",
        "org",
        "space",
        "user",
        "user_id",
        "owner_id",
        "relationship_id",
        "agent",
        "session",
    }
)

_SAFE_COLUMN_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?$")
_SAFE_PREFIX_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class FilterOp(str, Enum):
    """Comparison operators supported by FilterClause."""

    EQ = "eq"
    NE = "ne"
    IN = "in"
    NOT_IN = "not_in"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    CONTAINS = "contains"


class FilterLogic(str, Enum):
    """Boolean combinators supported by FilterGroup."""

    AND = "and"
    OR = "or"
    NOT = "not"


@dataclass(frozen=True)
class FilterClause:
    """Leaf predicate comparing `field` against `value` with `op`."""

    field: str
    op: FilterOp = FilterOp.EQ
    value: Any = None


@dataclass(frozen=True)
class FilterGroup:
    """Boolean logic node combining one or more child FilterExpr nodes."""

    logic: FilterLogic
    children: list[FilterExpr] = field(default_factory=list)


FilterExpr = FilterClause | FilterGroup

_SET_OPS: frozenset[FilterOp] = frozenset({FilterOp.IN, FilterOp.NOT_IN})
_RANGE_OPS: frozenset[FilterOp] = frozenset(
    {FilterOp.GT, FilterOp.GTE, FilterOp.LT, FilterOp.LTE}
)
_CMP_SQL: dict[FilterOp, str] = {
    FilterOp.GT: ">",
    FilterOp.GTE: ">=",
    FilterOp.LT: "<",
    FilterOp.LTE: "<=",
}


def datetime_to_epoch_ms(value: datetime | str | int | float | None) -> int | None:
    """Convert an aware/naive UTC datetime or ISO-8601 string to integer UTC epoch milliseconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value)) if math.isfinite(value) else None
    dt: datetime | None = None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return int(round(dt.timestamp() * 1000))


def _scalar_kind(value: Any) -> str | None:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, str):
        return "str"
    if isinstance(value, int):
        return "number"
    if isinstance(value, float) and math.isfinite(value):
        return "number"
    return None


def _check_field_name(name: Any) -> str:
    if not isinstance(name, str) or not name or name != name.strip():
        raise ValueError("Filter field name must be a non-empty trimmed string")
    if _CONTROL_CHAR_RE.search(name):
        raise ValueError(f"Filter field name contains control characters: {name!r}")
    if len(name) > 128:
        raise ValueError(f"Filter field name exceeds max length: {name!r}")
    lowered = name.lower()
    if lowered == "metadata" or lowered.startswith("metadata."):
        raise ValueError(
            "Direct 'metadata' namespace is forbidden; use explicit metadata key names"
        )
    if lowered in ("system_metadata.", "user_metadata."):
        raise ValueError(f"Filter metadata field must include a key: {name!r}")
    segments = lowered.split(".")
    if any(not seg for seg in segments):
        raise ValueError(f"Malformed dotted filter field: {name!r}")
    if (
        lowered in FORBIDDEN_SCOPE_FIELDS
        or lowered.startswith("scope_")
        or any(seg in FORBIDDEN_SCOPE_FIELDS or seg.startswith("scope_") for seg in segments)
    ):
        raise ValueError(f"Scope field is forbidden inside FilterExpr: {name!r}")
    return name


def _normalize_clause_value(op: FilterOp, value: Any) -> Any:
    if op in _SET_OPS:
        if not isinstance(value, (list, tuple)) or not value:
            raise ValueError(f"{op.value} requires a non-empty list/tuple of scalars")
        items = list(value)
        kinds = {_scalar_kind(item) for item in items}
        if None in kinds:
            raise ValueError(f"{op.value} contains a non-scalar or non-finite item")
        if len(kinds) != 1:
            raise ValueError(f"{op.value} elements must share the same scalar type")
        return items
    if op in _RANGE_OPS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{op.value} requires a finite numeric value")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{op.value} requires a finite numeric value")
        return value
    if _scalar_kind(value) is None:
        raise ValueError(f"{op.value} requires a JSON-serializable scalar value")
    return value


def normalize_filter_expr(expr: FilterExpr | None) -> FilterExpr | None:
    """Validate and return a normalized copy of `expr` (or `None`)."""
    if expr is None:
        return None
    if isinstance(expr, FilterClause):
        field_name = _check_field_name(expr.field)
        if not isinstance(expr.op, FilterOp):
            raise ValueError(f"Unknown filter operator: {expr.op!r}")
        value = _normalize_clause_value(expr.op, expr.value)
        return FilterClause(field=field_name, op=expr.op, value=value)
    if isinstance(expr, FilterGroup):
        if not isinstance(expr.logic, FilterLogic):
            raise ValueError(f"Unknown filter logic: {expr.logic!r}")
        raw_children = list(expr.children)
        if expr.logic is FilterLogic.NOT:
            if len(raw_children) != 1:
                raise ValueError("NOT filter group must contain exactly one child")
        elif not raw_children:
            raise ValueError(f"{expr.logic.value.upper()} filter group must not be empty")
        children: list[FilterExpr] = []
        for child in raw_children:
            if not isinstance(child, (FilterClause, FilterGroup)):
                raise ValueError(f"Invalid FilterGroup child type: {type(child).__name__}")
            norm_child = normalize_filter_expr(child)
            assert norm_child is not None
            children.append(norm_child)
        return FilterGroup(logic=expr.logic, children=children)
    raise ValueError(f"Unsupported FilterExpr type: {type(expr).__name__}")


def validate_filter_expr(expr: FilterExpr | None) -> None:
    """Recursively validate a FilterExpr, raising `ValueError` on any violation."""
    normalize_filter_expr(expr)


def and_merge(
    user_expr: FilterExpr | None,
    sys_clauses: Sequence[FilterExpr],
) -> FilterExpr | None:
    """Combine system predicates with an optional user expression under an outer `AND`.

    Never flattens `user_expr` or any child `OR` subtree so user predicates cannot
    dilute security, lifecycle, validity, or time-window constraints.
    """
    parts: list[FilterExpr] = []
    for clause in sys_clauses:
        norm = normalize_filter_expr(clause)
        if norm is not None:
            parts.append(norm)
    if user_expr is not None:
        norm_user = normalize_filter_expr(user_expr)
        if norm_user is not None:
            parts.append(norm_user)
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return FilterGroup(logic=FilterLogic.AND, children=parts)


def iter_clauses(expr: FilterExpr | None) -> Iterator[FilterClause]:
    """Yield every leaf FilterClause in depth-first order."""
    if expr is None:
        return
    if isinstance(expr, FilterClause):
        yield expr
    elif isinstance(expr, FilterGroup):
        for child in expr.children:
            yield from iter_clauses(child)


def build_event_window_filter(
    start_ms: int | None,
    end_ms: int | None,
    *,
    field: str = SYSTEM_T_EVENT_FIELD,
) -> FilterExpr | None:
    """Build `OR(AND(GTE start_ms, LT end_ms), EQ T_EVENT_UNKNOWN)` for safe event-window pushdown.

    Memories with unknown event time (`event_at IS NULL`, projected as `T_EVENT_UNKNOWN = 0`)
    always satisfy the `EQ T_EVENT_UNKNOWN` branch so historical dateless memories suffer zero
    recall drop.
    """
    if start_ms is None and end_ms is None:
        return None
    _check_field_name(field)
    bounds: list[FilterExpr] = []
    if start_ms is not None:
        if isinstance(start_ms, bool) or not isinstance(start_ms, (int, float)) or not math.isfinite(start_ms):
            raise ValueError(f"Invalid start_ms: {start_ms!r}")
        bounds.append(FilterClause(field=field, op=FilterOp.GTE, value=int(start_ms)))
    if end_ms is not None:
        if isinstance(end_ms, bool) or not isinstance(end_ms, (int, float)) or not math.isfinite(end_ms):
            raise ValueError(f"Invalid end_ms: {end_ms!r}")
        bounds.append(FilterClause(field=field, op=FilterOp.LT, value=int(end_ms)))
    if start_ms is not None and end_ms is not None and int(end_ms) <= int(start_ms):
        raise ValueError(f"Event window end_ms ({end_ms}) must exceed start_ms ({start_ms})")

    window_expr: FilterExpr = (
        bounds[0] if len(bounds) == 1 else FilterGroup(logic=FilterLogic.AND, children=bounds)
    )
    unknown_expr = FilterClause(field=field, op=FilterOp.EQ, value=T_EVENT_UNKNOWN)
    return FilterGroup(logic=FilterLogic.OR, children=[window_expr, unknown_expr])


def _pg_typed_value(value: Any) -> tuple[str, Any]:
    if isinstance(value, bool):
        return "boolean", value
    if isinstance(value, str):
        return "text", value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return "numeric", value
    raise ValueError(f"Unsupported PostgreSQL filter literal: {value!r}")


def compile_pg_filter(
    expr: FilterExpr | None,
    *,
    metadata_col: str = "metadata",
    param_prefix: str = "flt",
) -> tuple[str, dict[str, Any]]:
    """Compile a validated FilterExpr into strictly parameterized PostgreSQL JSONB SQL.

    Returns `(sql_fragment, params_dict)` using named SQLAlchemy bind parameters
    (`:{param_prefix}_0`, ...). Returns `("", {})` when `expr is None`.
    """
    if not _SAFE_COLUMN_RE.fullmatch(metadata_col):
        raise ValueError(f"Invalid metadata column identifier: {metadata_col!r}")
    if not _SAFE_PREFIX_RE.fullmatch(param_prefix):
        raise ValueError(f"Invalid bind parameter prefix: {param_prefix!r}")
    normalized = normalize_filter_expr(expr)
    if normalized is None:
        return "", {}

    params: dict[str, Any] = {}
    counter = 0

    def bind(val: Any) -> str:
        nonlocal counter
        name = f"{param_prefix}_{counter}"
        counter += 1
        params[name] = val
        return f":{name}"

    def scalar_clause(key: str, val: Any) -> str:
        pg_type, typed_val = _pg_typed_value(val)
        p_key = bind(key)
        p_val = bind(typed_val)
        # jsonb @> jsonb_build_object(key, to_jsonb(scalar)) matches scalars only (never arrays)
        # and directly accelerates under GIN (metadata jsonb_path_ops).
        return (
            f"{metadata_col} @> jsonb_build_object("
            f"CAST({p_key} AS text), to_jsonb(CAST({p_val} AS {pg_type})))"
        )

    def array_contains_clause(key: str, val: Any) -> str:
        pg_type, typed_val = _pg_typed_value(val)
        p_key_type = bind(key)
        p_key_val = bind(key)
        p_val = bind(typed_val)
        return (
            f"(jsonb_typeof({metadata_col} -> CAST({p_key_type} AS text)) = 'array' AND "
            f"{metadata_col} @> jsonb_build_object("
            f"CAST({p_key_val} AS text), jsonb_build_array(to_jsonb(CAST({p_val} AS {pg_type})))))"
        )

    def emit(node: FilterExpr) -> str:
        if isinstance(node, FilterClause):
            key = node.field
            op = node.op
            val = node.value
            if op is FilterOp.EQ:
                return f"(COALESCE({scalar_clause(key, val)}, FALSE))"
            if op is FilterOp.NE:
                return f"(NOT COALESCE({scalar_clause(key, val)}, FALSE))"
            if op is FilterOp.CONTAINS:
                return f"(COALESCE({array_contains_clause(key, val)}, FALSE))"
            if op in (FilterOp.IN, FilterOp.NOT_IN):
                parts = [scalar_clause(key, item) for item in val]
                combined = f"({' OR '.join(parts)})"
                if op is FilterOp.NOT_IN:
                    return f"(NOT COALESCE({combined}, FALSE))"
                return f"(COALESCE({combined}, FALSE))"
            if op in _CMP_SQL:
                sql_op = _CMP_SQL[op]
                p_key_type = bind(key)
                p_key_val = bind(key)
                p_val = bind(val)
                return (
                    f"(CASE WHEN jsonb_typeof({metadata_col} -> CAST({p_key_type} AS text)) = 'number' "
                    f"THEN ({metadata_col} ->> CAST({p_key_val} AS text))::numeric {sql_op} CAST({p_val} AS numeric) "
                    f"ELSE FALSE END)"
                )
            raise ValueError(f"Unsupported filter operator: {op!r}")

        if node.logic is FilterLogic.AND:
            return f"({' AND '.join(emit(child) for child in node.children)})"
        if node.logic is FilterLogic.OR:
            return f"({' OR '.join(emit(child) for child in node.children)})"
        if node.logic is FilterLogic.NOT:
            return f"(NOT COALESCE({emit(node.children[0])}, FALSE))"
        raise ValueError(f"Unsupported filter logic: {node.logic!r}")

    return emit(normalized), params


def _scalar_equals(actual: Any, target: Any) -> bool:
    """Strict JSON-compatible scalar equality (never treats bool True/False as int 1/0)."""
    if isinstance(actual, bool) != isinstance(target, bool):
        return False
    return bool(actual == target)


def _lookup_metadata_field(metadata: Mapping[str, Any], key: str) -> Any:
    if key in metadata:
        return metadata[key]
    if "." in key:
        head, tail = key.split(".", 1)
        nested = metadata.get(head)
        if isinstance(nested, Mapping) and tail in nested:
            return nested[tail]
    return None


def _eval_clause(metadata: Mapping[str, Any], clause: FilterClause) -> bool:
    actual = _lookup_metadata_field(metadata, clause.field)
    op, target = clause.op, clause.value

    if isinstance(actual, (list, tuple, set)):
        if op is FilterOp.CONTAINS:
            return any(_scalar_equals(elem, target) for elem in actual)
        if op in (FilterOp.EQ, FilterOp.IN):
            return False
        if op in (FilterOp.NE, FilterOp.NOT_IN):
            return True
        return False

    if actual is None:
        return op in (FilterOp.NE, FilterOp.NOT_IN)

    if op is FilterOp.EQ:
        return _scalar_equals(actual, target)
    if op is FilterOp.NE:
        return not _scalar_equals(actual, target)
    if op is FilterOp.IN:
        return any(_scalar_equals(actual, item) for item in target)
    if op is FilterOp.NOT_IN:
        return not any(_scalar_equals(actual, item) for item in target)
    if op is FilterOp.CONTAINS:
        return False
    if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual):
        return False
    if op is FilterOp.GT:
        return actual > target
    if op is FilterOp.GTE:
        return actual >= target
    if op is FilterOp.LT:
        return actual < target
    if op is FilterOp.LTE:
        return actual <= target
    return False


def evaluate_filter_expr(metadata: Mapping[str, Any], expr: FilterExpr | None) -> bool:
    """In-memory evaluator matching PostgreSQL JSONB semantics of `compile_pg_filter`."""
    normalized = normalize_filter_expr(expr)
    if normalized is None:
        return True

    def _walk(node: FilterExpr) -> bool:
        if isinstance(node, FilterClause):
            return _eval_clause(metadata, node)
        if node.logic is FilterLogic.AND:
            return all(_walk(child) for child in node.children)
        if node.logic is FilterLogic.OR:
            return any(_walk(child) for child in node.children)
        if node.logic is FilterLogic.NOT:
            return not _walk(node.children[0])
        raise ValueError(f"Unsupported filter logic: {node.logic!r}")

    return _walk(normalized)
