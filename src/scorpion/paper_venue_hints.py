"""Optional paper-only websocket hints. REST and the durable ledger remain authority."""
from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from .paper_venue import _json

PAPER_STREAM = "wss://paper-api.alpaca.markets/stream"
_MAX_FRAME = 256 * 1024


@dataclass(frozen=True, slots=True)
class HintSnapshot:
    generation: int
    connected: bool
    updates: int
    disconnects: int


class VenueHints:
    """Coalesce bursts into a bounded signal; retain no broker payload or credentials.

    Generation numbers avoid losing a hint arriving during independent REST
    collection. A hint cannot update reservations or certify any fill.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = HintSnapshot(0, False, 0, 0)

    def signal(self, kind: str) -> None:
        if kind not in ("connected", "update", "disconnected"):
            raise ValueError("unknown stream hint")
        with self._lock:
            s = self._state
            self._state = HintSnapshot(
                s.generation+1,
                True if kind == "connected" else False if kind == "disconnected" else s.connected,
                s.updates+int(kind == "update"),
                s.disconnects+int(kind == "disconnected"),
            )

    def snapshot(self) -> HintSnapshot:
        with self._lock:
            return self._state


def _message(raw: bytes | str) -> dict[str, Any]:
    body = raw.encode() if isinstance(raw, str) else raw
    if not isinstance(body, bytes) or len(body) > _MAX_FRAME:
        raise ValueError("paper stream frame bound")
    row = _json(body)
    if not isinstance(row, dict) or not isinstance(row.get("data"), dict):
        raise ValueError("paper stream frame shape")
    return row


async def _receive(ws: aiohttp.ClientWebSocketResponse) -> dict[str, Any]:
    msg = await ws.receive()
    if msg.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
        raise ValueError("paper stream closed or unsupported frame")
    return _message(msg.data)


async def _deny_redirect(
    session: aiohttp.ClientSession, context: Any, params: aiohttp.TraceRequestRedirectParams,
) -> None:
    del session, context, params
    raise ValueError("paper stream redirect refused")


async def run_paper_hints(
    hints: VenueHints, *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Authenticate and listen only. Reconnect with bounded backoff.

    No order API is reachable here. Disconnects do not widen authority;
    the worker continues existing REST reconciliation at its fixed cadence.
    """
    key = os.environ.get("SCORPION_ALPACA_PAPER_KEY", "").strip()
    secret = os.environ.get("SCORPION_ALPACA_PAPER_SECRET", "").strip()
    if not key or not secret:
        hints.signal("disconnected")
        return
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(_deny_redirect)
    delay = 2.0
    async with aiohttp.ClientSession(
        trust_env=False, trace_configs=[trace],
        timeout=aiohttp.ClientTimeout(total=15, connect=5),
    ) as session:
        while True:
            try:
                async with session.ws_connect(
                    PAPER_STREAM, heartbeat=20, max_msg_size=_MAX_FRAME, compress=0,
                ) as ws:
                    async with asyncio.timeout(10):
                        await ws.send_json({"action": "auth", "key": key, "secret": secret})
                        auth = await _receive(ws)
                        if (
                            auth.get("stream") != "authorization"
                            or auth["data"].get("status") != "authorized"
                        ):
                            raise ValueError("paper stream authorization refused")
                        await ws.send_json({
                            "action": "listen", "data": {"streams": ["trade_updates"]},
                        })
                        listen = await _receive(ws)
                        if (
                            listen.get("stream") != "listening"
                            or listen["data"].get("streams") != ["trade_updates"]
                        ):
                            raise ValueError("paper stream subscription refused")
                    hints.signal("connected")
                    delay = 2.0
                    while True:
                        row = await _receive(ws)
                        if row.get("stream") != "trade_updates":
                            raise ValueError("unexpected paper stream channel")
                        if (
                            not isinstance(row["data"].get("event"), str)
                            or not isinstance(row["data"].get("order"), dict)
                        ):
                            raise ValueError("paper stream update shape")
                        hints.signal("update")
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError):
                hints.signal("disconnected")
                await sleep(delay)
                delay = min(60.0, delay*2)
