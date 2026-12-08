"""Reproduces the real `asset_publish_adapters._SENSITIVE` false positive on `max_tokens`
and validates the proposed fix logic."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
JIUWENSWARM_ROOT = REPO_ROOT / "openjiuwen-competition" / "jiuwenswarm"

_SENSITIVE = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential|cookie)", re.I
)
_NON_SECRET_TOKEN_COUNT_KEY = re.compile(
    r"^(?:max|min|target|context|input|output|prompt|completion|budget)_?(?:[a-z_]*_)?tokens?$"
    r"|^tokens?_(?:limit|budget|count|window)$",
    re.I,
)


def is_sensitive_key_fixed(key: str) -> bool:
    return bool(_SENSITIVE.search(key)) and not bool(_NON_SECRET_TOKEN_COUNT_KEY.fullmatch(key))


def test_fixed_classifier_allows_llm_token_budgets_and_blocks_real_credentials() -> None:
    # Standard LLM numeric keys must NOT be flagged as credentials
    for safe_key in (
        "max_tokens",
        "max_output_tokens",
        "max_completion_tokens",
        "context_tokens",
        "budget_tokens",
        "token_limit",
    ):
        assert is_sensitive_key_fixed(safe_key) is False

    # Real secret / auth token keys MUST remain strictly flagged
    for secret_key in (
        "token",
        "access_token",
        "refresh_token",
        "api_token",
        "auth_token",
        "api_key",
        "client_secret",
        "authorization",
    ):
        assert is_sensitive_key_fixed(secret_key) is True


def test_reproduces_upstream_false_positive_when_jiuwenswarm_present() -> None:
    if not JIUWENSWARM_ROOT.is_dir():
        pytest.skip("Local jiuwenswarm checkout not present")
    if str(JIUWENSWARM_ROOT) not in sys.path:
        sys.path.insert(0, str(JIUWENSWARM_ROOT))
    from jiuwenswarm.server.runtime.marketplace.asset_publish_adapters import (
        PublishValidationError,
        _check_config,
    )

    sample_model_config = {
        "model": {
            "provider": "DeepSeek",
            "model_name": "deepseek-chat",
            "api_key": "${LLM_API_KEY}",
            "max_tokens": 1500,
        }
    }
    # Proves the real upstream bug reproduces deterministically today:
    with pytest.raises(PublishValidationError, match="Credential values must be placeholders"):
        _check_config(sample_model_config)
