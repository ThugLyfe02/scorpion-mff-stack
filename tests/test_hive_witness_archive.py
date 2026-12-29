from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scorpion import hive_witness_archive as archive
from scorpion.hive_cross_order_modelcheck import cases, row
from scorpion.hive_fastlane_bundle import digest
from scorpion.hive_paper_audit import audit

REV = "a" * 40
REPORT = "b" * 64


def witness() -> dict[str, object]:
    case = next(c for c in cases() if c.variant == "cross_order_collision")
    actual = audit(case.intents, case.events, case.snapshot)
    result = row(case, replace(actual, reason="MATCHED", disposition="MATCHED_SYNTHETIC"))
    return {**result, "witness_id": digest(result["case"])}


class WitnessArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "witness.db"
        archive.initialize(self.path)

    def test_persist_replay_idempotence_and_conflict(self) -> None:
        record = witness()
        head = archive.append(self.path, archive.GENESIS, record, REV, REPORT)
        report = archive.qualify(self.path, head)
        self.assertEqual(report["entries"], 1)
        self.assertEqual(report["reproduced_failures"], 0)
        self.assertIs(report["historical_failure_verified"], False)
        self.assertEqual(archive.append(self.path, head, record, REV, REPORT), head)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            archive.append(self.path, head, record, REV, "c" * 64)
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            archive.qualify(self.path, archive.GENESIS)

    def test_truncation_and_mutation_blocked(self) -> None:
        head = archive.append(self.path, archive.GENESIS, witness(), REV, REPORT)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE witness_entries SET parent=?", ("d" * 64,))
        with self.assertRaises(ValueError):
            archive.qualify(self.path, head)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM witness_entries")
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            archive.qualify(self.path, head)

    def test_private_path_and_no_reinitialization(self) -> None:
        with self.assertRaises(FileExistsError):
            archive.initialize(self.path)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            archive.qualify(self.path, archive.GENESIS)
        self.path.chmod(0o600)
        link = self.path.with_name("alias")
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            archive.qualify(link, archive.GENESIS)

    def test_concurrent_stale_head_cannot_append_twice(self) -> None:
        def attempt(revision: str) -> str:
            try:
                return archive.append(self.path, archive.GENESIS, witness(), revision, REPORT)
            except ValueError as exc:
                self.assertIn("head mismatch", str(exc))
                return "REFUSED"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, (REV, "c" * 40)))
        self.assertEqual(results.count("REFUSED"), 1)
        head = next(value for value in results if value != "REFUSED")
        self.assertEqual(archive.qualify(self.path, head)["entries"], 1)

    def test_regression_requalification_fails(self) -> None:
        head = archive.append(self.path, archive.GENESIS, witness(), REV, REPORT)
        case = next(c for c in cases() if c.variant == "cross_order_collision")
        actual = audit(case.intents, case.events, case.snapshot)
        with patch.object(archive, "audit", return_value=replace(actual, reason="MATCHED")):
            self.assertEqual(archive.qualify(self.path, head)["reproduced_failures"], 1)

    def test_abrupt_exit_before_and_after_commit(self) -> None:
        # Determine the deterministic committed head on an independent fixture.
        other = self.path.with_name("other.db")
        archive.initialize(other)
        expected = archive.append(other, archive.GENESIS, witness(), REV, REPORT)
        source = self.path.with_name("witness.json")
        source.write_text(json.dumps(witness()), encoding="utf-8")
        child = """
import json, os, sys
from pathlib import Path
from scorpion import hive_witness_archive as archive
path, source, stage = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
original = archive._insert
def interrupted(*args):
    original(*args)
    os._exit(73)
if stage == "before":
    archive._insert = interrupted
archive.append(path, archive.GENESIS, json.loads(source.read_text()), "a"*40, "b"*64)
os._exit(73)
"""
        for stage, head, count in (("before", archive.GENESIS, 0), ("after", expected, 1)):
            result = subprocess.run(
                [sys.executable, "-c", child, str(self.path), str(source), stage],
                capture_output=True, timeout=10, check=False,
            )
            self.assertEqual(result.returncode, 73, result.stderr)
            self.assertEqual(archive.qualify(self.path, head)["entries"], count)
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])


if __name__ == "__main__":
    unittest.main()
