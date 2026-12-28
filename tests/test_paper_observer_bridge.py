from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest import TestCase

from scorpion.paper_observer_bridge import compare


class TestObserver(TestCase):
    def setUp(self) -> None:
        self.now = datetime.now(UTC)
        self.native = {"observed_at": self.now.isoformat(), "account": {
            "id": "private-account", "status": "ACTIVE", "currency": "USD",
            "options_trading_level": 3, "options_approved_level": 3,
            "trading_blocked": False, "account_blocked": False, "trade_suspended_by_user": False,
            "cash": "100000", "equity": "100000", "options_buying_power": "100000",
        }, "orders": [], "positions": []}

    def test_redacted_identity_cannot_match_from_balances(self) -> None:
        plugin = deepcopy(self.native)
        plugin["account"].pop("id")
        result = compare(self.native, plugin, now=self.now)
        self.assertEqual(result["blockers"], ["identity_match_unverified"])
        self.assertNotIn("private-account", str(result))
        self.assertFalse(result["authorizes_orders"])

    def test_same_account_and_order_history_diff(self) -> None:
        plugin = deepcopy(self.native)
        self.assertTrue(compare(self.native, plugin, now=self.now)["matched"])
        plugin["orders"] = [{"id": "other", "client_order_id": "test", "symbol": "XYZ",
                             "side": "buy", "status": "canceled", "qty": "1", "filled_qty": "0"}]
        self.assertEqual(compare(self.native, plugin, now=self.now)["blockers"],
                         ["orders_match_unverified"])

    def test_stale_and_float_money_refused(self) -> None:
        plugin = deepcopy(self.native)
        plugin["observed_at"] = (self.now-timedelta(minutes=3)).isoformat()
        plugin["account"]["cash"] = 100000
        result = compare(self.native, plugin, now=self.now)
        self.assertEqual(result["blockers"],
                         ["fresh_pair_unverified", "account_fields_match_unverified"])
