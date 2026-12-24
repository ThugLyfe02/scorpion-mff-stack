from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from scorpion.hive_paper_audit import State, audit
from scorpion.hive_replay_matrix import cases, evaluate, fixture, run_matrix


class TestReplayMatrix(TestCase):
    def test_default_matrix(self) -> None:
        report = run_matrix()
        self.assertEqual(report["total"], 512)
        self.assertEqual(report["passed"], 512)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["external_readiness"], "NOT_TESTED")

    def test_repeatability(self) -> None:
        self.assertEqual(run_matrix(3, 5), run_matrix(3, 5))
        self.assertNotEqual(
            run_matrix(3, 5)["evidence_digest"], run_matrix(3, 6)["evidence_digest"],
        )

    def test_variable_roster_sizes(self) -> None:
        for size in (1, 7, 64):
            report = run_matrix(5, size)
            self.assertEqual(report["passed"], 40)

    def test_corpus_diversity(self) -> None:
        kinds = {x.state for seed in range(10) for x in fixture(seed, 16).snapshot}
        self.assertEqual(kinds, {State.FILLED, State.CANCELLED, State.REJECTED})
        self.assertNotEqual(fixture(0, 16).events, fixture(1, 16).events)

    def test_faults_have_independent_expected_outcomes(self) -> None:
        sample = fixture(2, 8)
        for case in cases(sample):
            self.assertTrue(evaluate(2, case).passed, case.name)

    def test_detects_broken_audit(self) -> None:
        sample = fixture(3, 8)
        baseline = cases(sample)[0]
        actual = audit(sample.intents, sample.events, sample.snapshot)
        with patch("scorpion.hive_replay_matrix.audit", return_value=replace(actual, duplicates=1)):
            self.assertFalse(evaluate(3, baseline).passed)

    def test_bounded_input(self) -> None:
        for seeds, orders in ((0, 1), (257, 1), (1, 0), (1, 65), (True, 1)):
            with self.assertRaises(ValueError):
                run_matrix(seeds, orders)
