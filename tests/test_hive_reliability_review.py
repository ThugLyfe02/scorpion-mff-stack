from __future__ import annotations

import unittest

from scorpion.hive_reliability_review import Observation, Plan, review

PLAN = Plan(100, 10, 4, 2, 750_000)


def observation(slot: int, state: str = "HEALTHY", delay: int = 1) -> Observation:
    return Observation(slot, 100 + slot * 10 + delay, state, f"{slot:064x}")


class ReliabilityReviewTests(unittest.TestCase):
    def test_complete_target_met_without_uptime_claim(self) -> None:
        report = review(PLAN, tuple(observation(i) for i in range(4)), as_of_ns=132)
        self.assertEqual(report["disposition"], "OBSERVATION_TARGET_MET")
        self.assertIs(report["continuous_uptime_verified"], False)
        self.assertIs(report["authorizes_service_action"], False)

    def test_missing_not_healthy(self) -> None:
        report = review(PLAN, (observation(0), observation(3)), as_of_ns=132)
        self.assertEqual(report["unknown"], 2)
        self.assertEqual(report["healthy_slot_lower_bound"], {"numerator": 1, "denominator": 2})
        self.assertEqual(report["healthy_slot_upper_bound"], {"numerator": 1, "denominator": 1})
        self.assertEqual(report["longest_nonhealthy_slot_run"], 2)
        self.assertEqual(report["disposition"], "INCOMPLETE_REVIEW")

    def test_target_missed_even_with_remaining_unknown(self) -> None:
        report = review(PLAN, (observation(0, "UNHEALTHY"), observation(1, "UNHEALTHY")),
                        as_of_ns=132)
        self.assertEqual(report["disposition"], "TARGET_MISSED")

    def test_explicit_unknown_separate_from_missing(self) -> None:
        report = review(PLAN, (observation(0, "UNKNOWN"), observation(1)), as_of_ns=132)
        self.assertEqual(report["unknown"], 3)
        self.assertEqual(report["missing"], 2)

    def test_no_early_sealing_or_wrong_slots(self) -> None:
        with self.assertRaises(ValueError):
            review(PLAN, (), as_of_ns=131)
        for rows in (
            (observation(4),), (observation(0, delay=3),), (observation(0), observation(0)),
            (observation(0), Observation(1, 110, "HEALTHY", "0" * 64)),
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                review(PLAN, rows, as_of_ns=132)

    def test_order_invariant(self) -> None:
        rows = tuple(observation(i) for i in range(4))
        self.assertEqual(review(PLAN, rows, as_of_ns=132),
                         review(PLAN, tuple(reversed(rows)), as_of_ns=132))

    def test_bounds_and_invalid_state(self) -> None:
        with self.assertRaises(ValueError):
            Plan(100, 10, 4, 10, 750_000)
        with self.assertRaises(ValueError):
            Plan(100, 10, 10081, 2, 750_000)
        with self.assertRaises(ValueError):
            observation(0, "CAPTURING")
        with self.assertRaises(ValueError):
            Observation(True, 100, "HEALTHY", "0" * 64)


if __name__ == "__main__":
    unittest.main()
