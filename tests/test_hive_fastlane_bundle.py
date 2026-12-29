import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.hive_fastlane_bundle import FIXED_NAMES, RELEASE, digest, verify
from scorpion.hive_path_risk import run_synthetic as risk
from scorpion.hive_qualification import run_qualification
from scorpion.hive_release_review import manifest
from scorpion.hive_replay_matrix import run_matrix
from scorpion.hive_research_review import run_synthetic as research

REV = "a" * 40


def write(directory: Path) -> None:
    for name, result in zip(FIXED_NAMES, (run_qualification(), run_matrix(), research(), risk()),
                            strict=True):
        (directory / name).write_text(json.dumps(result))
    (directory / RELEASE).write_text(json.dumps(manifest(REV)))


class TestFastlaneBundle(TestCase):
    def test_reproduces_five_reports(self) -> None:
        with TemporaryDirectory() as path:
            directory = Path(path)
            write(directory)
            result = verify(directory, REV)
            self.assertEqual(result["result"], "REPRODUCED_SYNTHETIC")
            expected = result.pop("bundle_sha256")
            self.assertEqual(expected, digest(result))

    def test_missing_report_refused(self) -> None:
        with TemporaryDirectory() as path:
            directory = Path(path)
            write(directory)
            (directory / FIXED_NAMES[0]).unlink()
            with self.assertRaises(OSError):
                verify(directory, REV)

    def test_forged_summary_refused_even_if_rehashed(self) -> None:
        with TemporaryDirectory() as path:
            directory = Path(path)
            write(directory)
            release = directory / RELEASE
            changed = json.loads(release.read_text())
            changed["checks"][0]["detail"] = "invented"
            del changed["manifest_sha256"]
            changed["manifest_sha256"] = digest(changed)
            release.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                verify(directory, REV)

    def test_wrong_revision_refused(self) -> None:
        with TemporaryDirectory() as path:
            directory = Path(path)
            write(directory)
            with self.assertRaises(ValueError):
                verify(directory, "b" * 40)

    def test_duplicate_json_key_refused(self) -> None:
        with TemporaryDirectory() as path:
            directory = Path(path)
            write(directory)
            target = directory / FIXED_NAMES[0]
            target.write_text('{"authority":"one","authority":"two"}')
            with self.assertRaises(ValueError):
                verify(directory, REV)
