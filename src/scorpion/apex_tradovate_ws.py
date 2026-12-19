"""Bounded read-only Tradovate account synchronization and REST comparison.

Socket observations are not execution authority, fill-history admission, or a
substitute for independent REST reconciliation. Reconnect starts a new epoch.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from .apex_futures import integer
from .apex_tradovate_transport import _constant, _objects, _orders, _pairs, _positions
from .apex_venue_types import Order, Policy, Position, Probe, blockers
from .provenance import stable_hash

ORIGINS = {"DEMO": "wss://demo.tradovateapi.com/v1/websocket",
           "LIVE_READ_ONLY": "wss://live.tradovateapi.com/v1/websocket"}
MAX_FRAMES = 4096
MAX_FRAME = 4 << 20
MAX_ENTITIES = 10000
MAX_EVENTS = 20000


@dataclass(frozen=True, slots=True)
class Capture:
    policy_sha256: str
    user_id: int
    started_ms: int
    ended_ms: int
    state: str
    frame_count: int
    event_count: int
    execution_event_count: int
    positions: tuple[Position, ...]
    orders: tuple[Order, ...]
    event_chain: str
    authorizes_orders: bool = False
    establishes_complete_history: bool = False


class Monitor:
    def __init__(self, p: Policy, user_id: int, started_ms: int) -> None:
        self.p = p
        self.user_id = integer(user_id, 1, 2**63-1)
        self.started_ms = integer(started_ms, 1, 4_102_444_800_000)
        self.state = "WAIT_OPEN"
        self.frames = 0
        self.events = 0
        self.executions = 0
        self.positions: dict[int, Position] = {}
        self.orders: dict[int, Order] = {}
        self.execution_ids: dict[tuple[str, int], str] = {}
        self.chain = "0"*64

    def fail(self) -> None:
        self.state = "DEGRADED_REST_RESYNC_REQUIRED"

    def _snapshot(self, data: object) -> None:
        if not isinstance(data, dict) or not {"positions", "orders"} <= set(data):
            raise ValueError("missing baseline")
        self.positions = {x.contract_id: x for x in _positions(self.p, data["positions"])}
        self.orders = {x.order_id: x for x in _orders(self.p, data["orders"])}
        self.state = "MONITORING"

    def _event(self, row: dict[str, Any]) -> None:
        if self.state != "MONITORING" or row.get("e") != "props":
            raise ValueError("unexpected account event")
        data = row.get("d")
        if not isinstance(data, dict):
            raise ValueError("event payload")
        entity, kind, change = data.get("entity"), data.get("entityType"), data.get("eventType")
        if not isinstance(entity, dict) or change not in ("Created", "Updated", "Deleted"):
            raise ValueError("event shape")
        if kind not in ("order", "position", "fill", "executionReport"):
            return
        owner = entity.get("accountId")
        if owner is not None and integer(owner, 1, 2**63-1) != self.p.account_id:
            return
        if kind in ("order", "position"):
            if owner is None or change == "Deleted":
                # Deletion can conceal an order or an incomplete position update.
                raise ValueError("incomplete order/position update")
            if kind == "order":
                order = _orders(self.p, [entity])[0]
                previous = self.orders.get(order.order_id)
                if previous and (previous.contract_id != order.contract_id
                                 or previous.side != order.side
                                 or previous.terminal and previous != order):
                    raise ValueError("order identity or terminal conflict")
                self.orders[order.order_id] = order
                normalized: object = order
            else:
                position = _positions(self.p, [entity])[0]
                self.positions[position.contract_id] = position
                normalized = position
        else:
            oid = integer(entity.get("orderId"), 1, 2**63-1)
            if oid not in self.orders:
                raise ValueError("execution event without known order")
            identity = (str(kind), integer(entity.get("id"), 1, 2**63-1))
            fingerprint = stable_hash(entity)
            if change == "Deleted":
                raise ValueError("deleted execution evidence")
            previous_hash = self.execution_ids.get(identity)
            if previous_hash is not None:
                if previous_hash != fingerprint:
                    raise ValueError("conflicting execution identity")
                return
            self.execution_ids[identity] = fingerprint
            self.executions += 1
            normalized = (identity, oid, fingerprint)
        self.events += 1
        if (self.events > MAX_EVENTS or len(self.orders) > MAX_ENTITIES
                or len(self.positions) > MAX_ENTITIES or len(self.execution_ids) > MAX_ENTITIES):
            raise ValueError("account stream memory bound")
        self.chain = stable_hash((self.chain, kind, change, normalized))

    def feed(self, frame: str) -> tuple[str, ...]:
        """Return only protocol actions; caller supplies the token for AUTH."""
        if self.state.startswith("DEGRADED"):
            raise ValueError("monitor degraded")
        self.frames += 1
        if self.frames > MAX_FRAMES or len(frame.encode("utf-8")) > MAX_FRAME:
            self.fail()
            raise ValueError("frame bound")
        try:
            if frame == "h":
                return ("HEARTBEAT",)
            if frame == "o" and self.state == "WAIT_OPEN":
                self.state = "WAIT_AUTH"
                return ("AUTH",)
            if not frame.startswith("a"):
                raise ValueError("unexpected socket frame")
            rows = _objects(json.loads(frame[1:], object_pairs_hook=_pairs, parse_constant=_constant))
            actions: list[str] = []
            for row in rows:
                if self.state == "WAIT_AUTH":
                    if row.get("i") != 1 or row.get("s") != 200:
                        raise ValueError("socket authorization rejected")
                    self.state = "WAIT_SYNC"
                    actions.append("SYNC")
                elif self.state == "WAIT_SYNC":
                    if row.get("i") != 2 or row.get("s") != 200:
                        raise ValueError("socket synchronization rejected")
                    self._snapshot(row.get("d"))
                else:
                    self._event(row)
            return tuple(actions)
        except (ValueError, RuntimeError, TypeError, KeyError, IndexError):
            self.fail()
            raise ValueError("socket protocol invalid; REST resync required") from None

    def report(self, ended_ms: int) -> Capture:
        integer(ended_ms, self.started_ms, 4_102_444_800_000)
        return Capture(stable_hash(self.p), self.user_id, self.started_ms, ended_ms, self.state,
                       self.frames, self.events, self.executions,
                       tuple(sorted(self.positions.values(), key=lambda x: x.contract_id)),
                       tuple(sorted(self.orders.values(), key=lambda x: x.order_id)), self.chain)


def compare(p: Policy, capture: Capture, probe: Probe, now: int) -> tuple[str, ...]:
    reasons = set(blockers(p, probe, now, flat=False))
    if capture.policy_sha256 != stable_hash(p) or capture.state != "MONITORING":
        reasons.add("SOCKET_NOT_SYNCHRONIZED")
    if not capture.ended_ms <= probe.started_ms:
        reasons.add("REST_NOT_POST_SOCKET")
    if now-capture.ended_ms > p.max_probe_age_ms:
        reasons.add("SOCKET_STALE")
    if capture.orders != probe.orders:
        reasons.add("ORDER_STATE_DISAGREEMENT")
    if {x.contract_id: x.net for x in capture.positions if x.net} != {
        x.contract_id: x.net for x in probe.positions if x.net
    }:
        reasons.add("POSITION_STATE_DISAGREEMENT")
    return tuple(sorted(reasons))


async def capture(p: Policy, user_id: int, token: str, seconds: int,
                  clock: Callable[[], int]) -> Capture:
    """One bounded authenticated session; no hidden reconnect or write requests."""
    integer(seconds, 1, 120)
    if (not 8 <= len(token) <= 16384 or not token.isascii()
            or any(not 33 <= ord(c) <= 126 for c in token)):
        raise ValueError("invalid token")
    m = Monitor(p, user_id, clock())
    trace = aiohttp.TraceConfig()

    async def reject_redirect(*args: object) -> None:
        raise ValueError("socket redirect denied")

    trace.on_request_redirect.append(reject_redirect)
    try:
        async with aiohttp.ClientSession(trust_env=False, trace_configs=[trace],
                                         timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.ws_connect(ORIGINS[p.environment], max_msg_size=MAX_FRAME,
                                          autoping=True) as ws:
                loop = asyncio.get_running_loop()
                deadline = loop.time()+seconds
                last_message = loop.time()
                while loop.time() < deadline and clock() < p.expires_ms:
                    remaining = deadline-loop.time()
                    try:
                        msg = await asyncio.wait_for(ws.receive(), min(2.5, remaining))
                    except TimeoutError:
                        if loop.time()-last_message > 10:
                            m.fail()
                            break
                        await ws.send_str("[]")
                        continue
                    last_message = loop.time()
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        m.fail()
                        break
                    for action in m.feed(msg.data):
                        if action == "HEARTBEAT":
                            await ws.send_str("[]")
                        elif action == "AUTH":
                            await ws.send_str("authorize\n1\n\n"+token)
                        elif action == "SYNC":
                            await ws.send_str("user/syncrequest\n2\n\n"+
                                              json.dumps({"users": [m.user_id]}))
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        m.fail()
    if m.state != "MONITORING":
        m.fail()
    return m.report(clock())
