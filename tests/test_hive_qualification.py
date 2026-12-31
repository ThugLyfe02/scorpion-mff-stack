from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from scorpion.hive_counterfactual import DelayResult
from scorpion.hive_qualification import (
    MODULES,
    Check,
    main,
    regression_ids,
    run_qualification,
    summarize_synthetic,
)


class TestQualification(TestCase):
    def test_all_eight_modules(self) -> None:
        result = run_qualification()
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["total"], 61)
        self.assertEqual(result["passed"], result["total"])
        self.assertEqual(result["authority"], "SYNTHETIC_REVIEW_ONLY")
        self.assertEqual(result["external_readiness"], "NOT_TESTED")
        modules = result["modules"]
        self.assertIsInstance(modules, dict)
        self.assertEqual(set(modules), set(MODULES))

    def test_deterministic_report(self) -> None:
        self.assertEqual(run_qualification(), run_qualification())

    def test_mixed_cohort_never_reports_partial_mean(self) -> None:
        marks = (
            DelayResult("a", 0, Decimal("10"), "QUOTE_MARK_ONLY"),
            DelayResult("b", 0, None, "MISSING_QUOTE"),
        )
        result = summarize_synthetic((("a", "regime"), ("b", "regime")), marks)[0]
        self.assertEqual((result.total, result.known, result.mean), (2, 1, None))

    def test_reject_impossible_marks(self) -> None:
        for mark, status in (
            (Decimal("NaN"), "QUOTE_MARK_ONLY"),
            (Decimal("1"), "MISSING_QUOTE"),
            (None, "QUOTE_MARK_ONLY"),
        ):
            with self.assertRaises(ValueError):
                summarize_synthetic((("a", "regime"),), (DelayResult("a", 0, mark, status),))

    def test_missing_and_duplicate_roster(self) -> None:
        mark = DelayResult("a", 0, Decimal("1"), "QUOTE_MARK_ONLY")
        for roster, marks in (
            ((("a", "x"), ("a", "y")), (mark,)),
            ((("a", "x"),), (mark, mark)),
            ((("b", "x"),), (mark,)),
        ):
            with self.assertRaises(ValueError):
                summarize_synthetic(roster, marks)

    def test_failed_check_emits_review_identifier(self) -> None:
        failure = Check("TEMPEST", "gap", "BLOCKED", "MATCHED")
        self.assertEqual(len(regression_ids((failure,))), 1)
        self.assertEqual(regression_ids((failure,)), regression_ids((failure,)))

    def test_cli_fails_closed(self) -> None:
        with (
            patch("scorpion.hive_qualification.run_qualification", return_value={"failed": 1}),
            patch("builtins.print"),
            self.assertRaises(SystemExit) as exc,
        ):
            main()
        self.assertEqual(exc.exception.code, 1)
