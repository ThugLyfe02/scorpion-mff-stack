from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.options_paper_ledger import Intent, Observation, OptionPaperLedger

SYMBOL = "QQQ261218C00500000"


class TestOptionsPaperLedger(TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "isolated.db"
        self.ledger = OptionPaperLedger(self.path, "test-account", 200_000)
        self.ledger.register_call("call", SYMBOL, 10_000_000)

    def observe(
        self, intent: Intent, state: str, filled: int, ref: str,
        *, account: str = "test-account",
    ) -> bool:
        return self.ledger.observe(Observation(
            account, intent.identity, "broker-" + intent.event_id, ref,
            SYMBOL, "buy" if intent.buy else "sell", intent.quantity,
            intent.premium_cents, filled, state,
        ))

    def test_restart_and_duplicate_economics(self) -> None:
        intent = Intent("call", "initial", "ENTRY", 2, 100, 100)
        client_id = self.ledger.prepare(intent)
        reopened = OptionPaperLedger(self.path, "test-account", 200_000)
        self.assertEqual(reopened.prepare(intent), client_id)
        self.assertEqual(reopened.summary()["reserved_cents"], 20_200)
        with self.assertRaises(ValueError):
            reopened.prepare(Intent("call", "initial", "ENTRY", 3, 100, 100))
        with self.assertRaises(ValueError):
            OptionPaperLedger(self.path, "other-account", 200_000)
        with self.assertRaises(ValueError):
            reopened.register_call("call", SYMBOL, 11_000_000)

    def test_stage_budget_and_no_early_add(self) -> None:
        with self.assertRaises(ValueError):
            self.ledger.prepare(Intent("call", "dip", "DIP", 1, 100, 0))
        with self.assertRaises(ValueError):
            self.ledger.prepare(Intent("call", "entry", "ENTRY", 7, 100, 0))
        valid = Intent("call", "entry", "ENTRY", 3, 100, 0)
        self.ledger.prepare(valid)
        with self.assertRaises(ValueError):
            self.ledger.prepare(Intent("call", "new-entry", "ENTRY", 1, 100, 0))
        self.ledger.review(valid.identity, "review")
        self.assertTrue(self.observe(valid, "PARTIAL", 1, "receipt"))
        self.assertEqual(
            self.ledger.prepare(Intent("call", "dip", "DIP", 1, 100, 0))[:3], "ok-"
        )

    def test_unknown_blocks_and_reconciliation(self) -> None:
        intent = Intent("call", "entry", "ENTRY", 3, 100, 0)
        self.ledger.prepare(intent)
        self.ledger.review(intent.identity, "review")
        self.ledger.uncertainty(intent.identity)
        self.assertEqual(self.ledger.summary()["unknown"], 1)
        with self.assertRaises(ValueError):
            self.ledger.prepare(Intent("call", "dip", "DIP", 1, 100, 0))
        self.assertTrue(self.observe(intent, "PARTIAL", 2, "receipt"))
        self.assertFalse(self.observe(intent, "PARTIAL", 2, "receipt"))
        with self.assertRaises(ValueError):
            self.observe(intent, "PARTIAL", 1, "old-receipt")
        self.assertTrue(self.observe(intent, "CANCELLED", 2, "final"))
        self.assertEqual(self.ledger.summary()["reserved_cents"], 20_000)
        self.assertTrue(self.observe(intent, "CANCELLED", 2, "repeat-final"))
        with self.assertRaises(ValueError):
            self.observe(intent, "FILLED", 3, "conflicting-final")

    def test_only_verified_reviewed_order_and_account(self) -> None:
        intent = Intent("call", "entry", "ENTRY", 1, 100, 0)
        self.ledger.prepare(intent)
        with self.assertRaises(ValueError):
            self.observe(intent, "FILLED", 1, "unreviewed")
        self.ledger.review(intent.identity, "review")
        with self.assertRaises(ValueError):
            self.observe(intent, "FILLED", 1, "foreign", account="foreign")
        with self.assertRaises(ValueError):
            self.ledger.observe(Observation(
                "test-account", intent.identity, "broker", "wrong-limit",
                SYMBOL, "buy", 1, 101, 1, "FILLED",
            ))
        self.assertEqual(self.ledger.summary()["terminal"], 0)

    def test_no_oversell_even_across_working_orders(self) -> None:
        buy = Intent("call", "entry", "ENTRY", 3, 100, 0)
        self.ledger.prepare(buy)
        self.ledger.review(buy.identity, "review")
        self.observe(buy, "FILLED", 3, "filled")
        trim = Intent("call", "trim", "TRIM", 2, 120, 0)
        self.ledger.prepare(trim)
        with self.assertRaises(ValueError):
            self.ledger.prepare(Intent("call", "close", "CLOSE", 2, 120, 0))
        self.ledger.review(trim.identity, "review-trim")
        self.observe(trim, "CANCELLED", 1, "trim-cancel")
        self.ledger.prepare(Intent("call", "close", "CLOSE", 2, 120, 0))

    def test_atomic_portfolio_cap(self) -> None:
        path = Path(self.tmp.name) / "concurrent.db"
        ledger = OptionPaperLedger(path, "test-account", 40_000)
        for label in ("a", "b"):
            ledger.register_call(label, SYMBOL, 10_000_000)

        def reserve(label: str) -> bool:
            try:
                ledger.prepare(Intent(label, label, "ENTRY", 3, 100, 0))
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sum(executor.map(reserve, ("a", "b"))), 1)
        self.assertEqual(ledger.summary()["reserved_cents"], 30_000)
