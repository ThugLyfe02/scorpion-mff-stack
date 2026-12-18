import json
import urllib.request
from datetime import date
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from scorpion.options_paper_probe import ORIGIN, OptionsPaperProbe, PaperProbeError

SYMBOL = "QQQ261218C00500000"


class TestOptionsPaperProbe(TestCase):
    def setUp(self) -> None:
        self.account: dict[str, object] = {
            "id": "fixture", "status": "ACTIVE", "currency": "USD",
            "trading_blocked": False, "account_blocked": False,
            "options_trading_level": 3, "options_approved_level": 3,
            "equity": "100000", "options_buying_power": "20000",
        }
        self.contract: dict[str, object] = {
            "symbol": SYMBOL, "underlying_symbol": "QQQ", "root_symbol": "QQQ",
            "status": "active", "tradable": True, "size": "100", "multiplier": "100",
            "expiration_date": "2026-12-18", "type": "call", "strike_price": "500",
        }
        self.requests: list[str] = []
        env = patch.dict("os.environ", {
            "SCORPION_OPTIONS_ALPACA_PAPER_KEY": "fixture-key",
            "SCORPION_OPTIONS_ALPACA_PAPER_SECRET": "fixture-secret",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def send(self, request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(timeout, 3.0)
        self.assertTrue(request.full_url.startswith(ORIGIN + "/v2/"))
        self.requests.append(request.full_url)
        data = self.account if request.full_url.endswith("/account") else self.contract
        return 200, json.dumps(data).encode()

    def test_readonly_contract_pin(self) -> None:
        probe = OptionsPaperProbe("fixture", transport=self.send)
        self.assertEqual(probe.account().equity, Decimal("100000"))
        result = probe.contract(SYMBOL, date(2026, 12, 17))
        self.assertEqual(result.strike, Decimal("500"))
        self.assertEqual(len(result.evidence_sha256), 64)
        self.assertEqual(self.requests[-1], ORIGIN + "/v2/options/contracts/" + SYMBOL)

    def test_validate_standard_multiplier_and_expiry(self) -> None:
        probe = OptionsPaperProbe("fixture", transport=self.send)
        self.contract["multiplier"] = "10"
        with self.assertRaises(PaperProbeError):
            probe.contract(SYMBOL, date(2026, 12, 17))
        self.contract["multiplier"] = "100"
        with self.assertRaises(PaperProbeError):
            probe.contract(SYMBOL, date(2026, 12, 18))

    def test_wrong_account_blocks_contract_reads(self) -> None:
        probe = OptionsPaperProbe("other", transport=self.send)
        with self.assertRaises(PaperProbeError):
            probe.contract(SYMBOL, date(2026, 12, 17))
        self.assertEqual(self.requests, [ORIGIN + "/v2/account"])

    def test_invalid_response_and_missing_credentials(self) -> None:
        def bad(_: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
            return 200, b'{"id":"fixture","id":"other"}'

        with self.assertRaises(PaperProbeError):
            OptionsPaperProbe("fixture", transport=bad).account()
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(PaperProbeError):
            OptionsPaperProbe("fixture", transport=self.send)

    def test_order_lookup_and_strict_scope(self) -> None:
        order_id = "ok-" + "a" * 40
        order = {
            "id": "broker-fixture", "client_order_id": order_id, "asset_class": "us_option",
            "symbol": SYMBOL, "side": "buy", "position_intent": "buy_to_open",
            "type": "limit", "time_in_force": "day", "order_class": "simple",
            "extended_hours": False, "qty": "2", "filled_qty": "1",
            "limit_price": "1.00", "filled_avg_price": "0.95", "status": "partially_filled",
        }

        def send(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
            self.assertEqual(request.get_method(), "GET")
            if request.full_url.endswith("/account"):
                return self.send(request, timeout)
            self.assertEqual(
                request.full_url, ORIGIN + "/v2/orders:by_client_order_id?client_order_id=" + order_id
            )
            return 200, json.dumps(order).encode()

        probe = OptionsPaperProbe("fixture", transport=send)
        result = probe.order(order_id)
        self.assertEqual((result.state, result.filled, result.limit_cents), ("PARTIAL", 1, 100))
        order["position_intent"] = "sell_to_open"
        with self.assertRaises(PaperProbeError):
            probe.order(order_id)
        order["position_intent"] = "buy_to_open"
        order["filled_avg_price"] = "1.01"
        with self.assertRaises(PaperProbeError):
            probe.order(order_id)
