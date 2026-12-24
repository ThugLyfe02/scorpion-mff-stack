from dataclasses import replace
from unittest import TestCase

from scorpion.hive_research_review import (
    Cohort,
    Exposure,
    Pair,
    Window,
    review_exposure,
    review_pairs,
    run_synthetic,
)


class TestResearchReview(TestCase):
    window = Window(0, 10, 20, 30, 40, 5)
    pair = Pair("a", 21, 20, 32, 100, 200, 5, 15)

    def test_costed_complete_pair(self) -> None:
        result = review_pairs(self.window, (("a", 21),), (self.pair,), 100)
        self.assertEqual(result, Cohort(1, 1, 0, 0, "90", "90", "90"))

    def test_missing_and_late_preserve_denominator(self) -> None:
        late = replace(self.pair, key="b", outcome_received_at=41)
        result = review_pairs(self.window, (("a", 21), ("b", 21)), (self.pair, late), 100)
        self.assertEqual(result, Cohort(2, 1, 1, 0, "-5", "95", None))

    def test_training_receipt_after_embargo_refused(self) -> None:
        training = Pair("train", 5, 4, 16, 0, 1, 0, 0)
        with self.assertRaises(ValueError):
            review_pairs(self.window, (("train", 5), ("a", 21)), (training, self.pair), 100)

    def test_future_features_refused(self) -> None:
        with self.assertRaises(ValueError):
            replace(self.pair, features_known_at=22)

    def test_missing_rows_and_embargo_decisions_refused(self) -> None:
        with self.assertRaises(ValueError):
            review_pairs(self.window, (("a", 21), ("x", 22)), (self.pair,), 100)
        gap = Pair("gap", 15, 14, None, None, None, 0, 0)
        with self.assertRaises(ValueError):
            review_pairs(self.window, (("a", 21), ("gap", 15)), (self.pair, gap), 100)

    def test_gross_not_hidden_by_offsetting_exposures(self) -> None:
        result = review_exposure(
            (Exposure("x", "g", 100), Exposure("y", "g", -100)), (("g", -100),),
        )
        self.assertEqual(result["gross_cents"], 200)
        self.assertEqual(result["net_cents"], 0)
        self.assertEqual(result["linear_shock_cents"], "0")

    def test_missing_shock_and_duplicate_positions_refused(self) -> None:
        position = Exposure("x", "g", 100)
        for positions, shocks in (
            ((position,), ()),
            ((position, position), (("g", 0),)),
            ((position,), (("g", 0), ("g", 1))),
        ):
            with self.assertRaises(ValueError):
                review_exposure(positions, shocks)

    def test_exact_fractional_shock(self) -> None:
        result = review_exposure((Exposure("x", "g", 1),), (("g", -1),))
        self.assertEqual(result["linear_shock_cents"], "-1/10000")

    def test_synthetic_report(self) -> None:
        report = run_synthetic()
        self.assertTrue(report["passed"])
        self.assertEqual(report, run_synthetic())
        self.assertEqual(report["external_readiness"], "NOT_TESTED")
