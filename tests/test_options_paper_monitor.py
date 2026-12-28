import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from scorpion.fail_safe_control import NoTradeSafetyLatch
from scorpion.options_paper_execution import OPTIONS_EXECUTION_COMPONENT
from scorpion.options_paper_ledger import Intent, Observation, OptionPaperLedger
from scorpion.options_paper_monitor import OptionsPaperMonitor
from scorpion.options_paper_probe import OptionsPaperProbe, PaperProbeError

SYMBOL = "QQQ261218C00500000"
BROKER = "00000000-0000-4000-8000-000000000001"


class BadSocket:
    async def send_json(self, payload: dict[str, object]) -> None:
        pass

    async def receive(self, timeout: float | None = None) -> bytes:
        return b'{"stream":"authorization","data":{"status":"unauthorized"}}'


class TestOptionsMonitor(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = OptionPaperLedger(Path(tmp.name)/"ledger.db", "fixture", 200_000)
        self.ledger.register_call("call", SYMBOL, 10_000_000)
        self.client = self.ledger.prepare(Intent("call", "entry", "ENTRY", 2, 100, 0))
        self.ledger.review(self.client, "review")
        self.ledger.uncertainty(self.client)
        self.latch = NoTradeSafetyLatch(Path(tmp.name)/"latch.db")
        self.latch.clear_no_trade(OPTIONS_EXECUTION_COMPONENT, operator="test", reason="test")
        self.probe = Mock(spec=OptionsPaperProbe)
        self.probe._account = "fixture"
        self.probe._key = "test"
        self.probe._secret = "test"
        self.monitor = OptionsPaperMonitor(self.ledger, self.probe, self.latch,
                                           connector=self.connect)

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[BadSocket]:
        yield BadSocket()

    def frame(self, identity: str | None = None) -> str:
        return json.dumps({"stream": "trade_updates", "data": {"event": "partial_fill", "order": {
            "client_order_id": identity or self.client, "id": BROKER, "asset_class": "us_option",
            "symbol": SYMBOL, "type": "limit", "time_in_force": "day", "side": "buy",
            "position_intent": "buy_to_open", "extended_hours": False, "order_class": "simple",
            "qty": "2", "filled_qty": "1", "limit_price": "1.00",
            "filled_avg_price": "0.99", "status": "partially_filled",
        }}})

    def test_only_rest_evidence_applied(self) -> None:
        self.probe.order.return_value = Observation(
            "fixture", self.client, BROKER, "receipt", SYMBOL, "buy", 2, 100, 2, "FILLED",
        )
        self.assertTrue(self.monitor.process(self.frame()))
        self.assertEqual(self.ledger.summary()["terminal"], 1)
        self.assertEqual(self.ledger.summary()["unknown"], 0)

    def test_lag_and_foreign_never_clear_reservation(self) -> None:
        self.probe.order.return_value = Observation(
            "fixture", self.client, BROKER, "receipt", SYMBOL, "buy", 2, 100, 0, "WORKING",
        )
        with self.assertRaises(PaperProbeError):
            self.monitor.process(self.frame())
        with self.assertRaises(PaperProbeError):
            self.monitor.process(self.frame("ok-" + "a"*40))
        self.assertEqual(self.ledger.summary()["unknown"], 1)
        self.assertEqual(self.ledger.summary()["reserved_cents"], 20_000)

    async def test_auth_refusal_trips_latch(self) -> None:
        result = await self.monitor.run(1)
        self.assertEqual(result["status"], "options_monitor_fault")
        self.assertFalse(self.latch.state(OPTIONS_EXECUTION_COMPONENT).execution_allowed)
        self.assertFalse(result["authorizes_orders"])
