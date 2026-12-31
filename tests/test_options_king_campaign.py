from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest import TestCase

from scorpion.config import CHANNELS, GUILD_ID
from scorpion.domain import EventKind, RawDiscordMessage, SignalEvent
from scorpion.options_king_campaign import (
    Budget,
    CaptureScope,
    Stage,
    capture_authorized_revision,
    dip_eligible,
    entry_eligible,
    flatten_due,
    futures_candidate,
    paper_account_admitted,
    trim_quantity,
)

NOW = datetime(2026, 12, 17, 16, tzinfo=UTC)
AUTHORS = frozenset({"synthetic-author"})


def signal(expiry: date, side: str = "CALL") -> SignalEvent:
    return SignalEvent(
        "synthetic-event", "synthetic-message", EventKind.ENTRY,
        CHANNELS["options-king"], "synthetic-author", NOW, NOW,
        ticker="QQQ", option_side="CALL" if side == "CALL" else "PUT",
        strike=Decimal("500"), expiry=expiry,
    )


class TestOptionsKing(TestCase):
    def test_capture_scope(self) -> None:
        scope = CaptureScope(AUTHORS, timedelta(seconds=30))

        def raw(channel: str, author: str, delay: int) -> RawDiscordMessage:
            return RawDiscordMessage(
                "synthetic-message", GUILD_ID, channel, author, "synthetic entry",
                NOW, NOW + timedelta(seconds=delay),
            )
        self.assertTrue(scope.admit(raw(CHANNELS["options-king"], "synthetic-author", 2)))
        self.assertFalse(scope.admit(raw(CHANNELS["etf-options"], "synthetic-author", 2)))
        self.assertFalse(scope.admit(raw(CHANNELS["options-king"], "other", 2)))
        self.assertFalse(scope.admit(raw(CHANNELS["options-king"], "synthetic-author", 31)))
        seen: set[str] = set()

        def append(message: RawDiscordMessage) -> bool:
            if message.revision_id in seen:
                return False
            seen.add(message.revision_id)
            return True

        valid = raw(CHANNELS["options-king"], "synthetic-author", 2)
        self.assertTrue(capture_authorized_revision(valid, scope, append))
        self.assertFalse(capture_authorized_revision(valid, scope, append))
        invalid = raw(CHANNELS["etf-options"], "synthetic-author", 2)
        self.assertFalse(capture_authorized_revision(invalid, scope, append))
        self.assertEqual(len(seen), 1)

    def test_budget(self) -> None:
        b = Budget(Decimal("100000"))
        self.assertEqual(b.total, Decimal("2000"))
        self.assertEqual(b.stage_cap(Stage.ENTRY), Decimal("600"))
        self.assertEqual(b.stage_cap(Stage.DIP), Decimal("800"))
        self.assertEqual(b.stage_cap(Stage.REENTRY), Decimal("600"))
        self.assertEqual(b.contracts(
            Stage.ENTRY, Decimal("2"), ZERO, ZERO, Decimal("1"), Decimal("1000")
        ), 2)
        self.assertEqual(b.contracts(
            Stage.DIP, Decimal("2"), ZERO, Decimal("1950"), ZERO, Decimal("1000")
        ), 0)

    def test_expiry_and_futures(self) -> None:
        self.assertFalse(entry_eligible(signal(date(2026, 12, 17)), AUTHORS))
        event = signal(date(2026, 12, 18), "PUT")
        self.assertTrue(entry_eligible(event, AUTHORS))
        self.assertIsNone(futures_candidate(event, AUTHORS, directional_confirmed=False))
        candidate = futures_candidate(event, AUTHORS, directional_confirmed=True)
        assert candidate is not None
        self.assertEqual((candidate.root, candidate.direction, candidate.authority),
                         ("MNQ", -1, "RESEARCH_ONLY"))

    def test_lifecycle(self) -> None:
        self.assertTrue(dip_eligible(Decimal("2"), Decimal("1.7")))
        self.assertFalse(dip_eligible(Decimal("2"), Decimal("1.71")))
        self.assertEqual(trim_quantity(5), 2)
        self.assertEqual(trim_quantity(1), 0)
        self.assertTrue(flatten_due(NOW, NOW + timedelta(minutes=5), swing_confirmed=False))
        self.assertFalse(flatten_due(NOW, NOW + timedelta(minutes=5), swing_confirmed=True))
        self.assertFalse(flatten_due(NOW, NOW + timedelta(minutes=6), swing_confirmed=False))

    def test_pin(self) -> None:
        account: dict[str, object] = {
            "id": "synthetic", "status": "ACTIVE", "currency": "USD",
            "trading_blocked": False, "account_blocked": False, "options_trading_level": 3,
            "options_approved_level": 3,
        }
        self.assertTrue(paper_account_admitted(account, "synthetic"))
        self.assertFalse(paper_account_admitted(account, "other"))
        account["options_trading_level"] = 2
        self.assertFalse(paper_account_admitted(account, "synthetic"))


ZERO = Decimal("0")
