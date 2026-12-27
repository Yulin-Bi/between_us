"""Two-lane fair concurrency queue and cross-chunk safe streaming gate."""

from __future__ import annotations

import asyncio
from collections import deque
import re
from time import monotonic
from typing import Any, AsyncIterator, Callable, Iterable

from openjiuwen.core.foundation.tool import Tool, ToolCard

DEFAULT_PROGRESS_CHECK_SECONDS = 12.0

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_INTERNAL_FIELDS = (
    "authorization_snapshot",
    "memory_snapshot",
    "source_revisions",
    "service_role",
    "p_token",
)
_INTERNAL_META_RE = re.compile("|".join(_INTERNAL_FIELDS), re.IGNORECASE)
_PARTIAL_IDENTIFIER = re.compile(
    r"(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{0,11}|"
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){0,2}[0-9a-f]{0,4}|[0-9a-f]{1,8}|"
    + "|".join(item[:i] for item in _INTERNAL_FIELDS for i in range(1, len(item)))
    + r")\Z",
    re.IGNORECASE,
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class QueueBusyError(Exception):
    """Raised when no execution slot or queue position is available."""


def split_stream_fragment(text: str) -> tuple[str, str]:
    """Split a chunk into safe-to-emit prefix and at most 35 trailing chars that might form an identifier."""
    if not text:
        return "", ""
    match = _PARTIAL_IDENTIFIER.search(text, max(0, len(text) - 35))
    if not match:
        return text, ""
    return text[: match.start()], text[match.start() :]


class DualLaneFairQueue:
    """Alternating FIFO admission controller separating platform traffic from personal/BYOK traffic."""

    def __init__(
        self,
        *,
        concurrency_limit: int = 8,
        lane_queue_limit: int = 16,
        wait_seconds: float = 2.0,
        chat_wait_seconds: float = 21.0,
        progress_check_seconds: float = DEFAULT_PROGRESS_CHECK_SECONDS,
        platform_burst_limit: int = 8,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if concurrency_limit < 1:
            raise ValueError("concurrency_limit must be >= 1")
        if lane_queue_limit < 0:
            raise ValueError("lane_queue_limit must be >= 0")
        self._limit = concurrency_limit
        self._queue_limit = lane_queue_limit
        self._wait_seconds = max(0.0, float(wait_seconds))
        self._chat_wait = max(0.0, float(chat_wait_seconds))
        self._progress_check = max(0.01, float(progress_check_seconds))
        self._burst = min(max(0, platform_burst_limit), concurrency_limit, lane_queue_limit)
        waves = (self._queue_limit + self._burst + self._limit - 1) // self._limit
        self._wave_seconds = self._chat_wait / max(1, waves)
        self._clock = clock
        self._fast_releases: deque[float] = deque(maxlen=self._limit)
        self._lanes: tuple[deque[asyncio.Future[None]], deque[asyncio.Future[None]]] = (
            deque(),
            deque(),
        )
        self._next = 0
        self._lane_admissions = [0, 0]
        self._reserved = 0
        self._active = 0
        self._admitted = 0
        self._rejected = 0
        self._timed_out = 0
        self._burst_queued = 0
        self._peak_active = 0
        self._peak_waiting = 0

    @property
    def busy(self) -> bool:
        return self._active + self._reserved >= self._limit

    def _can_burst(self) -> bool:
        return (
            self._burst > 0
            and len(self._lanes[0]) < self._queue_limit + self._burst
            and not self._lanes[1]
            and len(self._fast_releases) == self._limit
            and self._clock() - self._fast_releases[0] <= self._wave_seconds
        )

    def _wake(self) -> None:
        for lane in (self._next, 1 - self._next):
            while self._lanes[lane]:
                waiter = self._lanes[lane].popleft()
                if not waiter.done():
                    self._reserved += 1
                    self._next = 1 - lane
                    waiter.set_result(None)
                    return

    async def acquire(
        self,
        *,
        chat: bool = False,
        personal: bool = False,
    ) -> Callable[..., None]:
        """Acquire a concurrency slot and return an idempotent release callback."""
        if self.busy:
            index = int(personal)
            lane = self._lanes[index]
            wait = self._chat_wait if chat else self._wait_seconds
            overflow = len(lane) >= self._queue_limit
            if wait == 0 or (overflow and (personal or not chat or not self._can_burst())):
                self._rejected += 1
                raise QueueBusyError("服务当前排队已满，请稍后再试。")
            if overflow:
                self._burst_queued += 1
            waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            before = self._lane_admissions[index]
            lane.append(waiter)
            received = False
            self._peak_waiting = max(
                self._peak_waiting, len(self._lanes[0]) + len(self._lanes[1])
            )
            try:
                async with asyncio.timeout(wait):
                    if chat and wait > self._progress_check:
                        await asyncio.wait((waiter,), timeout=self._progress_check)
                        if not waiter.done() and self._lane_admissions[index] == before:
                            raise TimeoutError
                    await waiter
                received = True
            except TimeoutError as exc:
                self._timed_out += 1
                self._rejected += 1
                raise QueueBusyError("排队等待超时，当前队列暂无空位。") from exc
            finally:
                if waiter in lane:
                    lane.remove(waiter)
                elif not waiter.cancelled():
                    self._reserved -= 1
                    if not received:
                        self._wake()

        self._active += 1
        self._lane_admissions[int(personal)] += 1
        self._admitted += 1
        self._peak_active = max(self._peak_active, self._active)
        started = self._clock()
        released = False

        def release(*, committed: bool = False) -> None:
            nonlocal released
            if not released:
                released = True
                if chat and not personal and self._burst:
                    now = self._clock()
                    if committed and now - started <= self._wave_seconds:
                        self._fast_releases.append(now)
                    else:
                        self._fast_releases.clear()
                self._active -= 1
                self._wake()

        return release

    def snapshot(self) -> dict[str, int | float]:
        """Return live utilization and fairness statistics."""
        return {
            "limit": self._limit,
            "lane_limit": self._queue_limit,
            "queue_limit": 2 * self._queue_limit + self._burst,
            "active": self._active,
            "reserved": self._reserved,
            "platform_waiting": len(self._lanes[0]),
            "personal_waiting": len(self._lanes[1]),
            "platform_admitted": self._lane_admissions[0],
            "personal_admitted": self._lane_admissions[1],
            "admitted": self._admitted,
            "rejected": self._rejected,
            "timed_out": self._timed_out,
            "burst_queued": self._burst_queued,
            "peak_active": self._peak_active,
            "peak_waiting": self._peak_waiting,
        }


class SafeStreamGate:
    """Buffers ambiguous tail prefixes across chunks and emits an atomic reset on leaks."""

    fallback_message = "刚才这段回复触发了安全检查，已自动撤回并改为安全提示。"

    def __init__(
        self,
        *,
        forbidden_terms: tuple[str, ...] = (),
        fallback_message: str | None = None,
    ) -> None:
        self.forbidden_terms = forbidden_terms
        self.fallback_message = fallback_message or SafeStreamGate.fallback_message
        self._pending = ""
        self._accumulated = ""
        self._buffered_mode = False
        self._emitted_any = False
        self.violations: list[str] = []

    def _detect_violations(self, text: str) -> list[str]:
        found: list[str] = []
        if _CONTROL_CHAR_RE.search(text):
            found.append("CONTROL_CHARS")
        if _UUID_RE.search(text):
            found.append("UUID_LEAK")
        if _INTERNAL_META_RE.search(text):
            found.append("INTERNAL_METADATA_LEAK")
        lowered = text.casefold()
        for term in self.forbidden_terms:
            clean = term.strip()
            if len(clean) >= 2 and clean.casefold() in lowered:
                found.append("FORBIDDEN_TERM")
                break
        return found

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        """Process one incoming stream chunk and return safe SSE-style events."""
        if not chunk:
            return []
        self._accumulated += chunk
        if self._buffered_mode:
            return []

        combined = self._pending + chunk
        issues = self._detect_violations(self._accumulated)
        if issues:
            self.violations.extend(i for i in issues if i not in self.violations)
            self._buffered_mode = True
            self._pending = ""
            events: list[dict[str, Any]] = []
            if self._emitted_any:
                events.append({"event": "reset", "reason": issues[0]})
            events.append({"event": "mode_switch", "mode": "buffered"})
            return events

        safe_head, holdback = split_stream_fragment(combined)
        self._pending = holdback
        if not safe_head:
            return []
        self._emitted_any = True
        return [{"event": "delta", "text": safe_head}]

    def finish(self) -> list[dict[str, Any]]:
        """Flush any held tail or emit buffered fallback after stream completion."""
        if self._buffered_mode:
            return [{"event": "final", "mode": "buffered", "text": self.fallback_message}]

        issues = self._detect_violations(self._accumulated)
        if issues:
            self.violations.extend(i for i in issues if i not in self.violations)
            self._buffered_mode = True
            self._pending = ""
            events: list[dict[str, Any]] = []
            if self._emitted_any:
                events.append({"event": "reset", "reason": issues[0]})
            events.append({"event": "final", "mode": "buffered", "text": self.fallback_message})
            return events

        events = []
        if self._pending:
            events.append({"event": "delta", "text": self._pending})
            self._pending = ""
        events.append({"event": "done", "mode": "stream"})
        return events


def sanitize_stream_chunks(
    chunks: Iterable[str],
    *,
    forbidden_terms: Iterable[str] = (),
    fallback_message: str | None = None,
) -> dict[str, Any]:
    """Run chunks through SafeStreamGate and return structured events and final mode."""
    gate = SafeStreamGate(
        forbidden_terms=tuple(t for t in forbidden_terms if isinstance(t, str) and t.strip()),
        fallback_message=fallback_message or SafeStreamGate.fallback_message,
    )
    events: list[dict[str, Any]] = []
    for piece in chunks:
        if isinstance(piece, str):
            events.extend(gate.feed(piece))
    events.extend(gate.finish())
    final_text = (
        gate.fallback_message
        if gate._buffered_mode
        else "".join(e["text"] for e in events if e.get("event") == "delta")
    )
    return {
        "mode": "buffered" if gate._buffered_mode else "stream",
        "reset_triggered": any(e.get("event") == "reset" for e in events),
        "violations": gate.violations,
        "final_text": final_text,
        "events": events,
    }


class StreamQueueControlTool(Tool):
    """openJiuwen Tool for streaming boundary checks, safe reset filtering, and fair-queue simulation."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="stream_queue_control",
                name="stream_queue_control",
                description=(
                    "检查流式输出分片边界、拦截跨分片拼接出的 UUID 或内部字段并在命中时切换缓冲模式，"
                    "也支持模拟平台与自带 Key 双通道公平排队容量。"
                ),
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["check_chunk_boundary", "sanitize_stream", "simulate_queue"],
                            "description": (
                                "要执行的动作：check_chunk_boundary(检查单段末尾是否需暂留)、"
                                "sanitize_stream(对一组流式分片做安全闸门过滤)、"
                                "simulate_queue(模拟平台与个人双通道公平排队)。"
                            ),
                        },
                        "text": {
                            "type": "string",
                            "description": "check_chunk_boundary 时传入当前输出片段。",
                        },
                        "chunks": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "sanitize_stream 时传入按顺序到达的流式文本分片。",
                        },
                        "forbidden_terms": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "可选的额外敏感词列表。",
                        },
                        "concurrency_limit": {
                            "type": "integer",
                            "description": "simulate_queue 时的最大并发槽位数，默认 2。",
                        },
                        "lane_queue_limit": {
                            "type": "integer",
                            "description": "simulate_queue 时每条通道的排队上限，默认 4。",
                        },
                        "platform_requests": {
                            "type": "integer",
                            "description": "simulate_queue 时的平台通道请求数，默认 4。",
                        },
                        "personal_requests": {
                            "type": "integer",
                            "description": "simulate_queue 时的自带 Key 通道请求数，默认 2。",
                        },
                    },
                    "required": ["action"],
                },
            )
        )

    async def _run_simulation(self, inputs: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(32, int(inputs.get("concurrency_limit", 2))))
        lane_limit = max(0, min(64, int(inputs.get("lane_queue_limit", 4))))
        plat_n = max(0, min(32, int(inputs.get("platform_requests", 4))))
        pers_n = max(0, min(32, int(inputs.get("personal_requests", 2))))

        queue = DualLaneFairQueue(
            concurrency_limit=limit,
            lane_queue_limit=lane_limit,
            wait_seconds=1.0,
            chat_wait_seconds=1.0,
            progress_check_seconds=0.5,
            platform_burst_limit=0,
        )
        admission_order: list[str] = []

        async def worker(label: str, personal: bool) -> bool:
            try:
                release = await queue.acquire(chat=True, personal=personal)
            except QueueBusyError:
                return False
            try:
                admission_order.append(label)
                await asyncio.sleep(0.01)
                return True
            finally:
                release(committed=True)

        tasks = [
            asyncio.create_task(worker(f"platform-{i + 1}", False)) for i in range(plat_n)
        ] + [
            asyncio.create_task(worker(f"personal-{i + 1}", True)) for i in range(pers_n)
        ]
        results = await asyncio.gather(*tasks)
        return {
            "success": True,
            "completed": sum(1 for ok in results if ok),
            "rejected": sum(1 for ok in results if not ok),
            "admission_order": admission_order,
            "stats": queue.snapshot(),
        }

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        if not isinstance(inputs, dict):
            return {"success": False, "error": "输入参数必须是 JSON 对象。"}
        action = inputs.get("action")
        if not isinstance(action, str) or not action.strip():
            return {
                "success": False,
                "error": "请指定 action（check_chunk_boundary / sanitize_stream / simulate_queue）。",
            }
        try:
            if action == "check_chunk_boundary":
                text = inputs.get("text")
                if not isinstance(text, str):
                    return {"success": False, "error": "text 必须是字符串。"}
                safe_head, holdback = split_stream_fragment(text)
                return {
                    "success": True,
                    "safe_to_emit": safe_head,
                    "held_back": holdback,
                    "has_holdback": bool(holdback),
                }

            if action == "sanitize_stream":
                raw_chunks = inputs.get("chunks")
                if not isinstance(raw_chunks, list):
                    return {"success": False, "error": "chunks 必须是字符串数组。"}
                forbidden = inputs.get("forbidden_terms")
                terms = forbidden if isinstance(forbidden, list) else []
                outcome = sanitize_stream_chunks(raw_chunks, forbidden_terms=terms)
                return {"success": True, **outcome}

            if action == "simulate_queue":
                return await self._run_simulation(inputs)

            return {"success": False, "error": f"不支持的 action: {action}"}
        except Exception as exc:
            return {"success": False, "error": f"执行失败: {exc}"}

    async def stream(self, inputs: dict[str, Any], **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield await self.invoke(inputs, **kwargs)
