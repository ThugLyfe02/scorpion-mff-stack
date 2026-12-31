import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from institutional.evidence import Ledger, Observation, digest
from institutional.cli import demo
from institutional.quant import analyze, reference
from institutional.arctic_lab import qualify
from institutional.sources import ROOT, verify_sources, tutor_skill


def obs(day, price, known=None):
    return Observation("SYNTH_TEST", f"2026-01-{day:02}T00:00:00Z",
                       f"2026-01-{known or day:02}T01:00:00Z", price)


class InstitutionalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "lab.sqlite"
        self.ledger = Ledger(self.path)
        self.ledger.initialize()

    def base(self):
        self.ledger.admit_synthetic([obs(1, 100), obs(2, 110), obs(3, 99)])
        return self.ledger.seal("SYNTH_TEST", "2026-01-04T00:00:00Z")

    def test_cutoff_and_late_correction(self):
        old = self.base()
        self.ledger.admit_synthetic([obs(2, 120, known=5)])
        newer = self.ledger.seal("SYNTH_TEST", "2026-01-06T00:00:00Z")
        self.assertNotEqual(old, newer)
        self.assertEqual(self.ledger.load(old)["rows"][1][2], 110)
        self.assertEqual(self.ledger.load(newer)["rows"][1][2], 120)
        self.assertEqual(old, self.ledger.seal("SYNTH_TEST", "2026-01-04T00:00:00Z"))

    def test_backdated_insert_cannot_change_sealed_cutoff(self):
        old = self.base()
        with self.assertRaisesRegex(ValueError, "sealed"):
            self.ledger.admit_synthetic([obs(1, 115, known=2)])
        self.assertEqual(old, self.ledger.seal("SYNTH_TEST", "2026-01-04T00:00:00Z"))

    def test_idempotence_and_atomic_conflict(self):
        old = self.base()
        self.ledger.admit_synthetic([obs(1, 100)])
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.ledger.admit_synthetic([obs(5, 200), obs(1, 200)])
        with sqlite3.connect(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM observations").fetchone()[0], 3)
        self.assertEqual(old, self.ledger.seal("SYNTH_TEST", "2026-01-04T00:00:00Z"))

    def test_bad_observations(self):
        for bad in [obs(2, 0), obs(2, float("nan")), obs(2, float("inf")),
                    obs(2, True), obs(2, 100, known=1),
                    Observation("bad;sql","2026-01-01T00:00:00Z","2026-01-01T00:00:00Z",100),
                    Observation("SYNTH_TEST","2026-01-01T00:00:00","2026-01-01T00:00:00Z",100)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ledger.admit_synthetic([bad])

    def test_read_only_and_triggers(self):
        key = self.base()
        with self.ledger.reader() as c, self.assertRaises(sqlite3.OperationalError):
            c.execute("DELETE FROM snapshots")
        with sqlite3.connect(self.path) as c:
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("DELETE FROM snapshots")
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("UPDATE observations SET price=1")
        self.assertEqual(len(self.ledger.load(key)["rows"]), 3)

    def test_pagination_and_injection(self):
        key = self.base()
        page = self.ledger.page(key, 0, 2)
        self.assertEqual(page["next_offset"], 2)
        self.assertIsNone(self.ledger.page(key, 2, 2)["next_offset"])
        for offset, limit in [(-1, 2), (True, 2), (0, 0), (0, 251), (0, False)]:
            with self.assertRaises(ValueError):
                self.ledger.page(key, offset, limit)
        with self.assertRaises(ValueError):
            self.ledger.load("' OR 1=1")
        with self.assertRaises(KeyError):
            self.ledger.load("a"*64)

    def test_snapshot_tamper_detected(self):
        key = self.base()
        with sqlite3.connect(self.path) as c:
            c.execute("DROP TRIGGER snap_no_update")
            c.execute("UPDATE snapshots SET payload='{}'")
        with self.assertRaises(RuntimeError):
            self.ledger.load(key)

    def test_reference_report_and_no_execution(self):
        key = self.base()
        report = analyze(self.ledger, key)
        self.assertAlmostEqual(report["mean_return"], 0.0)
        self.assertAlmostEqual(report["sample_std"], 0.1414213562373095)
        self.assertFalse(report["execution_authority"])
        self.assertEqual(report.pop("receipt"), digest(report))
        self.assertFalse(report["gs_verified"])
        with self.assertRaises(ValueError):
            reference([1, 2])

    def test_arctic_refuses_without_optin(self):
        key = self.base()
        with self.assertRaises(PermissionError):
            qualify(self.ledger, key)

    def test_demo_repeatable(self):
        first = demo(self.path)
        self.assertEqual(first, demo(self.path))

    def test_source_verification_failure(self):
        with self.assertRaises((RuntimeError, FileNotFoundError)):
            verify_sources(self.directory.name)

    def test_mcp_only_two_tools(self):
        try:
            from institutional.mcp_server import server_for
            from fastmcp import Client
        except ImportError:
            self.skipTest("optional MCP SDK not installed")
        self.base()
        server = server_for(self.ledger)
        async def exercise():
            async with Client(server) as client:
                tools = await client.list_tools()
                self.assertEqual({tool.name for tool in tools}, {"snapshot_page", "snapshot_statistics"})
                key = self.ledger.seal("SYNTH_TEST", "2026-01-04T00:00:00Z")
                page = await client.call_tool("snapshot_page", {"snapshot": key, "limit": 2})
                self.assertEqual(page.data["total"], 3)
                stats = await client.call_tool("snapshot_statistics", {"snapshot": key})
                self.assertFalse(stats.data["execution_authority"])
        asyncio.run(exercise())


class VendorQualification(unittest.TestCase):
    @unittest.skipUnless((ROOT / "vendor/agent_skills/.git").exists(), "submodules not initialized")
    def test_all_sources_and_tutor(self):
        self.assertEqual(len(verify_sources()), 4)
        self.assertIn("Socratic Tutor", tutor_skill())


if __name__ == "__main__":
    unittest.main()
