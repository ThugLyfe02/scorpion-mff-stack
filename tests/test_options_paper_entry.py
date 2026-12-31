from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.config import CHANNELS
from scorpion.domain import EventKind, SignalEvent
from scorpion.options_paper_entry import EntryQuote, prepare_entry
from scorpion.options_paper_ledger import OptionPaperLedger
from scorpion.options_paper_probe import AccountEvidence, VerifiedContract

NOW = datetime(2026, 12, 17, 16, tzinfo=UTC)
SYMBOL = "QQQ261218C00500000"
AUTHORS = frozenset({"fixture"})


class TestEntryBridge(TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = OptionPaperLedger(Path(temporary.name) / "paper.db", "fixture", 200_000)
        self.contract = VerifiedContract(
            SYMBOL, "QQQ", date(2026, 12, 18), "call", Decimal(500), "fixture",
        )
        self.account = AccountEvidence("fixture", Decimal(100000), Decimal(20000), "fixture")

    def event(self, event_id: str = "event") -> SignalEvent:
        return SignalEvent(
            event_id, "message", EventKind.ENTRY, CHANNELS["options-king"], "fixture",
            NOW, NOW, ticker="QQQ", option_side="CALL", strike=Decimal(500),
            expiry=date(2026, 12, 18),
        )

    def prepare(self, event: SignalEvent, quote: EntryQuote) -> str | None:
        return prepare_entry(
            event, AUTHORS, self.contract, self.account, quote, self.ledger, now=NOW,
            max_signal_age=timedelta(seconds=30), max_quote_age=timedelta(seconds=3),
            max_fee_cents_per_contract=100,
        )

    def test_exact_metadata_duplicate_and_revision(self) -> None:
        quote = EntryQuote(SYMBOL, NOW, 200)
        client_id = self.prepare(self.event(), quote)
        self.assertIsNotNone(client_id)
        self.assertEqual(self.prepare(self.event(), quote), client_id)
        self.assertEqual(self.ledger.summary()["reserved_cents"], 40_200)
        with self.assertRaises(ValueError):
            self.prepare(self.event("edited-event"), quote)
        self.assertEqual(self.ledger.summary()["intents"], 1)

    def test_stale_quote_and_mismatched_contract(self) -> None:
        stale = EntryQuote(SYMBOL, NOW - timedelta(seconds=4), 200)
        self.assertIsNone(self.prepare(self.event(), stale))
        other = EntryQuote("QQQ261218P00500000", NOW, 200)
        self.assertIsNone(self.prepare(self.event(), other))
        self.account = AccountEvidence("wrong", Decimal(100000), Decimal(20000), "fixture")
        self.assertIsNone(self.prepare(self.event(), EntryQuote(SYMBOL, NOW, 200)))
        self.assertEqual(self.ledger.summary()["intents"], 0)
