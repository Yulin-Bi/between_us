"""Validates the `_is_sensitive_entry` fix for `asset_publish_adapters.py` (PR #11940)."""

from __future__ import annotations

import re

_SENSITIVE = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential|cookie)", re.I
)
_NON_SECRET_TOKEN_COUNT_KEY = re.compile(
    r"^(?:max|min|target|context|input|output|prompt|completion|budget|total|num|cached|avg)"
    r"(?:_(?:input|output|prompt|completion|context|total|cached|reasoning|thinking))?_tokens?$"
    r"|^tokens?_(?:limit|budget|count|window|per_request)$",
    re.I,
)
_NUMERIC_VALUE_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")


def is_sensitive_entry_fixed(key: str, value) -> bool:
    if not _SENSITIVE.search(key):
        return False
    normalized = key.lstrip("-").replace("-", "_")
    is_numeric = (
        not isinstance(value, bool)
        and (
            isinstance(value, (int, float))
            or (isinstance(value, str) and bool(_NUMERIC_VALUE_RE.fullmatch(value.strip())))
        )
    )
    if _NON_SECRET_TOKEN_COUNT_KEY.fullmatch(normalized) and is_numeric:
        return False
    return True


def test_fixed_classifier_allows_numeric_token_budgets_and_blocks_credentials() -> None:
    for key, val in (
        ("max_tokens", 1500),
        ("max_tokens", "1500"),
        ("--max-tokens", "1500"),
        ("max_output_tokens", 2048),
        ("max_completion_tokens", 4096),
        ("context_tokens", 32000),
        ("budget_tokens", 1024),
        ("total_tokens", 8192),
        ("token_limit", 4096),
    ):
        assert is_sensitive_entry_fixed(key, val) is False

    for key, val in (
        ("token", 12345),
        ("access_token", "privatevalue"),
        ("api_token", "privatevalue"),
        ("refresh_token", 99999),
        ("token_limit", "sk-live-secret123"),
        ("max_tokens", "Bearer secret"),
        ("max_tokens", True),
        ("--max-tokens", "sk-live-secret123"),
        ("--api-token", "literal-secret"),
        ("api_key", "sk-123"),
        ("client_secret", "abc"),
    ):
        assert is_sensitive_entry_fixed(key, val) is True
