import hashlib
import json
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from scorpion.hive_paper_audit import audit
from scorpion.hive_release_review import (
    crash_rehearsal,
    differential,
    manifest,
    performance_budget,
    regression_memory,
)
from scorpion.hive_replay_matrix import fixture


class TestReleaseReview(TestCase):
    def test_actual_abrupt_subprocess_recovery(self) -> None:
        rows = crash_rehearsal()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.passed for row in rows))

    def test_retained_failure_fixtures(self) -> None:
        rows = regression_memory()
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row.passed for row in rows))
        self.assertEqual(len({row.detail for row in rows}), 4)

    def test_quantities_differential(self) -> None:
        self.assertTrue(differential().passed)
        self.assertEqual(differential().detail, "orders=1024")

    def test_differential_detects_bad_quantity(self) -> None:
        sample = fixture(0, 16)
        actual = audit(sample.intents, sample.events, sample.snapshot)
        changed = replace(
            actual, observations=(replace(actual.observations[0], filled=999),
                                  *actual.observations[1:]),
        )
        with patch("scorpion.hive_release_review.audit", return_value=changed):
            self.assertFalse(differential(1).passed)

    def test_performance_budget(self) -> None:
        self.assertTrue(performance_budget((1, 2, 5), 5))
        self.assertFalse(performance_budget((1, 2, 6), 5))
        with self.assertRaises(ValueError):
            performance_budget((1, 2, -1), 5)

    def test_manifest_digest_and_scope(self) -> None:
        result = manifest("a" * 40)
        self.assertEqual(result["result"], "READY_FOR_REVIEW")
        self.assertEqual(result["external_readiness"], "NOT_TESTED")
        self.assertEqual(result["authority"], "SYNTHETIC_REVIEW_ONLY")
        digest = result.pop("manifest_sha256")
        encoded = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(digest, hashlib.sha256(encoded).hexdigest())

    def test_bad_revision(self) -> None:
        with self.assertRaises(ValueError):
            manifest("not-a-revision")
