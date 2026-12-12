"""Bounded Alpaca PAPER trade-update hints with independent reconciliation fencing.

No event in this module mutates the delivery ledger or establishes account cash,
inventory, fee completeness, or external execution truth. REST remains mandatory.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import NoReturn, Protocol

import aiohttp

from .delivery import PaperDeliveryError, PaperVenueOrder
from .paper_venue import _json, _order, _time, _uuid
from .provenance import stable_hash

PAPER_STREAM_URL = "wss://paper-api.alpaca.markets/stream"
MAX_STREAM_FRAME_BYTES = 256 * 1024
_MAX_ORDERS = 500
_MAX_NOTICES = 256
_KNOWN_EVENTS = frozenset({
    "new", "accepted", "pending_new", "partial_fill", "fill", "canceled", "expired",
    "rejected", "pending_cancel", "done_for_day", "stopped", "suspended", "calculated",
    "order_cancel_rejected",
})
_EXPECTED_STATE = {
    "new": "WORKING", "accepted": "WORKING", "pending_new": "WORKING",
    "partial_fill": "PARTIAL", "fill": "FILLED", "canceled": "CANCELLED",
    "expired": "EXPIRED", "rejected": "REJECTED",
}


class PaperStreamError(PaperDeliveryError):
    """Sanitized permanent protocol/integrity fault; no payload or credential echo."""


@dataclass(frozen=True, slots=True)
class PaperTradeUpdate:
    event: str
    order: PaperVenueOrder
    source_sha256: str
    identity_sha256: str
    received: datetime


@dataclass(frozen=True, slots=True)
class StreamNotice:
    kind: str
    epoch: int
    revision: int
    source_sha256: str | None = None
    client_id: str | None = None
    event: str | None = None
    received_ts_utc: str | None = None
    enqueued_mono_ns: int = field(default_factory=time.monotonic_ns)


@dataclass(frozen=True, slots=True)
class StreamState:
    connected: bool
    ready: bool
    epoch: int
    revision: int
    fatal: str | None


def decode_stream_frame(frame: str | bytes) -> dict[str, object]:
    if not isinstance(frame, str | bytes):
        raise PaperStreamError("paper_stream_frame_type")
    raw = frame.encode("utf-8") if isinstance(frame, str) else frame
    if not 0 < len(raw) <= MAX_STREAM_FRAME_BYTES:
        raise PaperStreamError("paper_stream_frame_bound")
    try:
        value = _json(raw)
    except (ValueError, UnicodeError) as exc:
        raise PaperStreamError("paper_stream_invalid_json") from exc
    if not isinstance(value, dict) or value.keys() != {"stream", "data"}:
        raise PaperStreamError("paper_stream_envelope")
    return value


def parse_trade_update(frame: str | bytes, *, received: datetime) -> PaperTradeUpdate:
    envelope = decode_stream_frame(frame)
    data = envelope["data"]
    if envelope["stream"] != "trade_updates" or not isinstance(data, dict):
        raise PaperStreamError("paper_stream_update_scope")
    event = data.get("event")
    if not isinstance(event, str) or event not in _KNOWN_EVENTS:
        # Replacements, trade busts/corrections and new event types require review.
        raise PaperStreamError("paper_stream_unsupported_event")
    try:
        order = _order(data.get("order"))
        if (
            received.tzinfo is None or received.utcoffset() is None
            or order.updated > received or order.submitted > received
            or (event in _EXPECTED_STATE and order.state != _EXPECTED_STATE[event])
            or ("timestamp" in data and _time(data["timestamp"]) > received)
        ):
            raise PaperStreamError("paper_stream_event_clock_or_state")
    except (ValueError, TypeError) as exc:
        raise PaperStreamError("paper_stream_invalid_order") from exc
    raw = frame.encode("utf-8") if isinstance(frame, str) else frame
    return PaperTradeUpdate(
        event, order, hashlib.sha256(raw).hexdigest(), stable_hash(data), received,
    )


class PaperStreamGate:
    """Thread-safe dirty generation fence shared with the sole ledger writer.

    A clean REST reconciliation clears only the exact connected generation that
    existed before that read. An event during the read keeps admission closed.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._connected = False
        self._epoch = 0
        self._revision = 0
        self._reconciled: tuple[int, int] | None = None
        self._fatal: str | None = None
        self._notices: deque[StreamNotice] = deque()
        self._orders: dict[str, PaperTradeUpdate] = {}

    def _notice(
        self, kind: str, update: PaperTradeUpdate | None = None,
    ) -> None:
        if len(self._notices) >= _MAX_NOTICES:
            self._fatal = "paper_stream_notice_overflow"
            self._connected = False
            self._revision += 1
            return
        self._notices.append(StreamNotice(
            kind, self._epoch, self._revision,
            update.source_sha256 if update else None,
            update.order.client_id if update else None, update.event if update else None,
            update.received.isoformat() if update else None,
        ))

    @property
    def state(self) -> StreamState:
        with self._lock:
            ready = self._connected and self._fatal is None and (
                self._reconciled == (self._epoch, self._revision)
            )
            return StreamState(self._connected, ready, self._epoch, self._revision, self._fatal)

    def subscribed(self) -> None:
        with self._lock:
            if self._fatal is not None:
                raise PaperStreamError(self._fatal)
            self._epoch += 1
            self._revision += 1
            self._connected = True
            self._notice("subscribed_reconciliation_required")

    def disconnected(self) -> None:
        with self._lock:
            self._connected = False
            self._revision += 1
            self._notice("disconnected")

    def fail(self, reason: str) -> None:
        with self._lock:
            self._fatal = reason
            self._connected = False
            self._revision += 1
            self._notice("protocol_fault")

    def _refuse(self, reason: str) -> NoReturn:
        # Caller holds the gate lock: close admission before surfacing the fault.
        self._fatal = reason
        self._connected = False
        self._revision += 1
        self._notice("protocol_fault")
        raise PaperStreamError(reason)

    def reconciliation_token(self) -> tuple[int, int] | None:
        with self._lock:
            if not self._connected or self._fatal is not None:
                return None
            return self._epoch, self._revision

    def reconciled(
        self, token: tuple[int, int] | None, *, clear: bool,
        observations: tuple[PaperVenueOrder, ...] = (),
    ) -> bool:
        with self._lock:
            if (
                not clear or token is None or not self._connected or self._fatal is not None
                or token != (self._epoch, self._revision)
            ):
                # A failed current-generation read revokes earlier readiness.
                # An obsolete completion must not clear a newer valid generation.
                if token == (self._epoch, self._revision):
                    self._reconciled = None
                return False
            external = {order.client_id: order for order in observations}
            if len(external) != len(observations):
                self._reconciled = None
                return False
            for key, update in self._orders.items():
                hint, observed = update.order, external.get(key)
                if observed is None or (
                    (observed.venue_id, observed.symbol, observed.side, observed.requested,
                     observed.limit, observed.submitted)
                    != (hint.venue_id, hint.symbol, hint.side, hint.requested,
                        hint.limit, hint.submitted)
                    or observed.updated < hint.updated or observed.filled < hint.filled
                    or (observed.filled == hint.filled and observed.average != hint.average)
                    or (hint.terminal and (observed.state, observed.filled, observed.average)
                        != (hint.state, hint.filled, hint.average))
                ):
                    # REST may lag the stream. A stable old snapshot is not sufficient.
                    self._reconciled = None
                    return False
            self._reconciled = token
            return True

    def drain(self) -> tuple[StreamNotice, ...]:
        with self._lock:
            notices = tuple(self._notices)
            self._notices.clear()
            return notices

    def accept(self, update: PaperTradeUpdate) -> None:
        with self._lock:
            if not self._connected or self._fatal is not None:
                self._refuse("paper_stream_not_subscribed")
            key, order = update.order.client_id, update.order
            previous = self._orders.get(key)
            if previous is not None:
                prior = previous.order
                if update.identity_sha256 == previous.identity_sha256:
                    return
                if (
                    (order.venue_id, order.symbol, order.side, order.requested,
                     order.limit, order.submitted)
                    != (prior.venue_id, prior.symbol, prior.side, prior.requested,
                        prior.limit, prior.submitted)
                ):
                    self._refuse("paper_stream_order_identity_conflict")
                if order.updated < prior.updated:
                    # A stale hint never rewinds account state, and is not silently ignored.
                    self._revision += 1
                    self._notice("out_of_order_reconciliation_required", update)
                    return
                if (
                    order.filled < prior.filled
                    or (order.updated == prior.updated and order != prior)
                    or (prior.terminal and order != prior)
                    or (order.filled == prior.filled and order.average != prior.average)
                ):
                    self._refuse("paper_stream_order_state_conflict")
            elif len(self._orders) >= _MAX_ORDERS:
                self._refuse("paper_stream_order_bound")
            if any(
                item.order.venue_id == order.venue_id and identity != key
                for identity, item in self._orders.items()
            ):
                self._refuse("paper_stream_venue_identity_reuse")
            self._orders[key] = update
            self._revision += 1
            self._notice("trade_update_reconciliation_required", update)


class _Socket(Protocol):
    async def send_json(self, payload: dict[str, object]) -> None: ...

    async def receive(self, timeout: float | None = None) -> str | bytes: ...


Connector = Callable[[], AbstractAsyncContextManager[_Socket]]


@asynccontextmanager
async def _paper_socket() -> AsyncIterator[_Socket]:
    async def reject_redirect(
        session: aiohttp.ClientSession, context: object, params: aiohttp.TraceRequestRedirectParams,
    ) -> None:
        raise PaperStreamError("paper_stream_redirect_refused")

    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(reject_redirect)
    async with aiohttp.ClientSession(
        trust_env=False, timeout=aiohttp.ClientTimeout(total=None, connect=5),
        trace_configs=[trace],
    ) as session, session.ws_connect(
        PAPER_STREAM_URL, heartbeat=10.0, max_msg_size=MAX_STREAM_FRAME_BYTES,
        compress=0, proxy=None,
    ) as websocket:
        class Socket:
            async def send_json(self, payload: dict[str, object]) -> None:
                await websocket.send_json(payload)

            async def receive(self, timeout: float | None = None) -> str | bytes:
                message = await websocket.receive(timeout=timeout)
                if message.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                    value = message.data
                    if isinstance(value, str | bytes):
                        return value
                raise ConnectionError("paper_stream_connection_closed")

        yield Socket()


class AlpacaPaperTradeUpdates:
    """One explicitly enabled paper-only socket; three bounded reconnect attempts."""

    def __init__(
        self, account_id: str, gate: PaperStreamGate, *, stop: threading.Event,
        connector: Connector = _paper_socket,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.account_id = _uuid(account_id)
        self._gate, self._stop, self._connector, self._clock = gate, stop, connector, clock
        self._key = os.environ.get("SCORPION_ALPACA_PAPER_KEY", "").strip()
        self._secret = os.environ.get("SCORPION_ALPACA_PAPER_SECRET", "").strip()
        if not self._key or not self._secret:
            raise PaperStreamError("paper_stream_credentials_required")

    async def _session(self) -> None:
        async with self._connector() as socket:
            await socket.send_json({"action": "auth", "key": self._key, "secret": self._secret})
            authorized = decode_stream_frame(await socket.receive(timeout=5.0))
            data = authorized["data"]
            if (
                authorized["stream"] != "authorization" or not isinstance(data, dict)
                or data.get("status") != "authorized" or data.get("action") != "authenticate"
            ):
                raise PaperStreamError("paper_stream_authorization_refused")
            await socket.send_json({"action": "listen", "data": {"streams": ["trade_updates"]}})
            listening = decode_stream_frame(await socket.receive(timeout=5.0))
            data = listening["data"]
            if (
                listening["stream"] != "listening" or not isinstance(data, dict)
                or data.get("streams") != ["trade_updates"]
            ):
                raise PaperStreamError("paper_stream_subscription_refused")
            self._gate.subscribed()
            processed = 0
            while not self._stop.is_set():
                frame = await socket.receive()
                update = parse_trade_update(frame, received=self._clock())
                self._gate.accept(update)
                if self._gate.state.fatal is not None:
                    raise PaperStreamError("paper_stream_notice_overflow")
                processed += 1
                if processed % 16 == 0:
                    # A receive-buffer burst must yield to ingress and supervision.
                    await asyncio.sleep(0)

    async def run(self) -> None:
        attempts = 0
        try:
            while not self._stop.is_set():
                try:
                    await self._session()
                    return
                except PaperStreamError as exc:
                    self._gate.fail(str(exc))
                    return
                except (aiohttp.ClientError, OSError, TimeoutError):
                    self._gate.disconnected()
                    attempts += 1
                    if attempts > 3:
                        self._gate.fail("paper_stream_reconnect_budget_exhausted")
                        return
                    await asyncio.sleep(float(2 ** (attempts - 1)))
                except Exception:
                    # A failed side task must never leave the worker believing it is healthy.
                    self._gate.fail("paper_stream_internal_fault")
                    return
        finally:
            self._gate.disconnected()


async def stop_trade_updates(task: asyncio.Task[None] | None) -> None:
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
