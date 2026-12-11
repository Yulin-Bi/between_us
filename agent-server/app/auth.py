"""Supabase Auth & PostgREST / RPC bridge (preserves RLS & privacy ledger)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException, Request

from app.config import Settings

logger = logging.getLogger(__name__)

_TRANSIENT_HTTP_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ReadError,
    httpx.WriteError,
    httpx.RemoteProtocolError,
    httpx.PoolTimeout,
)
_JWT_CACHE_TTL_SEC = 60.0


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


class SupabaseBridge:
    """Thin async client for Supabase Auth + PostgREST RPCs (user JWT and service_role)."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._base = settings.supabase_url.rstrip("/")
        self._http = http or self._build_client()
        self._owns_http = http is None
        self._jwt_cache: dict[str, tuple[float, AuthUser]] = {}

    @staticmethod
    def _build_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=12.0),
            limits=httpx.Limits(max_keepalive_connections=6, keepalive_expiry=10.0),
        )

    async def _reset_client(self) -> None:
        if not self._owns_http:
            return
        old = self._http
        self._http = self._build_client()
        try:
            await old.aclose()
        except Exception:
            pass

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                return await self._http.request(method, url, **kwargs)
            except _TRANSIENT_HTTP_ERRORS as exc:
                last_exc = exc
                logger.warning(
                    "Supabase HTTP transient error (%s %s, attempt %d/3): %s",
                    method,
                    url,
                    attempt + 1,
                    type(exc).__name__,
                )
                await self._reset_client()
                if attempt < 2:
                    await asyncio.sleep(0.25 * (attempt + 1))
        raise SupabaseRpcError(
            "UPSTREAM_NETWORK_ERROR",
            "连接 Supabase 网络波动，请稍后重试。",
            status_code=502,
        ) from last_exc

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def _require_config(self) -> None:
        if not self._settings.supabase_configured:
            raise SupabaseRpcError(
                "BACKEND_NOT_CONFIGURED",
                "agent-server 尚未配置 SUPABASE_URL / KEY。",
                status_code=503,
            )

    async def verify_jwt(self, access_token: str) -> AuthUser:
        """Verify user's Supabase JWT via GoTrue /auth/v1/user (with 60s short-lived cache)."""
        self._require_config()
        now = time.monotonic()
        cache_key = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        cached = self._jwt_cache.get(cache_key)
        if cached and cached[0] > now:
            return cached[1]

        resp = await self._request(
            "GET",
            f"{self._base}/auth/v1/user",
            headers={
                "apikey": self._settings.supabase_publishable_key,
                "Authorization": f"Bearer {access_token}",
            },
        )
        if resp.status_code != 200:
            self._jwt_cache.pop(cache_key, None)
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "登录已过期，请重新登录。"})
        data = resp.json()
        user_id = data.get("id")
        if not isinstance(user_id, str) or not user_id:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "无法识别用户身份。"})
        user = AuthUser(user_id=user_id, access_token=access_token, email=data.get("email"))
        if len(self._jwt_cache) > 128:
            self._jwt_cache = {k: v for k, v in self._jwt_cache.items() if v[0] > now}
        self._jwt_cache[cache_key] = (now + _JWT_CACHE_TTL_SEC, user)
        return user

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
