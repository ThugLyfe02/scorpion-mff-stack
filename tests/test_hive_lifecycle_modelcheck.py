from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from scorpion import hive_lifecycle_modelcheck as model
from scorpion.hive_paper_audit import Audit, Event, Intent, Observation, State, audit


class LifecycleModelcheckTests(unittest.TestCase):
    def test_language_distinguishes_full_fill_cancel_race(self) -> None:
        words = model.language(2)
        self.assertEqual(words[("A", "C", "F2")], model.Expected(State.FILLED, 2))
        self.assertNotIn(("A", "C", "F2", "X"), words)
        self.assertEqual(words[("A", "F1", "C", "X")], model.Expected(State.CANCELLED, 1))
        self.assertEqual(words[("A", "C", "F1", "X")], model.Expected(State.CANCELLED, 1))
        self.assertNotIn(("A", "F2", "C"), words)

    def test_independent_reason_and_first_invalid_prefix(self) -> None:
        words = model.language(2)
        for word, expected in (
            (("F1", "A"), ("INVALID_TRANSITION", 0, model.Expected(State.PLANNED, 0))),
            (("A", "F1", "F2"), ("OVERFILL", 2, model.Expected(State.OPEN, 1))),
            (("R", "A"), ("NEW_EVENT_AFTER_TERMINAL", 1, model.Expected(State.REJECTED, 0))),
            (("A", "C"), ("UNRESOLVED_ORDER", 2, model.Expected(State.CANCEL_PENDING, 0))),
        ):
            with self.subTest(word=word):
                self.assertEqual(model.expectation(word, 2, words), expected)

    def test_exhaustive_domain_and_pinned_transcript(self) -> None:
        report = model.run()
        self.assertEqual(report["total"], 39216)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["passed"], 39216)
        self.assertEqual(report["expected_reason_counts"], {
            "INVALID_TRANSITION": 30971, "MATCHED": 13,
            "NEW_EVENT_AFTER_TERMINAL": 6706, "OVERFILL": 1517, "UNRESOLVED_ORDER": 9,
        })
        self.assertEqual(report["transcript_sha256"],
                         "98776686b8aeba4961912deaa1c1c0cefba01af8f3dc381f0369214b67b03703")
        self.assertEqual(report["external_readiness"], "NOT_TESTED")

    def test_mutated_audit_detected_and_witness_retained(self) -> None:
        def mutated(
            intents: tuple[Intent, ...], events: tuple[Event, ...],
            snapshot: tuple[Observation, ...],
        ) -> Audit:
            actual = audit(intents, events, snapshot)
            if actual.reason == "INVALID_TRANSITION":
                return replace(actual, disposition="MATCHED_SYNTHETIC", reason="MATCHED")
            return actual

        with patch.object(model, "audit", side_effect=mutated), patch.object(model, "DEPTH", 2):
            report = model.run()
        self.assertNotEqual(report["failed"], 0)
        self.assertTrue(report["failure_witnesses"])

    def test_domain_bounds(self) -> None:
        for quantity in (True, 0, 3):
            with self.assertRaises(ValueError):
                model.language(quantity)
        with self.assertRaises(ValueError):
            model.compositions(3)


if __name__ == "__main__":
    unittest.main()
