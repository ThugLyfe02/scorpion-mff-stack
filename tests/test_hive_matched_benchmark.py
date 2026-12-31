from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scorpion import hive_matched_benchmark as bench


class MatchedBenchmarkTests(unittest.TestCase):
    def test_symmetric_ratios_and_raw_samples(self) -> None:
        result = bench.summarize(((100, 100),) * 8)
        self.assertEqual(result["median_paired_candidate_over_baseline"],
                         {"numerator": 1, "denominator": 1})
        self.assertEqual(result["baseline_ns"], [100] * 8)
        self.assertEqual(result["disposition"], "NO_CONSISTENT_25_PERCENT_RATIO_SHIFT")

    def test_consistent_direction_not_one_outlier(self) -> None:
        self.assertEqual(
            bench.summarize(((100, 130),) * 6 + ((100, 100),) * 2)["disposition"],
            "CONSISTENT_SLOWDOWN_REVIEW",
        )
        self.assertEqual(
            bench.summarize(((100, 79),) * 8)["disposition"],
            "CONSISTENT_SPEEDUP_REVIEW",
        )
        self.assertEqual(
            bench.summarize(((100, 100),) * 7 + ((100, 900),))["disposition"],
            "NO_CONSISTENT_25_PERCENT_RATIO_SHIFT",
        )

    def test_paired_ratio_not_ratio_of_medians(self) -> None:
        result = bench.summarize(((100, 200),) * 4 + ((1000, 1000),) * 4)
        self.assertEqual(result["median_paired_candidate_over_baseline"],
                         {"numerator": 3, "denominator": 2})

    def test_refuse_bad_input(self) -> None:
        for pairs in (
            ((10, 20),) * 7, ((0, 1),) * 8, ((True, 1),) * 8,
            ((1, bench.LIMIT_NS + 1),) * 8,
        ):
            with self.subTest(pairs=pairs), self.assertRaises(ValueError):
                bench.summarize(pairs)
        for revision in ("main", "A" * 40, "z" * 40):
            with self.assertRaises(ValueError):
                bench.pin(revision)

    def test_real_subprocess_runs_fixed_matrix(self) -> None:
        source = Path(bench.__file__).resolve().parent.parent
        self.assertGreater(bench.sample(source), 0)

    def test_refuses_wrong_report_even_with_success_exit(self) -> None:
        with TemporaryDirectory() as directory:
            source = Path(directory)
            package = source / "scorpion"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "hive_replay_matrix.py").write_text(
                "def run_matrix(*args): return {'failed': 0}\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "result differs"):
                bench.sample(source)

    def test_refuses_namespace_fallback(self) -> None:
        with TemporaryDirectory() as directory:
            source = Path(directory)
            package = source / "scorpion"
            package.mkdir()
            (package / "hive_replay_matrix.py").write_text(
                "def run_matrix(*args): return {'failed': 0}\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "source package missing"):
                bench.sample(source)

    def test_cross_over_and_report_digest(self) -> None:
        baseline = Path("/baseline")
        candidate = Path("/candidate")
        with (
            patch.object(bench, "check_checkout", side_effect=[
                baseline, candidate, baseline, candidate,
            ]) as checkout,
            patch.object(bench, "sample", return_value=100) as sample,
        ):
            report = bench.measure(baseline, candidate, "a" * 40)
        expected = [baseline, candidate]
        for index in range(8):
            expected.extend(
                [baseline, candidate] if index % 2 == 0 else [candidate, baseline],
            )
        self.assertEqual([call.args[0] for call in sample.call_args_list], expected)
        self.assertEqual(checkout.call_count, 4)
        digest = report.pop("report_sha256")
        self.assertEqual(digest, hashlib.sha256(json.dumps(
            report, sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest())
        self.assertEqual(report["external_readiness"], "NOT_TESTED")

    def test_refuses_same_source(self) -> None:
        with (
            patch.object(bench, "check_checkout", return_value=Path("/same")),
            self.assertRaisesRegex(ValueError, "distinct"),
        ):
            bench.measure(Path("/a"), Path("/b"), "a" * 40)


if __name__ == "__main__":
    unittest.main()
