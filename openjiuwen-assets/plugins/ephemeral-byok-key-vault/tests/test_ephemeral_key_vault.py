from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _load(rel_path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


vault_mod = _load("tools/ephemeral_key_vault.py", "ephemeral_key_vault")
rail_mod = _load("rails/credential_redaction_rail.py", "credential_redaction_rail")


def test_vault_isolates_owners_enforces_ttl_tamper_and_revocation() -> None:
    now = [1000.0]
    vault = vault_mod.EphemeralTicketVault(ttl_seconds=60.0, clock=lambda: now[0], wall_clock=lambda: now[0])
    alice_bind = vault_mod.derive_session_binding("user_alice", "sess_1")
    bob_bind = vault_mod.derive_session_binding("user_bob", "sess_1")
    secret = b"sk-test-byok-key-0123456789abcdef"

    issued = vault.issue(alice_bind, secret)
    ticket = issued["ticket"]
    assert isinstance(ticket, str)
    assert secret.decode() not in ticket
    assert vault.open(alice_bind, ticket) == secret

    # Cross-owner replay rejected
    with pytest.raises(vault_mod.VaultError, match="KEY_EXPIRED"):
        vault.open(bob_bind, ticket)

    # Tampered ciphertext rejected
    ident, payload = ticket.split(".", 1)
    tampered = f"{ident}.{'A' if payload[0] != 'A' else 'B'}{payload[1:]}"
    with pytest.raises(vault_mod.VaultError, match="KEY_EXPIRED"):
        vault.open(alice_bind, tampered)

    # Revocation by non-owner fails; owner revocation immediately destroys wrapping key
    assert vault.revoke(bob_bind, ticket) is False
    assert vault.revoke(alice_bind, ticket) is True
    with pytest.raises(vault_mod.VaultError, match="KEY_EXPIRED"):
        vault.open(alice_bind, ticket)

    # TTL expiration cleans up ticket
    issued2 = vault.issue(alice_bind, secret)
    now[0] += 61.0
    with pytest.raises(vault_mod.VaultError, match="KEY_EXPIRED"):
        vault.open(alice_bind, str(issued2["ticket"]))
    assert vault.active_count == 0


def test_dispatch_policy_allowlist_and_error_redaction() -> None:
    policy = vault_mod.DispatchPolicy({("POST", "https://api.deepseek.com/v1/chat/completions")})
    policy.validate_request("post", "https://api.deepseek.com/v1/chat/completions")

    with pytest.raises(vault_mod.VaultError, match="ENDPOINT_FORBIDDEN"):
        policy.validate_request("GET", "https://api.deepseek.com/v1/chat/completions")

    with pytest.raises(vault_mod.VaultError, match="ENDPOINT_FORBIDDEN"):
        policy.validate_request("POST", "https://evil.example.com/v1/chat/completions")

    sanitized = policy.sanitize_error_body(401)
    assert sanitized["status_code"] == 401
    assert "sk-" not in str(sanitized)


def test_credential_redaction_rail_scrubs_keys_headers_and_tickets() -> None:
    sample = (
        "Debug leak: sk-live-secret9876543210abcd and "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456 "
        "ticket=0123456789abcdef0123456789abcdef.ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    )
    report = rail_mod.redact_credentials(sample)
    assert report.redacted_count >= 3
    assert "sk-live-secret" not in report.clean_text
    assert "eyJhbGciOiJIUzI1NiJ9" not in report.clean_text
    assert "0123456789abcdef0123456789abcdef" not in report.clean_text

    rail = rail_mod.CredentialRedactionRail()
    response = SimpleNamespace(content="Here is sk-accidentally-echoed-key-1234567890")
    ctx = SimpleNamespace(inputs=SimpleNamespace(response=response))
    asyncio.run(rail.after_model_call(ctx))
    assert "sk-accidentally" not in response.content
    assert "[REDACTED_CREDENTIAL]" in response.content
    assert rail.total_redactions == 1
