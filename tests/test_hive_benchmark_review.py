from __future__ import annotations

import unittest
from copy import deepcopy
from typing import cast

from scorpion.hive_benchmark_review import digest, review
from scorpion.hive_matched_benchmark import BASELINE, EXPECTED_MATRIX_SHA256, LIMIT_NS, summarize

REVISION = "a" * 40


def fixture() -> dict[str, object]:
    report = {
        "schema": "hive-matched-benchmark-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED", "baseline_revision": BASELINE,
        "candidate_revision": REVISION, "workload_sha256": EXPECTED_MATRIX_SHA256,
        "python": "3.13.18", "platform": "Linux", "machine": "x86_64",
        "logical_cpu_count": 4, "pair_order": ["AB", "BA"] * 4,
        "sample_limit_ns": LIMIT_NS, "measurements": summarize(((100, 130),) * 8),
        "statistical_significance_verified": False, "result": "MATCHED_SYNTHETIC_WORKLOAD",
    }
    return {**report, "report_sha256": digest(report)}


def rehash(report: dict[str, object]) -> None:
    report.pop("report_sha256")
    report["report_sha256"] = digest(report)


class BenchmarkReviewTests(unittest.TestCase):
    def test_recomputes_and_refuses_to_certify_origin(self) -> None:
        report = fixture()
        result = review(report, REVISION)
        self.assertEqual(result["disposition"], "CONSISTENT_SLOWDOWN_REVIEW")
        self.assertEqual(result["integrity"], "SELF_CONSISTENT")
        self.assertIs(result["measurement_origin_verified"], False)

    def test_external_pin_only_identity(self) -> None:
        report = fixture()
        result = review(report, REVISION, expected_report_sha256=str(report["report_sha256"]))
        self.assertEqual(result["integrity"], "PIN_MATCHED")
        self.assertIs(result["measurement_origin_verified"], False)
        with self.assertRaisesRegex(ValueError, "external benchmark pin"):
            review(report, REVISION, expected_report_sha256="0" * 64)

    def test_rehashed_fabricated_summary_refused(self) -> None:
        original = fixture()
        for key, value in (
            ("candidate_median_ns", 1), ("slower_than_1_25_count", 0),
            ("disposition", "CONSISTENT_SPEEDUP_REVIEW"),
            ("median_paired_candidate_over_baseline", {"numerator": 1, "denominator": 1}),
        ):
            report = deepcopy(original)
            cast(dict[str, object], report["measurements"])[key] = value
            rehash(report)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "derived"):
                review(report, REVISION)

    def test_invalid_samples_refused_even_if_rehashed(self) -> None:
        for value in ([1] * 7, [True] * 8, [0] * 8, [LIMIT_NS + 1] * 8):
            report = fixture()
            cast(dict[str, object], report["measurements"])["candidate_ns"] = value
            rehash(report)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "sample"):
                review(report, REVISION)

    def test_scope_and_revision_refused(self) -> None:
        for key, value in (
            ("authority", "TRADING"), ("external_readiness", "READY"),
            ("pair_order", ["AB"] * 8), ("sample_limit_ns", 4),
            ("statistical_significance_verified", 0), ("workload_sha256", "b" * 64),
        ):
            report = fixture()
            report[key] = value
            rehash(report)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "scope"):
                review(report, REVISION)
        with self.assertRaisesRegex(ValueError, "scope"):
            review(fixture(), "b" * 40)

    def test_unknown_fields_and_digest_refused(self) -> None:
        report = fixture()
        report["extra"] = True
        rehash(report)
        with self.assertRaisesRegex(ValueError, "schema"):
            review(report, REVISION)
        report = fixture()
        report["python"] = "3.12"
        with self.assertRaisesRegex(ValueError, "checksum"):
            review(report, REVISION)

    def test_exact_fraction_thresholds_and_mixed_pairs(self) -> None:
        for pairs in (
            ((100, 125),) * 8, ((100, 80),) * 8,
            ((101, 79),) * 6 + ((999, 1000),) * 2,
            ((101, 99),) * 3 + ((1000, 2000),) * 5,
        ):
            report = fixture()
            report["measurements"] = summarize(pairs)
            rehash(report)
            self.assertEqual(review(report, REVISION)["result"], "RECOMPUTED")


if __name__ == "__main__":
    unittest.main()
