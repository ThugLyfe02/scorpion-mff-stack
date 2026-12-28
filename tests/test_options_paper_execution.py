import hashlib
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.fail_safe_control import NoTradeSafetyLatch
from scorpion.options_paper_execution import (
    OPTIONS_EXECUTION_COMPONENT,
    DispatchPermit,
    OptionsPaperExecution,
)
from scorpion.options_paper_history import HistoryApproval, zero_fill_history
from scorpion.options_paper_ledger import Intent, OptionPaperLedger
from scorpion.options_paper_probe import ORIGIN, PaperProbeError
from scorpion.provenance import canonical_json, stable_hash

NOW = datetime(2026, 12, 17, 15, tzinfo=UTC)
SYMBOL = "QQQ261218C00500000"
BROKER = "00000000-0000-4000-8000-000000000001"


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[no-untyped-def]
        return NOW if tz is None else NOW.astimezone(tz)


class TestOptionsExecution(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "paper.db"
        self.ledger = OptionPaperLedger(self.path, "fixture", 200_000)
        self.ledger.register_call("call", SYMBOL, 10_000_000)
        self.intent = Intent("call", "entry", "ENTRY", 2, 100, 100)
        self.client = self.ledger.prepare(self.intent)
        self.ledger.review(self.client, "review-fixture")
        self.key = Ed25519PrivateKey.generate()
        self.account = {
            "id": "fixture", "currency": "USD", "status": "ACTIVE",
            "trading_blocked": False, "account_blocked": False,
            "trade_suspended_by_user": False, "options_trading_level": 3,
            "options_approved_level": 3, "equity": "100000",
            "options_buying_power": "50000",
        }
        self.contract = {
            "symbol": SYMBOL, "underlying_symbol": "QQQ", "root_symbol": "QQQ",
            "status": "active", "tradable": True, "size": "100", "multiplier": "100",
            "expiration_date": "2026-12-18", "type": "call", "strike_price": "500",
        }
        self.orders: list[dict[str, object]] = []
        self.positions: list[dict[str, object]] = []
        self.mutations: list[tuple[str, str, object]] = []
        self.fail_mutation = False
        self.is_open = True
        env = patch.dict("os.environ", {
            "SCORPION_OPTIONS_ALPACA_PAPER_KEY": "fixture-key",
            "SCORPION_OPTIONS_ALPACA_PAPER_SECRET": "fixture-secret",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        clock = patch("scorpion.options_paper_execution.datetime", FixedDateTime)
        clock.start()
        self.addCleanup(clock.stop)
        self.latch = NoTradeSafetyLatch(Path(tmp.name) / "latch.db")
        self.latch.clear_no_trade(OPTIONS_EXECUTION_COMPONENT, operator="fixture", reason="test")
        self.execution = OptionsPaperExecution(
            self.ledger, self.key.public_key().public_bytes_raw(), latch=self.latch,
            transport=self.send,
        )

    def sign(self, permit: DispatchPermit) -> DispatchPermit:
        return replace(permit, signature=self.key.sign(canonical_json(permit.payload()).encode()))

    def permit(self, operation: str = "SUBMIT") -> DispatchPermit:
        _, digest = self.ledger.execution_view()
        return self.sign(DispatchPermit(
            "fixture", self.client, operation, digest,
            stable_hash(self.latch.state(OPTIONS_EXECUTION_COMPONENT)),
            NOW, NOW + timedelta(seconds=20), b"",
        ))

    def order(self, state: str = "new", filled: str = "0") -> dict[str, object]:
        return {
            "client_order_id": self.client, "id": BROKER, "asset_class": "us_option",
            "symbol": SYMBOL, "type": "limit", "time_in_force": "day",
            "side": "buy", "position_intent": "buy_to_open", "extended_hours": False,
            "order_class": "simple", "qty": "2", "filled_qty": filled,
            "limit_price": "1.00", "filled_avg_price": "0.99", "status": state,
        }

    def send(self, request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
        self.assertTrue(request.full_url.startswith(ORIGIN + "/v2/"))
        self.assertEqual(timeout, 3.0)
        path = request.full_url.removeprefix(ORIGIN)
        method = request.get_method()
        if method != "GET":
            self.assertEqual(self.ledger.summary()["unknown"], 1)
            self.mutations.append((method, path, None if request.data is None
                                   else json.loads(request.data)))
            if self.fail_mutation:
                raise TimeoutError("synthetic lost response")
            return (201 if method == "POST" else 204), b""
        data: object
        if path == "/v2/account":
            data = self.account
        elif path == "/v2/options/contracts/" + SYMBOL:
            data = self.contract
        elif path == "/v2/clock":
            data = {"is_open": self.is_open, "timestamp": NOW.isoformat()}
        elif path.startswith("/v2/orders:by_client_order_id"):
            if not self.orders:
                return 404, b""
            data = self.orders[0]
        elif path == "/v2/orders?status=all&limit=500&nested=false":
            data = self.orders
        elif path == "/v2/orders?status=open&limit=500&nested=false":
            data = [x for x in self.orders if x["status"] in ("new", "partially_filled")]
        elif path == "/v2/positions":
            data = self.positions
        else:
            raise AssertionError(path)
        return 200, json.dumps(data).encode()

    def test_submit_cancel_reconcile(self) -> None:
        permit = self.permit()
        self.execution.dispatch(permit)
        self.assertEqual(self.mutations, [("POST", "/v2/orders", {
            "symbol": SYMBOL, "qty": "2", "type": "limit", "side": "buy",
            "time_in_force": "day", "position_intent": "buy_to_open",
            "extended_hours": False, "client_order_id": self.client, "limit_price": "1.00",
        })])
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(permit)
        self.orders = [self.order()]
        self.assertTrue(self.execution.reconcile(self.client))
        self.execution.dispatch(self.permit("CANCEL"))
        self.assertEqual(self.mutations[-1], ("DELETE", "/v2/orders/" + BROKER, None))
        self.orders = [self.order("canceled")]
        self.assertTrue(self.execution.reconcile(self.client))
        self.assertEqual(self.ledger.summary()["reserved_cents"], 0)

    def test_loss_and_404_never_release_or_retry(self) -> None:
        permit = self.permit()
        self.fail_mutation = True
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(permit)
        with self.assertRaises(PaperProbeError):
            self.execution.reconcile(self.client)
        self.assertEqual(self.ledger.summary()["reserved_cents"], 20_200)
        reopened = OptionPaperLedger(self.path, "fixture", 200_000)
        self.assertEqual(reopened.summary()["unknown"], 1)
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.assertEqual(len(self.mutations), 1)

    def test_tamper_expiry_and_foreign_account(self) -> None:
        permit = self.permit()
        for invalid in (
            replace(permit, operation="CANCEL"),
            replace(permit, signature=b"x" * 64),
            self.sign(replace(permit, account="other")),
            self.sign(replace(permit, expires_at=NOW)),
            self.sign(replace(permit, expires_at=NOW + timedelta(seconds=31))),
        ):
            with self.assertRaises(PaperProbeError):
                self.execution.dispatch(invalid)
        self.assertEqual(self.mutations, [])
        self.assertEqual(self.ledger.summary()["unknown"], 0)

    def test_foreign_orders_and_positions_block(self) -> None:
        self.orders = [dict(self.order(), client_order_id="external-id")]
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.orders = []
        self.positions = [{"asset_class": "us_option", "side": "long",
                           "symbol": SYMBOL, "qty": "1"}]
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.assertEqual(self.mutations, [])

    def test_suspended_closed_and_insufficient_buying_power(self) -> None:
        self.account["trade_suspended_by_user"] = True
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.account["trade_suspended_by_user"] = False
        self.is_open = False
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.is_open = True
        self.account["options_buying_power"] = "1"
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.assertEqual(self.mutations, [])

    def test_stale_book_and_atomic_claim_race(self) -> None:
        permit = self.permit()
        self.ledger.register_call("another", SYMBOL, 10_000_000)
        self.ledger.prepare(Intent("another", "entry2", "ENTRY", 1, 100, 0))
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(permit)
        _, commitment = self.ledger.execution_view()

        def claim(n: int) -> bool:
            try:
                self.ledger.claim_dispatch(self.client, "SUBMIT", commitment, str(n) * 64)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(claim, (1, 2))), 1)
        self.assertEqual(self.ledger.summary()["unknown"], 1)

    def test_partial_cancel_retains_filled_inventory(self) -> None:
        self.execution.dispatch(self.permit())
        self.orders = [self.order("partially_filled", "1")]
        self.positions = [{"asset_class": "us_option", "side": "long",
                           "symbol": SYMBOL, "qty": "1"}]
        self.execution.reconcile(self.client)
        self.execution.dispatch(self.permit("CANCEL"))
        self.orders = [self.order("canceled", "1")]
        self.execution.reconcile(self.client)
        self.assertEqual(self.ledger.summary()["reserved_cents"], 10_100)

    def test_missing_complete_history_blocks(self) -> None:
        self.execution.dispatch(self.permit())
        self.orders = [self.order("filled", "2")]
        self.execution.reconcile(self.client)
        self.ledger.prepare(Intent("call", "exit", "CLOSE", 2, 100, 0))
        self.client = "ok-" + hashlib.sha256(b"exit").hexdigest()[:40]
        self.ledger.review(self.client, "operator-exit")
        self.orders = []
        self.positions = [{"asset_class": "us_option", "side": "long",
                           "symbol": SYMBOL, "qty": "2"}]
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.assertEqual(len(self.mutations), 1)

    def test_unarmed_and_tripped_latch_blocks(self) -> None:
        self.latch.trip_no_trade(OPTIONS_EXECUTION_COMPONENT, reason="test kill switch")
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.assertEqual(self.mutations, [])
        self.assertEqual(self.ledger.summary()["unknown"], 0)

    def test_latch_closure_after_claim_never_transmits(self) -> None:
        claim = self.ledger.claim_dispatch

        def close_after_claim(*args):  # type: ignore[no-untyped-def]
            claim(*args)
            self.latch.trip_no_trade(OPTIONS_EXECUTION_COMPONENT, reason="in flight race")

        with (
            patch.object(self.ledger, "claim_dispatch", side_effect=close_after_claim),
            self.assertRaises(PaperProbeError),
        ):
            self.execution.dispatch(self.permit())
        self.assertEqual(self.mutations, [])
        self.assertEqual(self.ledger.summary()["unknown"], 1)

    def test_rearm_invalidates_prior_permit(self) -> None:
        permit = self.permit()
        self.latch.trip_no_trade(OPTIONS_EXECUTION_COMPONENT, reason="test trip")
        self.latch.clear_no_trade(OPTIONS_EXECUTION_COMPONENT, operator="fixture", reason="new")
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(permit)
        self.assertEqual(self.mutations, [])

    def legacy_order(self) -> dict[str, object]:
        return dict(self.order("canceled"), id="00000000-0000-4000-8000-000000000002",
                    client_order_id="previous-canceled-order")

    def history_approval(self) -> HistoryApproval:
        digest, count = zero_fill_history(self.orders)
        approval = HistoryApproval("fixture", digest, count, NOW, b"")
        return replace(approval, signature=self.key.sign(canonical_json(approval.payload()).encode()))

    def test_signed_zero_fill_opening_history_is_immutable(self) -> None:
        self.orders = [self.legacy_order()]
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        approval = self.history_approval()
        with self.assertRaises(PaperProbeError):
            self.execution.admit_opening_history(replace(approval, signature=b"x" * 64))
        self.execution.admit_opening_history(approval)
        self.assertEqual(self.ledger.history_pin(), (approval.history_sha256, 1))
        self.orders[0]["limit_price"] = "1.01"
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(self.permit())
        self.orders = [self.legacy_order()]
        self.execution.dispatch(self.permit())
        self.assertEqual(len(self.mutations), 1)
        with self.assertRaises(ValueError):
            self.ledger.pin_opening_history("c" * 64, 1)

    def test_partial_legacy_or_working_order_is_never_eligible(self) -> None:
        self.orders = [dict(self.legacy_order(), filled_qty="1")]
        with self.assertRaises(PaperProbeError):
            self.history_approval()
        self.orders = [dict(self.legacy_order(), status="new")]
        with self.assertRaises(PaperProbeError):
            self.history_approval()

    def test_opening_history_approval_does_not_override_positions(self) -> None:
        self.orders = [self.legacy_order()]
        self.positions = [{"asset_class": "us_option", "side": "long",
                           "symbol": SYMBOL, "qty": "1"}]
        with self.assertRaises(PaperProbeError):
            self.execution.admit_opening_history(self.history_approval())
        self.assertEqual(self.ledger.history_pin()[1], 0)

    def test_restart_after_partial_fill_and_cancel_replay(self) -> None:
        """Restart the ledger/dispatcher at both durable ambiguity boundaries."""
        self.execution.dispatch(self.permit())
        self.orders = [self.order("partially_filled", "1")]
        self.positions = [{"asset_class": "us_option", "side": "long",
                           "symbol": SYMBOL, "qty": "1"}]
        self.ledger = OptionPaperLedger(self.path, "fixture", 200_000)
        self.execution = OptionsPaperExecution(
            self.ledger, self.key.public_key().public_bytes_raw(), latch=self.latch,
            transport=self.send,
        )
        self.assertTrue(self.execution.reconcile(self.client))
        self.assertFalse(self.execution.reconcile(self.client))
        self.assertEqual(self.ledger.summary()["reserved_cents"], 20_200)
        permit = self.permit("CANCEL")
        self.fail_mutation = True
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(permit)
        self.ledger = OptionPaperLedger(self.path, "fixture", 200_000)
        self.execution = OptionsPaperExecution(
            self.ledger, self.key.public_key().public_bytes_raw(), latch=self.latch,
            transport=self.send,
        )
        self.assertEqual(self.ledger.summary()["unknown"], 1)
        with self.assertRaises(PaperProbeError):
            self.execution.dispatch(permit)
        self.orders = [self.order("canceled", "1")]
        self.assertTrue(self.execution.reconcile(self.client))
        self.assertFalse(self.execution.reconcile(self.client))
        self.assertEqual(self.ledger.summary()["reserved_cents"], 10_100)
        self.assertEqual(len(self.mutations), 2)
