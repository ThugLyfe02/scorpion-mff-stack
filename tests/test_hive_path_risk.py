from unittest import TestCase

from scorpion.hive_path_risk import (
    Drawdown,
    EquityMark,
    Reprice,
    drawdown,
    run_synthetic,
    scenario_pnl,
)


class TestPathRisk(TestCase):
    def test_distinct_absolute_and_relative_peaks(self) -> None:
        marks = tuple(EquityMark(i, n) for i, n in enumerate((100, 50, 1000, 600)))
        self.assertEqual(drawdown((0, 1, 2, 3), marks), Drawdown(4, 0, 400, "1/2"))

    def test_missing_path_never_becomes_complete(self) -> None:
        result = drawdown((1, 2), (EquityMark(1, 100), EquityMark(2, None)))
        self.assertEqual(result, Drawdown(2, 1, None, None))

    def test_duplicate_clock_refused(self) -> None:
        with self.assertRaises(ValueError):
            drawdown((1, 1), (EquityMark(1, 100), EquityMark(1, 90)))

    def test_exact_signed_scenario(self) -> None:
        result = scenario_pnl(("a", "b"), (
            Reprice("a", 1, 100, 60, 100), Reprice("b", -1, 100, 80, 100),
        ))
        self.assertEqual(result["pnl_cents"], -2000)
        self.assertEqual(result["gross_adverse_cents"], 4000)

    def test_missing_reprice_blocks_aggregate(self) -> None:
        result = scenario_pnl(("a",), (Reprice("a", 1, 100, None, 100),))
        self.assertIsNone(result["pnl_cents"])

    def test_wrong_roster_refused(self) -> None:
        with self.assertRaises(ValueError):
            scenario_pnl(("a", "b"), (Reprice("a", 1, 100, 80, 100),))

    def test_report(self) -> None:
        self.assertTrue(run_synthetic()["passed"])
