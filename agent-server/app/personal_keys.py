"""User-initiated DeepSeek calls only. The encrypted ticket lives in one tab.

A per-ticket wrapping key is held only in process memory. A ticket alone, a
database backup or the server key map alone cannot restore a user's API key.
"""
import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from uuid import UUID

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException, Request
from openai import AsyncOpenAI

BASE = "https://api.deepseek.com/v1"
MODEL = "deepseek-flash"
TTL = 8 * 3600
TICKETS_PER_ACCOUNT = 16
MAX_TICKETS = 4096


def binding(owner: str, verified_token: str) -> bytes:
    # Only after verify_jwt. Keep the binding across normal access-token refresh.
    try:
        payload = verified_token.split(".")[1]
        session = str(UUID(json.loads(base64.urlsafe_b64decode(payload + "==="))["session_id"]))
    except (IndexError, KeyError, ValueError, TypeError, AttributeError):
        session = verified_token
    return hashlib.sha256(f"{owner}:{session}".encode()).digest()


async def check_key(raw: bytes) -> None:
    if not re.fullmatch(rb"sk-[A-Za-z0-9_-]{16,192}", raw):
        raise HTTPException(400, "KEY_FORMAT")
    try:
        async with httpx.AsyncClient(timeout=7, trust_env=False, follow_redirects=False) as client:
            response = await client.get(BASE + "/models", headers={"Authorization": "Bearer " + raw.decode("ascii")})
            if response.status_code in (401, 403):
                raise HTTPException(400, "KEY_INVALID")
            if response.status_code != 200:
                raise HTTPException(503, "KEY_CHECK_UNAVAILABLE")
            if not any(row.get("id") == MODEL for row in response.json()["data"]):
                raise HTTPException(400, "MODEL_UNAVAILABLE")
    except (httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError):
        raise HTTPException(503, "KEY_CHECK_UNAVAILABLE") from None


async def read_secret(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0].lower() != "text/plain":
        raise HTTPException(415, "KEY_FORMAT")
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > 256:
            raise HTTPException(400, "KEY_FORMAT")
        data.extend(block)
    return bytes(data).strip()


@dataclass(repr=False)
class _Entry:
    owner: bytes
    account: bytes
    cipher: AESGCM
    deadline: float
    timer: asyncio.TimerHandle


class TicketStore:
    def __init__(self):
        self.entries: dict[str, _Entry] = {}
        self._recent: dict[bytes, OrderedDict[str, None]] = {}
        self.checking: set[bytes] = set()

    def _drop(self, ident: str) -> None:
        entry = self.entries.pop(ident, None)
        if entry is None:
            return
        entry.timer.cancel()
        recent = self._recent[entry.account]
        del recent[ident]
        if not recent:
            del self._recent[entry.account]

    async def issue(self, owner: bytes, raw: bytes, *, account_id: str) -> dict:
        if owner in self.checking or len(self.checking) >= 8:
            raise HTTPException(429, "KEY_CHECK_BUSY")
        self.checking.add(owner)
        try:
            await check_key(raw)
        finally:
            self.checking.remove(owner)
        # No await between the capacity check and insertion. Session binding
        # controls key use, while the account budget spans all its sessions.
        account = hashlib.sha256(account_id.encode()).digest()
        recent = self._recent.get(account)
        replace = recent is not None and len(recent) >= TICKETS_PER_ACCOUNT
        if len(self.entries) >= MAX_TICKETS and not replace:
            raise HTTPException(503, "KEY_CAPACITY_FULL")
        ident = secrets.token_hex(16)
        cipher = AESGCM(AESGCM.generate_key(bit_length=256))
        nonce = secrets.token_bytes(12)
        data = cipher.encrypt(nonce, raw, owner)
        if replace and recent is not None:
            self._drop(next(iter(recent)))
        timer = asyncio.get_running_loop().call_later(TTL, self._drop, ident)
        self.entries[ident] = _Entry(owner, account, cipher, time.monotonic() + TTL, timer)
        self._recent.setdefault(account, OrderedDict())[ident] = None
        return {"ticket": ident + "." + base64.urlsafe_b64encode(nonce + data).decode(),
                "expiresAt": int((time.time() + TTL) * 1000)}

    def revoke(self, owner: bytes, ticket: str):
        ident = ticket.partition(".")[0]
        entry = self.entries.get(ident)
        if entry and entry.owner == owner:
            self._drop(ident)

    def open(self, owner: bytes, ticket: str) -> bytes:
        ident, _, payload = ticket.partition(".")
        entry = self.entries.get(ident)
        if entry and entry.deadline > time.monotonic() and entry.owner == owner:
            try:
                raw = base64.b64decode(payload, altchars=b"-_", validate=True)
                secret = entry.cipher.decrypt(raw[:12], raw[12:], owner)
                self._recent[entry.account].move_to_end(ident)
                return secret
            except (InvalidTag, ValueError):
                pass
        raise HTTPException(409, "KEY_EXPIRED")


@dataclass(repr=False)
class PersonalModel:
    store: TicketStore
    owner: bytes
    ticket: str

    def check(self):
        self.store.open(self.owner, self.ticket)

    def client(self, timeout=None):
        # Never give a personal credential to the SDK config, pooled client,
        # trace callbacks, logs, tools or worker. Authenticate at final dispatch.
        return AsyncOpenAI(
            base_url=BASE, api_key="personal-ticket", max_retries=0,
            timeout=timeout or 90,
            http_client=httpx.AsyncClient(
                transport=_PersonalTransport(self), trust_env=False, follow_redirects=False,
            ),
        )


class _PersonalTransport(httpx.AsyncHTTPTransport):
    def __init__(self, model: PersonalModel):
        super().__init__(trust_env=False)
        self.model = model

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or request.url != httpx.URL(BASE + "/chat/completions"):
            raise RuntimeError("Unexpected personal model endpoint")
        raw = self.model.store.open(self.model.owner, self.model.ticket)
        request.headers["Authorization"] = "Bearer " + raw.decode("ascii")
        try:
            response = await super().handle_async_request(request)
        finally:
            request.headers.pop("Authorization", None)
        if not response.is_success:
            # Provider errors can echo a credential fragment.
            await response.aclose()
            return httpx.Response(response.status_code, json={"error": {"message": "Personal model unavailable"}})
        return response
