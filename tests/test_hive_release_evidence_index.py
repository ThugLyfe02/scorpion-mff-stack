from __future__ import annotations

import json
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest.mock import patch

from scorpion import hive_release_evidence_index as index
from scorpion.hive_fastlane_bundle import FIXED_NAMES, RELEASE, digest
from scorpion.hive_matched_benchmark import BASELINE, EXPECTED_MATRIX_SHA256, LIMIT_NS, summarize
from scorpion.hive_paper_audit import audit
from scorpion.hive_path_risk import run_synthetic as risk
from scorpion.hive_qualification import run_qualification
from scorpion.hive_release_review import manifest
from scorpion.hive_replay_matrix import run_matrix
from scorpion.hive_research_review import run_synthetic as research

REV = "a" * 40


class EvidenceIndexTests(unittest.TestCase):
    reports: ClassVar[dict[str, dict[str, object]]]

    @classmethod
    def setUpClass(cls) -> None:
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            cls.reports = dict(zip(
                FIXED_NAMES, (run_qualification(), run_matrix(), research(), risk()), strict=True,
            ))
            cls.reports[RELEASE] = manifest(REV)
            for name, report in cls.reports.items():
                (directory / name).write_text(json.dumps(report))
            cls.reports[index.BUNDLE] = index.verify(directory, REV)
        matched = {
            "schema": "hive-matched-benchmark-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
            "external_readiness": "NOT_TESTED", "baseline_revision": BASELINE,
            "candidate_revision": REV, "workload_sha256": EXPECTED_MATRIX_SHA256,
            "python": "3.13", "platform": "Linux", "machine": "x86_64",
            "logical_cpu_count": 4, "pair_order": ["AB", "BA"] * 4,
            "sample_limit_ns": LIMIT_NS, "measurements": summarize(((100, 130),) * 8),
            "statistical_significance_verified": False, "result": "MATCHED_SYNTHETIC_WORKLOAD",
        }
        cls.reports[index.MATCHED] = {**matched, "report_sha256": digest(matched)}
        cls.reports[index.BENCHMARK] = index.benchmark.review(cls.reports[index.MATCHED], REV)
        cls.reports[index.RELIABILITY] = index.reliability.synthetic_review()
        cls.reports[index.LIFECYCLE] = index.lifecycle.run()
        cls.reports[index.CROSS_ORDER] = index.cross_order.run()
        cls.reports[index.WITNESS] = index.witness.synthetic_rehearsal()
        cls.reports[index.PORTFOLIO] = index.portfolio.synthetic_review()

    def setUp(self) -> None:
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.directory = Path(self.folder.name)
        for name, report in self.reports.items():
            (self.directory / name).write_text(json.dumps(report))

    def stable_replays(self) -> ExitStack:
        """Reuse actual fixed reports for targeted rejection-path tests."""
        stack = ExitStack()
        stack.enter_context(patch.object(index, "verify", return_value=self.reports[index.BUNDLE]))
        stack.enter_context(patch.object(
            index.lifecycle, "run", return_value=self.reports[index.LIFECYCLE],
        ))
        stack.enter_context(patch.object(
            index.cross_order, "run", return_value=self.reports[index.CROSS_ORDER],
        ))
        return stack

    def test_complete_roster_with_real_replay(self) -> None:
        result = index.build(self.directory, REV)
        self.assertEqual(result["report_count"], 13)
        self.assertEqual(result["single_order_cases"], 39216)
        self.assertEqual(result["cross_order_cases"], 31864)
        self.assertEqual(result["private_regression_archive"], {"status": "NOT_SUPPLIED"})
        self.assertIs(result["authorizes_model_promotion"], False)
        pin = result.pop("index_sha256")
        self.assertEqual(pin, digest(result))

    def test_every_extra_report_required(self) -> None:
        with self.stable_replays():
            for name in (index.BUNDLE, index.MATCHED, index.BENCHMARK, index.LIFECYCLE,
                         index.CROSS_ORDER, index.RELIABILITY, index.WITNESS, index.PORTFOLIO):
                path = self.directory / name
                path.unlink()
                with self.subTest(name=name), self.assertRaises(OSError):
                    index.build(self.directory, REV)
                path.write_text(json.dumps(self.reports[name]))

    def test_forged_summary_and_wrong_revision_refused(self) -> None:
        path = self.directory / index.CROSS_ORDER
        altered = {**self.reports[index.CROSS_ORDER], "failed": 1}
        path.write_text(json.dumps(altered))
        with self.stable_replays(), self.assertRaisesRegex(ValueError, "reproduction differs"):
            index.build(self.directory, REV)
        path.write_text(json.dumps(self.reports[index.CROSS_ORDER]))
        with self.stable_replays(), self.assertRaises(ValueError):
            index.build(self.directory, "b" * 40)

    def test_fresh_model_failure_refused_even_if_report_matches(self) -> None:
        altered = {**self.reports[index.LIFECYCLE], "failed": 1}
        (self.directory / index.LIFECYCLE).write_text(json.dumps(altered))
        with (
            self.stable_replays(),
            patch.object(index.lifecycle, "run", return_value=altered),
            self.assertRaisesRegex(ValueError, "fresh lifecycle"),
        ):
            index.build(self.directory, REV)

    def test_private_archive_nonempty_and_pinned(self) -> None:
        path = self.directory / "private.db"
        index.witness.initialize(path)
        with self.stable_replays():
            with self.assertRaisesRegex(ValueError, "supplied together"):
                index.build(self.directory, REV, archive=path)
            with self.assertRaisesRegex(ValueError, "empty"):
                index.build(self.directory, REV, archive=path, archive_head=index.witness.GENESIS)
            case = next(c for c in index.cross_order.cases() if c.variant == "cross_order_collision")
            actual = audit(case.intents, case.events, case.snapshot)
            row = index.cross_order.row(case, replace(actual, reason="MATCHED"))
            witness = {**row, "witness_id": digest(row["case"])}
            head = index.witness.append(path, index.witness.GENESIS, witness, REV, digest(witness))
            result = index.build(self.directory, REV, archive=path, archive_head=head)
            summary = result["private_regression_archive"]
            self.assertIsInstance(summary, dict)
            self.assertEqual(summary["status"], "DECLARED_CASES_REQUALIFIED")
            self.assertEqual(summary["entries"], 1)
            with (
                patch.object(index.witness, "audit", return_value=replace(actual, reason="MATCHED")),
                patch.object(index.witness, "synthetic_rehearsal",
                             return_value=self.reports[index.WITNESS]),
                self.assertRaisesRegex(ValueError, "regression reproduced"),
            ):
                index.build(self.directory, REV, archive=path, archive_head=head)


if __name__ == "__main__":
    unittest.main()
