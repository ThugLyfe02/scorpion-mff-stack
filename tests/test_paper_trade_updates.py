"""Streaming is a bounded reconciliation trigger, never account/order authority."""
from __future__ import annotations

import asyncio
import json
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import aiohttp
import pytest

from scorpion.paper_trade_updates import (
    MAX_STREAM_FRAME_BYTES,
    AlpacaPaperTradeUpdates,
    PaperStreamError,
    PaperStreamGate,
    _paper_socket,
    decode_stream_frame,
    parse_trade_update,
    stop_trade_updates,
)

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
ACCOUNT = "00000000-0000-0000-0000-000000000001"
VENUE = "00000000-0000-0000-0000-000000000002"


def frame(*, state="new", filled="0", updated=NOW, event="new", **changes):
    order = {
        "asset_class": "us_equity", "type": "limit", "time_in_force": "day",
        "extended_hours": False, "order_class": "simple", "client_order_id": "sc-paper-test",
        "id": VENUE, "symbol": "XYZ", "side": "buy", "qty": "10", "limit_price": "10",
        "filled_qty": filled, "filled_avg_price": "9.99" if filled != "0" else None,
        "status": state, "submitted_at": NOW.isoformat(), "updated_at": updated.isoformat(),
        **changes,
    }
    return json.dumps({"stream": "trade_updates", "data": {"event": event, "order": order}})


def update(**kwargs):
    return parse_trade_update(frame(**kwargs), received=NOW + timedelta(minutes=10))


def test_binary_text_duplicate_and_generation_fence():
    raw = frame()
    item = parse_trade_update(raw, received=NOW)
    assert parse_trade_update(raw.encode(), received=NOW) == item
    gate = PaperStreamGate()
    assert not gate.state.ready and gate.reconciliation_token() is None
    gate.subscribed()
    token = gate.reconciliation_token()
    assert gate.reconciled(token, clear=True)
    gate.accept(item)
    assert not gate.state.ready
    assert not gate.reconciled(token, clear=True, observations=(item.order,))
    token = gate.reconciliation_token()
    assert gate.reconciled(token, clear=True, observations=(item.order,))
    revision = gate.state.revision
    gate.accept(parse_trade_update(raw.replace('"stream":', '"stream" :'), received=NOW))
    assert gate.state.ready and gate.state.revision == revision


def test_rest_lag_absence_and_inflight_update_never_clear_dirty_gate():
    gate = PaperStreamGate()
    gate.subscribed()
    first = update()
    gate.accept(first)
    token = gate.reconciliation_token()
    assert not gate.reconciled(token, clear=True)
    later = update(state="partially_filled", filled="2", event="partial_fill",
                   updated=NOW + timedelta(seconds=1))
    gate.accept(later)
    assert not gate.reconciled(token, clear=True, observations=(later.order,))
    token = gate.reconciliation_token()
    assert not gate.reconciled(token, clear=True, observations=(first.order,))
    assert not gate.reconciled(token, clear=False, observations=(later.order,))
    assert gate.reconciled(token, clear=True, observations=(later.order,))
    gate.accept(first)
    assert not gate.state.ready
    assert gate.drain()[-1].kind == "out_of_order_reconciliation_required"
    assert gate.reconciled(gate.reconciliation_token(), clear=True, observations=(later.order,))


def test_reconnect_invalidates_old_reconciliation_and_conflict_is_sticky():
    gate = PaperStreamGate()
    gate.subscribed()
    first = update()
    gate.accept(first)
    token = gate.reconciliation_token()
    assert gate.reconciled(token, clear=True, observations=(first.order,))
    gate.disconnected()
    gate.subscribed()
    assert not gate.state.ready
    assert not gate.reconciled(token, clear=True, observations=(first.order,))
    assert gate.reconciled(gate.reconciliation_token(), clear=True, observations=(first.order,))
    with pytest.raises(PaperStreamError, match="identity_conflict"):
        gate.accept(update(symbol="ABC"))
    assert not gate.state.ready and gate.state.fatal
    with pytest.raises(PaperStreamError):
        gate.subscribed()


def test_equal_timestamp_conflicting_fill_and_terminal_regression_fail_closed():
    for first, conflicting in (
        (update(), update(state="partially_filled", filled="2", event="partial_fill")),
        (update(state="canceled", event="canceled"), update(updated=NOW+timedelta(seconds=1))),
    ):
        gate = PaperStreamGate()
        gate.subscribed()
        gate.accept(first)
        with pytest.raises(PaperStreamError, match="state_conflict"):
            gate.accept(conflicting)
        assert gate.state.fatal and not gate.state.ready


@pytest.mark.parametrize("raw", [
    b'{"stream":"trade_updates","stream":"authorization","data":{}}',
    b"[{}]", b"{}", b"\xff", b"x" * (MAX_STREAM_FRAME_BYTES + 1),
])
def test_invalid_or_oversized_frames_are_rejected(raw):
    with pytest.raises(PaperStreamError):
        decode_stream_frame(raw)


def test_unsupported_replacement_future_clock_and_event_state_are_rejected():
    for raw in (
        frame(event="replaced"), frame(replaces=VENUE),
        frame(updated=NOW+timedelta(seconds=1)), frame(event="fill"),
        frame(qty="1.5"), frame(side="short"),
    ):
        with pytest.raises(PaperStreamError):
            parse_trade_update(raw, received=NOW)


def test_notice_backpressure_is_sticky_failure():
    gate = PaperStreamGate()
    gate.subscribed()
    for tick in range(256):
        gate.accept(update(updated=NOW+timedelta(seconds=tick)))
    assert gate.state.fatal == "paper_stream_notice_overflow"
    assert not gate.state.connected and not gate.state.ready
    assert len(gate.drain()) == 256


def control(stream, data):
    return json.dumps({"stream": stream, "data": data}).encode()


AUTH = control("authorization", {"status": "authorized", "action": "authenticate"})
LISTEN = control("listening", {"streams": ["trade_updates"]})


@pytest.mark.parametrize("authorized", [True, False])
def test_socket_authentication_subscription_and_no_unauthorized_listen(monkeypatch, authorized):
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "fixture-key")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "fixture-secret")
    sent, gate, stop = [], PaperStreamGate(), threading.Event()
    messages = [AUTH if authorized else control("authorization", {
        "status": "unauthorized", "action": "authenticate",
    }), LISTEN, frame().encode()]

    class Socket:
        async def send_json(self, payload):
            sent.append(payload)

        async def receive(self, timeout=None):
            item = messages.pop(0)
            if not messages:
                stop.set()
            return item

    @asynccontextmanager
    async def connector():
        yield Socket()

    stream = AlpacaPaperTradeUpdates(ACCOUNT, gate, stop=stop, connector=connector,
                                    clock=lambda: NOW)
    asyncio.run(stream.run())
    assert sent[0] == {"action": "auth", "key": "fixture-key", "secret": "fixture-secret"}
    assert len(sent) == (2 if authorized else 1)
    assert not gate.state.ready
    if authorized:
        assert sent[1] == {"action": "listen", "data": {"streams": ["trade_updates"]}}
        assert any(n.kind == "trade_update_reconciliation_required" for n in gate.drain())
    else:
        assert gate.state.fatal == "paper_stream_authorization_refused"


@pytest.mark.parametrize("error", [ConnectionError, RuntimeError])
def test_disconnect_retry_budget_and_unexpected_task_failure_close_gate(monkeypatch, error):
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "fixture-key")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "fixture-secret")
    calls, delays = [], []
    gate, stop = PaperStreamGate(), threading.Event()

    @asynccontextmanager
    async def connector():
        calls.append(1)
        raise error("synthetic")
        yield  # pragma: no cover

    async def pause(delay):
        assert not gate.state.ready
        delays.append(delay)

    monkeypatch.setattr("scorpion.paper_trade_updates.asyncio.sleep", pause)
    stream = AlpacaPaperTradeUpdates(ACCOUNT, gate, stop=stop, connector=connector)
    asyncio.run(stream.run())
    assert not gate.state.ready and gate.state.fatal
    assert len(calls) == (4 if error is ConnectionError else 1)
    assert delays == ([1.0, 2.0, 4.0] if error is ConnectionError else [])


def test_transport_fixed_paper_origin_proxy_and_redirect_controls(monkeypatch):
    seen = {}

    class WebSocket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def send_json(self, payload):
            seen["sent"] = payload

        async def receive(self, timeout=None):
            return SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=AUTH)

    class Session:
        def __init__(self, **kwargs):
            seen["session"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def ws_connect(self, url, **kwargs):
            seen["url"], seen["socket"] = url, kwargs
            return WebSocket()

    monkeypatch.setattr("scorpion.paper_trade_updates.aiohttp.ClientSession", Session)

    async def exercise():
        async with _paper_socket() as socket:
            assert await socket.receive() == AUTH
            trace = seen["session"]["trace_configs"][0]
            with pytest.raises(PaperStreamError, match="redirect_refused"):
                await trace.on_request_redirect[0](None, None, None)

    asyncio.run(exercise())
    assert seen["url"] == "wss://paper-api.alpaca.markets/stream"
    assert seen["session"]["trust_env"] is False
    assert seen["socket"]["proxy"] is None
    assert seen["socket"]["max_msg_size"] == MAX_STREAM_FRAME_BYTES
    assert "sent" not in seen


def test_socket_cancellation_joins_and_closes_gate(monkeypatch):
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "fixture-key")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "fixture-secret")
    gate, stop = PaperStreamGate(), threading.Event()
    closed = []

    async def exercise():
        waiting = asyncio.Event()
        frames = [AUTH, LISTEN]

        class Socket:
            async def send_json(self, payload):
                pass

            async def receive(self, timeout=None):
                if frames:
                    return frames.pop(0)
                waiting.set()
                await asyncio.Future()

        @asynccontextmanager
        async def connector():
            try:
                yield Socket()
            finally:
                closed.append(True)

        stream = AlpacaPaperTradeUpdates(ACCOUNT, gate, stop=stop, connector=connector)
        task = asyncio.create_task(stream.run())
        await asyncio.wait_for(waiting.wait(), timeout=1)
        assert gate.state.connected and not gate.state.ready
        await stop_trade_updates(task)
        assert task.done()

    asyncio.run(exercise())
    assert closed == [True] and not gate.state.connected and not gate.state.ready
