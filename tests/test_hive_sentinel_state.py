from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.hive_sentinel_state import Health, RecoveryBudget, heartbeat_healthy, receiver_lease

NOW = datetime(2026, 12, 23, 16, tzinfo=UTC)


class TestSentinelState(TestCase):
    def test_exclusive_local_lease(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder)
            with receiver_lease(path), self.assertRaises(BlockingIOError), receiver_lease(path):
                self.fail("two writers")
            with receiver_lease(path):
                pass

    def test_heartbeat_is_not_coverage_proof(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder)
            age = timedelta(seconds=15)
            self.assertFalse(heartbeat_healthy(path, NOW, age))
            Health("CAPTURING", NOW, 2, 0, 0).write(path)
            self.assertTrue(heartbeat_healthy(path, NOW, age))
            self.assertFalse(heartbeat_healthy(path, NOW + age * 2, age))
            self.assertFalse(heartbeat_healthy(path, NOW - age, age))
            self.assertIn("CAPTURE_ONLY", (path / "health.json").read_text())
            Health("HALTED", NOW, 2, 0, 0).write(path)
            self.assertFalse(heartbeat_healthy(path, NOW, age))
            (path / "health.json").write_text("broken")
            self.assertFalse(heartbeat_healthy(path, NOW, age))

    def test_recovery_budget(self) -> None:
        b = RecoveryBudget(limit=2, window_seconds=60)
        self.assertIsNone(b.next_delay("permission_missing", 0, gap_recorded=True))
        self.assertIsNone(b.next_delay("disconnect", 0, gap_recorded=False))
        self.assertEqual(b.next_delay("disconnect", 0, gap_recorded=True), 2)
        self.assertEqual(b.next_delay("disconnect", 1, gap_recorded=True), 4)
        self.assertIsNone(b.next_delay("disconnect", 2, gap_recorded=True))
        self.assertEqual(b.next_delay("disconnect", 61, gap_recorded=True), 2)
