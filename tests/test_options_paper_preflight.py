import json
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from scorpion.options_paper_preflight import opening_preflight, stream_subscription
from scorpion.options_paper_probe import OptionsPaperProbe, PaperProbeError
from scorpion.paper_storage_safety import PaperStorageRuntime


class Socket:
    def __init__(self, authorized: bool, stream: bool) -> None:
        self.sent: list[dict[str, object]] = []
        self.authorized = authorized
        self.stream = stream

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)

    async def receive(self, timeout: float | None = None) -> bytes:
        if len(self.sent) == 1:
            return json.dumps({"stream": "authorization", "data": {
                "status": "authorized" if self.authorized else "unauthorized",
                "action": "authenticate",
            }}).encode()
        return json.dumps({"stream": "listening", "data": {
            "streams": ["trade_updates"] if self.stream else [],
        }}).encode()


class TestOptionsPreflight(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        env = patch.dict("os.environ", {
            "SCORPION_OPTIONS_ALPACA_PAPER_KEY": "test-secret-key",
            "SCORPION_OPTIONS_ALPACA_PAPER_SECRET": "test-secret-value",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        storage = patch("scorpion.options_paper_preflight.paper_storage_runtime",
                        return_value=PaperStorageRuntime("test", True, None))
        storage.start()
        self.addCleanup(storage.stop)
        self.account = {
            "id": "fixture", "currency": "USD", "status": "ACTIVE",
            "trading_blocked": False, "account_blocked": False,
            "trade_suspended_by_user": False, "options_trading_level": 3,
            "options_approved_level": 3, "equity": "100000", "options_buying_power": "50000",
        }
        self.positions: list[object] = []
        self.orders: list[object] = []
        self.socket = Socket(True, True)
        self.closed = False
        self.probe = OptionsPaperProbe("fixture", transport=self.send)

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[Socket]:
        try:
            yield self.socket
        finally:
            self.closed = True

    def send(self, request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
        self.assertEqual(request.get_method(), "GET")
        url = request.full_url
        data: object
        if url.endswith("/account"):
            data = self.account
        elif url.endswith("/positions"):
            data = self.positions
        elif "/orders?" in url:
            data = self.orders
        elif url.endswith("/clock"):
            data = {"is_open": True, "timestamp": datetime.now(UTC).isoformat()}
        else:
            raise AssertionError("unexpected read")
        return 200, json.dumps(data).encode()

    async def test_full_preflight_no_authority_no_credentials(self) -> None:
        report = await opening_preflight(self.probe, connector=self.connect)
        self.assertTrue(report["opening_checks_passed"])
        self.assertFalse(report["authorizes_orders"])
        self.assertTrue(self.closed)
        self.assertNotIn("test-secret", str(report))
        self.assertNotIn("fixture", str(report))
        self.assertEqual([x["action"] for x in self.socket.sent], ["auth", "listen"])

    async def test_nonempty_account_and_stream_refusal(self) -> None:
        self.orders = [{}]
        self.positions = [{}]
        self.socket.stream = False
        report = await opening_preflight(self.probe, connector=self.connect)
        self.assertFalse(report["opening_checks_passed"])
        self.assertEqual(report["blockers"], [
            "history_empty_unverified", "working_orders_empty_unverified",
            "positions_empty_unverified", "stream_subscription_unverified",
        ])
        self.assertTrue(self.closed)

    async def test_unauthorized_never_subscribes(self) -> None:
        self.socket.authorized = False
        with self.assertRaises(PaperProbeError):
            await stream_subscription(self.probe, self.connect)
        self.assertEqual(len(self.socket.sent), 1)
        self.assertTrue(self.closed)

    async def test_account_failure_does_not_open_socket(self) -> None:
        self.account["trade_suspended_by_user"] = True
        report = await opening_preflight(self.probe, connector=self.connect)
        self.assertEqual(report["blockers"], ["account_admission_failed"])
        self.assertFalse(self.closed)
        self.assertEqual(self.socket.sent, [])

    async def test_legacy_zero_fill_candidate_is_review_only(self) -> None:
        self.orders = [{
            "id": "00000000-0000-4000-8000-000000000002",
            "client_order_id": "legacy", "status": "canceled", "filled_qty": "0",
        }]
        # The fixture normally returns the same list for both order endpoints.
        original = self.probe._transport

        def only_history(request, timeout):  # type: ignore[no-untyped-def]
            if "status=open" in request.full_url:
                return 200, b"[]"
            return original(request, timeout)

        self.probe._transport = only_history
        report = await opening_preflight(self.probe, connector=self.connect)
        self.assertFalse(report["opening_checks_passed"])
        self.assertFalse(report["authorizes_orders"])
        self.assertIsNotNone(report["zero_fill_history_candidate"])
        self.assertNotIn("legacy", str(report))
