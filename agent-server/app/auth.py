"""Supabase Auth & PostgREST / RPC bridge (preserves RLS & privacy ledger)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException, Request

from app.config import Settings
from app.traffic_metrics import auth_checks

logger = logging.getLogger(__name__)

_BEFORE_SEND_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)
_RETRYABLE_TRANSPORT_ERRORS = (
    *_BEFORE_SEND_ERRORS,
    httpx.ReadError,
    httpx.ReadTimeout,
    httpx.WriteError,
    httpx.WriteTimeout,
    httpx.RemoteProtocolError,
    httpx.CloseError,
)
_TRANSIENT_STATUS_CODES = {408, 502, 503, 504}
_HTTP_ATTEMPTS = 3
# These RPCs perform read-only SQL even though PostgREST receives them as POST.
_READ_ONLY_RPCS = {
    "get_my_ace_playbook",
    "vector_ledger_page",
    "worker_due",
    "memory_worker_due",
    "list_cross_source_candidates",
    "list_mango_care_candidates",
    "verify_relationship_membership",
    "personal_portraits",
    "personal_memory_state",
    "chat_recall_ledger",
    "space_directory",
    "chat_memory_access",
}
_JWT_CACHE_TTL_SEC = 60.0
_JWT_CACHE_MAX_ENTRIES = 128


def _verified_token_expiry(token: str) -> float | None:
    """Use exp only to shorten the cache lifetime after GoTrue accepts the JWT."""
    try:
        _, payload, _ = token.split(".")
        value = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"]
        if type(value) in (float, int) and math.isfinite(value):
            return float(value)
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    return None


class SupabaseRpcError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    access_token: str
    email: str | None = None


@dataclass(slots=True)
class _Verification:
    task: asyncio.Task[tuple[AuthUser, float | None]]
    waiters: int = 0
    revoked: bool = False


class SupabaseBridge:
    """Thin async client for Supabase Auth + PostgREST RPCs (user JWT and service_role)."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._base = settings.supabase_url.rstrip("/")
        self._http = http or self._build_client()
        self._owns_http = http is None
        self._pending: dict[str, _Verification] = {}
        self._jwt_cache: dict[str, tuple[float, float, str]] = {}

    @staticmethod
    def _build_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=12.0),
            limits=httpx.Limits(max_keepalive_connections=6, keepalive_expiry=10.0),
        )

    async def _request(
        self, method: str, url: str, *, read_only_rpc: bool = False, **kwargs: Any
    ) -> httpx.Response:
        replay_safe = method in {"GET", "HEAD"} or read_only_rpc
        for attempt in range(1, _HTTP_ATTEMPTS + 1):
            cause: httpx.TransportError | None = None
            try:
                response = await self._http.request(method, url, **kwargs)
            except _RETRYABLE_TRANSPORT_ERRORS as exc:
                cause = exc
                retry_allowed = replay_safe or isinstance(exc, _BEFORE_SEND_ERRORS)
                failure = type(exc).__name__
            else:
                if response.status_code not in _TRANSIENT_STATUS_CODES:
                    return response
                retry_allowed = replay_safe
                failure = f"HTTP {response.status_code}"

            logger.warning(
                "Supabase request failed (%s, attempt %d/%d, replay allowed=%s): %s",
                method, attempt, _HTTP_ATTEMPTS, retry_allowed, failure,
            )
            if not retry_allowed:
                raise SupabaseRpcError(
                    "UPSTREAM_WRITE_UNCERTAIN", "请求结果待确认，请刷新后核对。", status_code=502,
                ) from cause
            if attempt == _HTTP_ATTEMPTS:
                raise SupabaseRpcError(
                    "UPSTREAM_NETWORK_ERROR", "连接 Supabase 网络波动，请稍后重试。", status_code=502,
                ) from cause
            await asyncio.sleep(0.25 * attempt)

        raise AssertionError("HTTP attempts must be positive")

    async def close(self) -> None:
        tasks = [item.task for item in self._pending.values()]
        self._pending.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._owns_http:
            await self._http.aclose()

    def _require_config(self) -> None:
        if not self._settings.supabase_configured:
            raise SupabaseRpcError(
                "BACKEND_NOT_CONFIGURED",
                "agent-server 尚未配置 SUPABASE_URL / KEY。",
                status_code=503,
            )

    async def check_auth_ready(self) -> bool:
        response = await self._http.get(
            f"{self._base}/auth/v1/health",
            headers={"apikey": self._settings.supabase_publishable_key},
        )
        return response.is_success

    async def check_postgrest_ready(self) -> bool:
        key = self._settings.supabase_service_role_key
        # Check the same authenticated table read the deletion worker relies on.
        response = await self._http.head(
            f"{self._base}/rest/v1/deletion_requests",
            params={"select": "user_id", "limit": "1"},
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
        )
        return response.is_success

    async def verify_jwt(self, access_token: str, *, fresh: bool = False) -> AuthUser:
        """Verify with GoTrue. Admin-backed actions bypass the identity cache."""
        self._require_config()
        now = time.monotonic()
        cache_key = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        cached = self._jwt_cache.get(cache_key)
        if cached and not fresh and cached[0] > now and cached[1] > time.time():
            return AuthUser(user_id=cached[2], access_token=access_token)
        self._jwt_cache.pop(cache_key, None)

        if fresh:
            # Never trust or join an ordinary check for a privileged operation.
            try:
                user, _ = await self._verify_remote(access_token)
                return user
            except HTTPException:
                # A slower ordinary response must not resurrect a revoked token.
                self._jwt_cache.pop(cache_key, None)
                if active := self._pending.get(cache_key):
                    active.revoked = True
                raise

        # Look up and register in one event-loop turn. No global lock between users.
        flight = self._pending.get(cache_key)
        if flight is None:
            flight = _Verification(asyncio.create_task(self._verify_remote(access_token)))
            self._pending[cache_key] = flight
        flight.waiters += 1
        try:
            user, expiry = await asyncio.shield(flight.task)
            if flight.revoked:
                raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "登录已过期，请重新登录。"})
            if expiry is not None:
                remaining = expiry - time.time()
                if remaining <= 0:
                    self._jwt_cache.pop(cache_key, None)
                    raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "登录已过期，请重新登录。"})
                if cache_key not in self._jwt_cache:
                    if len(self._jwt_cache) >= _JWT_CACHE_MAX_ENTRIES:
                        self._jwt_cache.pop(next(iter(self._jwt_cache)))
                    self._jwt_cache[cache_key] = (now + min(remaining, _JWT_CACHE_TTL_SEC), expiry, user.user_id)
            return user
        finally:
            flight.waiters -= 1
            if not flight.waiters:
                self._pending.pop(cache_key, None)
                if not flight.task.done():
                    flight.task.cancel()
                    await asyncio.gather(flight.task, return_exceptions=True)
                elif not flight.task.cancelled():
                    flight.task.exception()  # Last waiter may have been cancelled at completion.

    async def _verify_remote(self, access_token: str) -> tuple[AuthUser, float | None]:
        with auth_checks.measure():
            resp = await self._request(
                "GET",
                f"{self._base}/auth/v1/user",
                headers={
                    "apikey": self._settings.supabase_publishable_key,
                    "Authorization": f"Bearer {access_token}",
                },
            )
        if resp.status_code >= 500:
            raise SupabaseRpcError("UPSTREAM_NETWORK_ERROR", "认证服务暂时不可用，请稍后重试。", 502)
        if resp.status_code != 200:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "登录已过期，请重新登录。"})
        data = resp.json()
        user_id = data.get("id")
        if not isinstance(user_id, str) or not user_id:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "无法识别用户身份。"})
        expiry = _verified_token_expiry(access_token)
        if expiry is not None and expiry <= time.time():
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "登录已过期，请重新登录。"})
        return AuthUser(user_id=user_id, access_token=access_token, email=data.get("email")), expiry

    async def rpc_as_user(
        self, access_token: str, fn_name: str, params: dict[str, Any]
    ) -> Any:
        self._require_config()
        return await self._rpc(
            fn_name,
            params,
            apikey=self._settings.supabase_publishable_key,
            bearer=access_token,
        )

    async def rpc_as_admin(self, fn_name: str, params: dict[str, Any]) -> Any:
        self._require_config()
        return await self._rpc(
            fn_name,
            params,
            apikey=self._settings.supabase_service_role_key,
            bearer=self._settings.supabase_service_role_key,
        )

    async def select_as_user(
        self,
        access_token: str,
        table: str,
        params: dict[str, str],
    ) -> list[dict[str, Any]]:
        """Read user-authorized rows via PostgREST with RLS enforced by the user's JWT."""
        self._require_config()
        resp = await self._request(
            "GET",
            f"{self._base}/rest/v1/{table}",
            params=params,
            headers={
                "apikey": self._settings.supabase_publishable_key,
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
        )
        if resp.status_code >= 400:
            raise SupabaseRpcError(
                "DB_READ_FAILED",
                f"读取 {table} 失败 ({resp.status_code})",
                status_code=502,
            )
        payload = resp.json()
        return payload if isinstance(payload, list) else []

    async def select_as_admin(
        self,
        table: str,
        params: dict[str, str],
    ) -> list[dict[str, Any]]:
        """Read rows via PostgREST using service_role (for background maintenance workers)."""
        self._require_config()
        resp = await self._request(
            "GET",
            f"{self._base}/rest/v1/{table}",
            params=params,
            headers={
                "apikey": self._settings.supabase_service_role_key,
                "Authorization": f"Bearer {self._settings.supabase_service_role_key}",
                "Accept": "application/json",
            },
        )
        if resp.status_code >= 400:
            raise SupabaseRpcError(
                "DB_READ_FAILED",
                f"管理读取 {table} 失败 ({resp.status_code})",
                status_code=502,
            )
        payload = resp.json()
        return payload if isinstance(payload, list) else []

    async def anonymize_auth_user(self, user_id: str) -> None:
        """Anonymize & ban an expired deletion account via GoTrue Admin API (preserves shared FKs)."""
        self._require_config()
        resp = await self._request(
            "PUT",
            f"{self._base}/auth/v1/admin/users/{user_id}",
            json={
                "email": f"deleted-{user_id}@anonymized.invalid",
                "password": secrets.token_urlsafe(32),
                "ban_duration": "876000h",
            },
            headers={
                "apikey": self._settings.supabase_service_role_key,
                "Authorization": f"Bearer {self._settings.supabase_service_role_key}",
                "Content-Type": "application/json",
            },
        )
        if resp.status_code >= 400:
            raise SupabaseRpcError(
                "AUTH_ADMIN_FAILED",
                f"匿名化注销账号失败 ({resp.status_code})",
                status_code=502,
            )

    async def _rpc(
        self,
        fn_name: str,
        params: dict[str, Any],
        *,
        apikey: str,
        bearer: str,
    ) -> Any:
        resp = await self._request(
            "POST",
            f"{self._base}/rest/v1/rpc/{fn_name}",
            read_only_rpc=fn_name in _READ_ONLY_RPCS,
            json=params,
            headers={
                "apikey": apikey,
                "Authorization": f"Bearer {bearer}",
                "Content-Type": "application/json",
            },
        )
        if resp.status_code >= 400:
            detail_msg = ""
            try:
                err_json = resp.json()
                detail_msg = str(err_json.get("message") or err_json.get("error") or resp.text)
            except Exception:
                detail_msg = resp.text
            code = "CONFLICT"
            status = 409
            friendly_msg = detail_msg or f"RPC {fn_name} failed"
            for known, http_status, zh_msg in (
                ("RATE_LIMITED", 429, "请求过于频繁或今日额度已用完"),
                ("FORBIDDEN", 403, "没有访问权限"),
                ("SPACE_FULL", 409, "空间已有两名成员"),
                ("PEER_REQUIRED", 409, "邀请对方加入后，就可以发送意愿卡。"),
                ("INVITE_INVALID", 409, "邀请无效"),
                ("INVITE_EXPIRED_OR_USED", 409, "邀请已过期、撤销或使用"),
                ("ALREADY_MEMBER", 409, "你已经在此空间"),
                ("NO_RECORDS", 409, "还没有可分析的记录，先写下一条吧。"),
                ("REQUEST_MISMATCH", 409, "请求内容已变化，请重新发送"),
                ("STALE_CONTEXT", 409, "状态已变化，请刷新后重试"),
                ("FEEDBACK_NOT_FOUND", 404, "未找到你对该建议的正式反馈记录"),
                ("NOT_FOUND", 404, "记录不存在或已被删除"),
            ):
                if known in detail_msg:
                    code = known
                    status = http_status
                    friendly_msg = zh_msg
                    break
            raise SupabaseRpcError(code, friendly_msg, status_code=status)
        if not resp.content:
            return None
        return resp.json()


def extract_bearer_token(request: Request) -> str:
    auth_header = request.headers.get("authorization", "")
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(
            status_code=401,
            detail={"code": "UNAUTHORIZED", "message": "缺少登录凭证。"},
        )
    token = auth_header[7:].strip()
    if not token:
        raise HTTPException(
            status_code=401,
            detail={"code": "UNAUTHORIZED", "message": "缺少登录凭证。"},
        )
    return token
