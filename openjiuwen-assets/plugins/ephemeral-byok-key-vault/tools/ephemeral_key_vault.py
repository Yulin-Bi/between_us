"""Session-bound, split-knowledge ephemeral BYOK API key vault & dispatch guard.

Security model:
- Each issued ticket uses a fresh 256-bit AES-GCM wrapping key kept ONLY in RAM.
- The ciphertext lives solely in the caller's session/tab; neither a database backup
  nor the in-memory wrapping key map alone can recover a user's API key.
- Tickets are cryptographically bound via AEAD AAD to SHA-256(owner_id:session_id),
  so a stolen ticket cannot be replayed by another user or another login session.
- Outbound dispatch enforces an exact method/URL allowlist and strips error bodies
  on non-2xx provider responses so upstream gateways cannot echo key fragments.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_PATTERN = re.compile(rb"^[A-Za-z0-9][A-Za-z0-9_.-]{15,255}$")


class VaultError(RuntimeError):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


def derive_session_binding(owner_id: str, session_id: str) -> bytes:
    """Compute AEAD associated data binding a ticket to one authenticated session."""
    owner = owner_id.strip()
    session = session_id.strip()
    if not owner or not session:
        raise VaultError("INVALID_BINDING", "owner_id and session_id are required")
    return hashlib.sha256(f"{owner}:{session}".encode("utf-8")).digest()


@dataclass(repr=False)
class _TicketEntry:
    binding: bytes
    cipher: AESGCM
    deadline: float


class EphemeralTicketVault:
    """In-memory split-knowledge AEAD vault for short-lived BYOK API keys."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 8 * 3600,
        max_entries: int = 4096,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self._ttl = float(ttl_seconds)
        self._max_entries = int(max_entries)
        self._clock = clock
        self._wall_clock = wall_clock
        self._entries: dict[str, _TicketEntry] = {}

    def _sweep_expired(self) -> None:
        now = self._clock()
        expired = [ident for ident, entry in self._entries.items() if entry.deadline <= now]
        for ident in expired:
            self._entries.pop(ident, None)

    def issue(self, binding: bytes, raw_secret: bytes) -> dict[str, object]:
        """Wrap `raw_secret` under a fresh per-ticket AES-256-GCM key."""
        cleaned = raw_secret.strip()
        if not _KEY_PATTERN.fullmatch(cleaned):
            raise VaultError("KEY_FORMAT", "API key failed format check")
        self._sweep_expired()
        if len(self._entries) >= self._max_entries:
            raise VaultError("VAULT_FULL", "Too many active ephemeral key tickets")
        ident = secrets.token_hex(16)
        cipher = AESGCM(AESGCM.generate_key(bit_length=256))
        nonce = secrets.token_bytes(12)
        ciphertext = cipher.encrypt(nonce, cleaned, binding)
        self._entries[ident] = _TicketEntry(
            binding=binding,
            cipher=cipher,
            deadline=self._clock() + self._ttl,
        )
        encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return {
            "ticket": f"{ident}.{encoded}",
            "expires_at_ms": int((self._wall_clock() + self._ttl) * 1000),
        }

    def open(self, binding: bytes, ticket: str) -> bytes:
        """Decrypt the API key only when owner+session binding and TTL match."""
        ident, sep, payload = ticket.partition(".")
        if not sep or not ident:
            raise VaultError("KEY_EXPIRED")
        entry = self._entries.get(ident)
        if entry is None:
            raise VaultError("KEY_EXPIRED")
        if entry.deadline <= self._clock():
            self._entries.pop(ident, None)
            raise VaultError("KEY_EXPIRED")
        if not secrets.compare_digest(entry.binding, binding):
            raise VaultError("KEY_EXPIRED")
        try:
            raw = base64.b64decode(payload, altchars=b"-_", validate=True)
            if len(raw) < 28:
                raise VaultError("KEY_EXPIRED")
            return entry.cipher.decrypt(raw[:12], raw[12:], binding)
        except (InvalidTag, ValueError):
            raise VaultError("KEY_EXPIRED") from None

    def revoke(self, binding: bytes, ticket: str) -> bool:
        """Immediately erase the in-memory wrapping key for this ticket."""
        ident = ticket.partition(".")[0]
        entry = self._entries.get(ident)
        if entry is not None and secrets.compare_digest(entry.binding, binding):
            self._entries.pop(ident, None)
            return True
        return False

    @property
    def active_count(self) -> int:
        self._sweep_expired()
        return len(self._entries)


class DispatchPolicy:
    """Strict endpoint allowlist & error sanitizer for final-hop BYOK HTTP dispatch."""

    def __init__(self, allowed_endpoints: set[tuple[str, str]]) -> None:
        self._allowed = {
            (method.upper(), self._normalize_url(url)) for method, url in allowed_endpoints
        }

    @staticmethod
    def _normalize_url(url: str) -> str:
        parsed = urlsplit(url.strip())
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            raise VaultError("INVALID_ENDPOINT", "Endpoint must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password:
            raise VaultError("INVALID_ENDPOINT", "Endpoint URL must not embed credentials")
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"

    def validate_request(self, method: str, url: str) -> None:
        key = (method.upper(), self._normalize_url(url))
        if key not in self._allowed:
            raise VaultError("ENDPOINT_FORBIDDEN", f"Refused BYOK dispatch to {method.upper()} {url}")

    @staticmethod
    def sanitize_error_body(status_code: int) -> dict[str, object]:
        """Never forward raw upstream error text that may echo part of the Bearer key."""
        return {
            "status_code": status_code,
            "error": {"message": "Personal model request failed; upstream error redacted."},
        }
