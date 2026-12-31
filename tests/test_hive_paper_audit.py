from itertools import permutations
from unittest import TestCase

from scorpion.hive_paper_audit import Action, Event, Intent, Observation, State, audit


def event(seq: int, action: Action, quantity: int = 0, event_id: str = "") -> Event:
    return Event(seq, event_id or str(seq), "synthetic-order", action, quantity)


class TestPaperAudit(TestCase):
    intents = (Intent("synthetic-order", 5),)
    filled = (Observation("synthetic-order", State.FILLED, 5),)
    cancelled = (Observation("synthetic-order", State.CANCELLED, 2),)

    def test_cancel_race_partial_fill_and_exact_retry(self) -> None:
        events = (
            event(1, Action.ACCEPT),
            event(2, Action.CANCEL_REQUEST),
            event(3, Action.FILL, 2),
            event(4, Action.FILL, 2, "3"),
            event(5, Action.CANCEL_CONFIRMED),
        )
        result = audit(self.intents, events, self.cancelled)
        self.assertEqual(result.disposition, "MATCHED_SYNTHETIC")
        self.assertEqual((result.processed, result.duplicates), (5, 1))
        self.assertEqual(result.authority, "SYNTHETIC_REVIEW_ONLY")
        self.assertEqual(result, audit(self.intents, events, self.cancelled))

    def test_late_fill_after_cancel_blocks(self) -> None:
        events = (
            event(1, Action.ACCEPT), event(2, Action.CANCEL_REQUEST),
            event(3, Action.CANCEL_CONFIRMED), event(4, Action.FILL, 2),
        )
        self.assertEqual(
            audit(self.intents, events, self.cancelled).reason, "NEW_EVENT_AFTER_TERMINAL",
        )

    def test_conflicting_retry(self) -> None:
        events = (
            event(1, Action.ACCEPT), event(2, Action.FILL, 2),
            event(3, Action.FILL, 3, "2"),
        )
        self.assertEqual(
            audit(self.intents, events, self.filled).reason, "CONFLICTING_EVENT_ID",
        )

    def test_overfill(self) -> None:
        events = (event(1, Action.ACCEPT), event(2, Action.FILL, 6))
        self.assertEqual(audit(self.intents, events, self.filled).reason, "OVERFILL")

    def test_gap_and_missing_terminal(self) -> None:
        accept = event(1, Action.ACCEPT)
        self.assertEqual(
            audit(self.intents, (accept, event(3, Action.FILL, 5)), self.filled).reason,
            "SEQUENCE_GAP_OR_REORDER",
        )
        self.assertEqual(audit(self.intents, (accept,), self.filled).reason, "UNRESOLVED_ORDER")

    def test_snapshot_disagreement_and_roster(self) -> None:
        events = (event(1, Action.ACCEPT), event(2, Action.FILL, 5))
        for snapshot, reason in (
            (self.cancelled, "SNAPSHOT_STATE_MISMATCH"),
            ((), "SNAPSHOT_ROSTER_MISMATCH"),
            (self.filled * 2, "DUPLICATE_SNAPSHOT_ORDER"),
        ):
            self.assertEqual(audit(self.intents, events, snapshot).reason, reason)

    def test_unknown_order(self) -> None:
        foreign = Event(1, "x", "unknown", Action.ACCEPT)
        self.assertEqual(audit(self.intents, (foreign,), ()).reason, "UNKNOWN_ORDER")

    def test_all_permutations_cancel_race(self) -> None:
        # Exactly two valid arrival histories: partial fill before or during cancellation.
        actions = (Action.ACCEPT, Action.FILL, Action.CANCEL_REQUEST, Action.CANCEL_CONFIRMED)
        valid = 0
        for ordering in permutations(actions):
            events = tuple(
                event(i, action, 2 if action == Action.FILL else 0)
                for i, action in enumerate(ordering, 1)
            )
            if audit(self.intents, events, self.cancelled).disposition == "MATCHED_SYNTHETIC":
                valid += 1
        self.assertEqual(valid, 2)

    def test_full_fill_during_cancel_request(self) -> None:
        events = (
            event(1, Action.ACCEPT), event(2, Action.CANCEL_REQUEST), event(3, Action.FILL, 5),
        )
        self.assertEqual(audit(self.intents, events, self.filled).reason, "MATCHED")

    def test_digest_covers_invalid_transcript_tail(self) -> None:
        bad = (event(1, Action.FILL, 2),)
        a = audit(self.intents, bad, self.filled)
        b = audit(self.intents, (*bad, event(2, Action.ACCEPT)), self.filled)
        self.assertEqual(a.reason, b.reason)
        self.assertNotEqual(a.evidence_digest, b.evidence_digest)

    def test_malformed_quantities_and_duplicate_intents(self) -> None:
        with self.assertRaises(ValueError):
            Intent("x", True)
        with self.assertRaises(ValueError):
            event(1, Action.CANCEL_REQUEST, 1)
        with self.assertRaises(ValueError):
            audit(self.intents * 2, (), ())
