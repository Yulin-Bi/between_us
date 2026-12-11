"""Bounded, read-only probes for the agent's required dependencies."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from app.auth import SupabaseBridge
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService

logger = logging.getLogger(__name__)
_PROBE_TIMEOUT_SECONDS = 2.0
_CACHE_SECONDS = 5.0


class Readiness:
    def __init__(
        self, settings: Settings, supabase: SupabaseBridge, memory: DualDomainMemoryService
    ) -> None:
        self._settings = settings
        self._supabase = supabase
        self._memory = memory
        self._lock = asyncio.Lock()
        self._expires_at = 0.0
        self._checks: dict[str, str] = {}

    @staticmethod
    async def _probe(check: Callable[[], Awaitable[bool]]) -> str:
        try:
            return "ok" if await asyncio.wait_for(check(), timeout=_PROBE_TIMEOUT_SECONDS) else "unavailable"
        except TimeoutError:
            return "timeout"
        except Exception as exc:
            return f"error:{type(exc).__name__}"

    async def check(self) -> dict[str, str]:
        async with self._lock:
            if time.monotonic() < self._expires_at:
                return self._checks

            results: dict[str, str] = {}
            probes: dict[str, Callable[[], Awaitable[bool]]] = {}
            if self._settings.supabase_configured:
                probes["supabase_auth"] = self._supabase.check_auth_ready
                probes["postgrest"] = self._supabase.check_postgrest_ready
            else:
                results.update(supabase_auth="not_configured", postgrest="not_configured")
            if self._settings.memory_vector_backend != "pgvector":
                results["pgvector"] = "disabled"
            elif not self._settings.pgvector_ready or not self._settings.llm_configured:
                results["pgvector"] = "not_configured"
            else:
                probes["pgvector"] = self._memory.check_pgvector_ready

            outcomes = await asyncio.gather(*(self._probe(probe) for probe in probes.values()))
            results.update(zip(probes, outcomes, strict=True))
            if results != self._checks:
                log = logger.info if all(status in {"ok", "disabled"} for status in results.values()) else logger.warning
                log("Agent readiness changed: %s", results)
            self._checks = results
            self._expires_at = time.monotonic() + _CACHE_SECONDS
            return results
