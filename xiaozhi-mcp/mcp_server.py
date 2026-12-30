"""Lightweight MCP JSON-RPC 2.0 server bridging 知间 (Between Us) to xiaozhi.me MCP Endpoint.

Connects outbound to `wss://api.xiaozhi.me/mcp/?token=...` with automatic exponential-backoff
reconnect and ping/pong keepalive (or runs in `--stdio` mode for local testing).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import websockets
from dotenv import load_dotenv

from zhijian_tools import TOOL_DEFINITIONS, ZhijianMCPToolset

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("zhijian.mcp")

SERVER_INFO = {"name": "zhijian-memory-mcp", "version": "1.2.0"}
SUPPORTED_PROTOCOL_VERSION = "2024-11-05"


def _mask_endpoint(url: str) -> str:
    if "token=" not in url:
        return url
    prefix, _ = url.split("token=", 1)
    return f"{prefix}token=<REDACTED>"


class MCPDispatcher:
    """Handles standard MCP JSON-RPC 2.0 requests (initialize, tools/list, tools/call, ping)."""

    def __init__(self, toolset: ZhijianMCPToolset) -> None:
        self._toolset = toolset

    async def handle_message(self, raw: str) -> str | None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            return json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                },
                ensure_ascii=False,
            )

        if not isinstance(msg, dict):
            return None

        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # JSON-RPC notifications have no "id" and expect no reply.
        if msg_id is None:
            if method == "notifications/initialized":
                logger.info("MCP session initialized by xiaozhi.me")
            elif method:
                logger.debug("Ignoring MCP notification: %s", method)
            return None

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSION)
                result: dict[str, Any] = {
                    "protocolVersion": req_ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": SERVER_INFO,
                }
                return _ok_response(msg_id, result)

            if method == "ping":
                return _ok_response(msg_id, {})

            if method == "tools/list":
                logger.info("Serving tools/list (%d Zhijian tools)", len(TOOL_DEFINITIONS))
                return _ok_response(msg_id, {"tools": TOOL_DEFINITIONS})

            if method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments")
                if isinstance(tool_args, str):
                    try:
                        tool_args = json.loads(tool_args)
                    except json.JSONDecodeError:
                        tool_args = {}
                logger.info("Executing tools/call: %s", tool_name)
                try:
                    text = await self._toolset.call_tool(
                        tool_name,
                        tool_args if isinstance(tool_args, dict) else {},
                    )
                    return _ok_response(
                        msg_id,
                        {
                            "content": [{"type": "text", "text": text}],
                            "isError": False,
                        },
                    )
                except Exception as exc:
                    return _ok_response(
                        msg_id,
                        {
                            "content": [{"type": "text", "text": f"工具执行失败：{exc}"}],
                            "isError": True,
                        },
                    )

            return _err_response(msg_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            logger.exception("Unhandled MCP error for method=%s", method)
            return _err_response(msg_id, -32603, f"Internal error: {exc}")


def _ok_response(msg_id: Any, result: Any) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}, ensure_ascii=False)


def _err_response(msg_id: Any, code: int, message: str) -> str:
    return json.dumps(
        {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}},
        ensure_ascii=False,
    )


def build_toolset_from_env() -> ZhijianMCPToolset:
    return ZhijianMCPToolset(
        supabase_url=os.getenv("ZHIJIAN_SUPABASE_URL", "https://db.zhijianapp.online"),
        supabase_publishable_key=os.getenv("ZHIJIAN_SUPABASE_PUBLISHABLE_KEY", ""),
        agent_server_url=os.getenv("ZHIJIAN_AGENT_SERVER_URL", "https://api.zhijianapp.online"),
        email=os.getenv("ZHIJIAN_EMAIL", ""),
        password=os.getenv("ZHIJIAN_PASSWORD", ""),
        space_id=os.getenv("ZHIJIAN_SPACE_ID", ""),
        prefer_companion=os.getenv("ZHIJIAN_PREFER_COMPANION", "true").lower() != "false",
    )


async def run_websocket_bridge(endpoint: str, dispatcher: MCPDispatcher) -> None:
    backoff = 1.0
    max_backoff = 30.0
    masked = _mask_endpoint(endpoint)

    while True:
        try:
            logger.info("Connecting to xiaozhi.me MCP endpoint: %s", masked)
            async with websockets.connect(
                endpoint,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=5,
                max_size=2 * 1024 * 1024,
            ) as ws:
                logger.info("Connected to xiaozhi.me MCP endpoint! Ready for voice tool calls.")
                backoff = 1.0
                send_lock = asyncio.Lock()

                async def _dispatch_and_reply(raw_msg: str) -> None:
                    reply = await dispatcher.handle_message(raw_msg)
                    if reply is not None:
                        async with send_lock:
                            await ws.send(reply)

                in_flight: set[asyncio.Task[None]] = set()
                try:
                    async for message in ws:
                        if isinstance(message, bytes):
                            message = message.decode("utf-8", errors="replace")
                        task = asyncio.create_task(_dispatch_and_reply(message))
                        in_flight.add(task)
                        task.add_done_callback(in_flight.discard)
                finally:
                    for t in list(in_flight):
                        t.cancel()
                    if in_flight:
                        await asyncio.gather(*in_flight, return_exceptions=True)

            logger.warning("xiaozhi.me MCP WebSocket closed cleanly; reconnecting in %.1fs...", backoff)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("xiaozhi.me MCP connection error (%s); retrying in %.1fs...", exc, backoff)

        await asyncio.sleep(backoff)
        backoff = min(max_backoff, backoff * 1.8)


async def run_stdio(dispatcher: MCPDispatcher) -> None:
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        reply = await dispatcher.handle_message(line)
        if reply is not None:
            sys.stdout.write(reply + "\n")
            sys.stdout.flush()


async def main() -> None:
    toolset = build_toolset_from_env()
    try:
        try:
            await toolset.initialize_session()
            logger.info(
                "Zhijian MCP initialized | account=%s | spaces=%s | tools=%d",
                toolset.account_label,
                toolset.space_summary,
                len(TOOL_DEFINITIONS),
            )
        except Exception as exc:
            logger.warning("Initial Zhijian login deferred (will retry on first tool call): %s", exc)

        dispatcher = MCPDispatcher(toolset)
        if "--stdio" in sys.argv:
            await run_stdio(dispatcher)
            return

        endpoint = (os.getenv("XIAOZHI_MCP_ENDPOINT") or "").strip()
        if not endpoint:
            raise RuntimeError("XIAOZHI_MCP_ENDPOINT is not set in xiaozhi-mcp/.env")
        await run_websocket_bridge(endpoint, dispatcher)
    finally:
        await toolset.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
