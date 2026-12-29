from __future__ import annotations

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from scorpion import hive_release_capsule as capsule
from scorpion.hive_fastlane_bundle import canonical, digest

REV = "a" * 40


def fixture(revision: str = REV, marker: int = 1) -> dict[str, Any]:
    # Structure-only fixtures; not a successful semantic replay.
    reports: dict[str, Any] = {name: {"marker": marker} for name in capsule.NAMES}
    body = {
        "schema": "hive-release-evidence-index-v2", "revision_claim": revision,
        "result": "COMPLETE_SYNTHETIC_REVIEW", "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED", "report_count": len(capsule.NAMES),
        "private_regression_archive": {"status": "NOT_SUPPLIED"},
        "authorizes_orders": False, "authorizes_deployment": False,
        "authorizes_model_promotion": False, "measurement_origin_verified": False,
        "source_revision_authenticated": False,
        "report_sha256": {name: digest(report) for name, report in reports.items()},
    }
    reports[capsule.INDEX] = {**body, "index_sha256": digest(body)}
    return {
        "schema": capsule.CAPSULE, "authority": "SYNTHETIC_REVIEW_ONLY",
        "revision_claim": revision, "index_sha256": digest(body),
        "reports": reports, "authorizes_orders": False,
    }


class ReleaseCapsuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.first = fixture()
        self.second = fixture("b" * 40, 2)

    def store(self, value: dict[str, Any]) -> str:
        key = digest(value)
        (self.directory / (key + ".json")).write_bytes(canonical(value))
        return key

    def test_seal_exact_roster(self) -> None:
        for name, report in self.first["reports"].items():
            (self.directory / name).write_bytes(canonical(report))
        # Unrelated files are not included.
        (self.directory / "secret.json").write_text("private")
        sealed = capsule.seal(self.directory, REV, self.first["index_sha256"])
        self.assertEqual(sealed, self.first)
        self.assertNotIn("secret.json", sealed["reports"])
        self.assertFalse(capsule.inspect(sealed, digest(sealed))["semantic_replay_verified"])

    def test_wrong_pin_revision_and_missing_report(self) -> None:
        with self.assertRaises(ValueError):
            capsule.inspect(self.first, "f" * 64)
        for mutation in ("revision", "missing", "extra", "tampered", "authority"):
            value = copy.deepcopy(self.first)
            name = next(iter(capsule.NAMES))
            if mutation == "revision":
                value["revision_claim"] = "c" * 40
            elif mutation == "missing":
                del value["reports"][name]
            elif mutation == "extra":
                value["reports"]["../../outside"] = {}
            elif mutation == "tampered":
                value["reports"][name]["marker"] = 500
            else:
                value["authorizes_orders"] = True
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                capsule.inspect(value, digest(value))

    def test_private_archive_and_forged_authority_rejected_even_when_resealed(self) -> None:
        for key, change in (
            ("private_regression_archive", {"status": "DECLARED_CASES_REQUALIFIED"}),
            ("authorizes_model_promotion", True),
            ("report_count", True),
        ):
            value = copy.deepcopy(self.first)
            body = value["reports"][capsule.INDEX]
            del body["index_sha256"]
            body[key] = change
            pin = digest(body)
            body["index_sha256"] = pin
            value["index_sha256"] = pin
            with self.subTest(key=key), self.assertRaises(ValueError):
                capsule.inspect(value, digest(value))

    def test_semantic_replay_requires_exact_index(self) -> None:
        with (
            patch.object(capsule.index, "build", return_value={"forged": True}),
            self.assertRaisesRegex(ValueError, "semantic reproduction"),
        ):
            capsule.replay(self.first, digest(self.first))
        # Explicitly mocked reviewer isolates the receipt branch; end-to-end CI
        # runs the real reviewer against the generated reports.
        with patch.object(capsule.index, "build", return_value=self.first["reports"][capsule.INDEX]):
            result = capsule.replay(self.first, digest(self.first))
            self.assertTrue(result["semantic_replay_verified"])
            self.assertFalse(result["source_revision_authenticated"])

    def test_history_append_and_audit(self) -> None:
        initial = capsule.empty_history()
        first_pin, second_pin = self.store(self.first), self.store(self.second)
        one = capsule.append(initial, capsule.GENESIS, self.first, first_pin)
        two = capsule.append(one, str(one["head"]), self.second, second_pin)
        self.assertEqual(initial, capsule.empty_history())
        report = capsule.audit_history(two, str(two["head"]), self.directory)
        self.assertEqual(report["entries"], 2)
        self.assertFalse(report["performance_improvement_verified"])
        self.assertFalse(report["chronology_authenticated"])
        self.assertFalse(report["semantic_replay_verified"])
        with self.assertRaises(ValueError):
            capsule.append(two, str(two["head"]), self.first, first_pin)
        with self.assertRaises(ValueError):
            capsule.append(one, capsule.GENESIS, self.second, second_pin)
        (self.directory / (second_pin + ".json")).unlink()
        with self.assertRaises(OSError):
            capsule.audit_history(two, str(two["head"]), self.directory)

    def test_history_truncation_reordering_and_mutation_refused(self) -> None:
        one = capsule.append(capsule.empty_history(), capsule.GENESIS, self.first,
                             self.store(self.first))
        two = capsule.append(one, str(one["head"]), self.second, self.store(self.second))
        head = str(two["head"])
        for mutation in ("truncate", "reverse", "metadata"):
            changed = copy.deepcopy(two)
            entries = changed["entries"]
            assert isinstance(entries, list)
            if mutation == "truncate":
                entries.pop()
            elif mutation == "reverse":
                entries.reverse()
            else:
                entries[0]["index_sha256"] = "f" * 64
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                capsule.audit_history(changed, head, self.directory)

    def test_forged_capsule_content_with_expected_filename_refused(self) -> None:
        expected = self.store(self.first)
        one = capsule.append(capsule.empty_history(), capsule.GENESIS, self.first, expected)
        (self.directory / (expected + ".json")).write_bytes(canonical(self.second))
        with self.assertRaises(ValueError):
            capsule.audit_history(one, str(one["head"]), self.directory)


if __name__ == "__main__":
    unittest.main()
