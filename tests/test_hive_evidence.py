import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.config import CHANNELS, GUILD_ID
from scorpion.domain import RawDiscordMessage
from scorpion.hive_evidence import load_snapshot
from scorpion.options_king_campaign import CaptureScope
from scorpion.options_king_receipts import CaptureJournal

NOW = datetime(2026, 12, 23, 16, tzinfo=UTC)
SCOPE = CaptureScope(frozenset({"synthetic"}), timedelta(seconds=30))


def message(content: str, received: int, edited: int | None = None) -> RawDiscordMessage:
    return RawDiscordMessage(
        "synthetic", GUILD_ID, CHANNELS["options-king"], "synthetic", content,
        NOW, NOW + timedelta(seconds=received),
        NOW + timedelta(seconds=edited) if edited is not None else None,
    )


class TestEvidence(TestCase):
    def test_replay_as_of_and_conflicting_edit(self) -> None:
        with TemporaryDirectory() as folder:
            j = CaptureJournal(Path(folder) / "receipts.db", SCOPE, "synthetic")
            j.capture(message("first", 1))
            j.capture(message("second", 4, 3))
            cutoff = NOW + timedelta(seconds=2)
            before = load_snapshot(j.path, cutoff)
            self.assertEqual(before.latest[0].raw.content, "first")
            self.assertEqual(len(before.receipts), 1)
            after = load_snapshot(j.path, NOW + timedelta(seconds=5))
            self.assertEqual(len(after.receipts), 2)
            self.assertEqual(after.latest[0].raw.content, "second")
            j.capture(message("conflict", 6, 3))
            latest = load_snapshot(j.path, NOW + timedelta(seconds=7))
            self.assertEqual(latest.conflicts, 1)
            self.assertFalse(latest.latest)
            self.assertEqual(latest.disposition, "REVIEW_REQUIRED")
            self.assertEqual(load_snapshot(j.path, cutoff).digest, before.digest)

    def test_tampering_refused(self) -> None:
        with TemporaryDirectory() as folder:
            j = CaptureJournal(Path(folder) / "receipts.db", SCOPE, "synthetic")
            j.capture(message("original", 1))
            with closing(sqlite3.connect(j.path)) as db, db:
                db.execute("UPDATE raw_discord_events SET content='tampered'")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                load_snapshot(j.path, NOW + timedelta(seconds=2))

    def test_gap_is_not_coverage(self) -> None:
        with TemporaryDirectory() as folder:
            j = CaptureJournal(Path(folder) / "receipts.db", SCOPE, "synthetic")
            with closing(sqlite3.connect(j.path)) as db, db:
                db.execute(
                    "INSERT INTO capture_gaps(observed_utc,reason) VALUES (?,?)",
                    (NOW.isoformat(), "disconnect"),
                )
            self.assertEqual(load_snapshot(j.path, NOW).disposition, "REVIEW_REQUIRED")
            self.assertEqual(load_snapshot(j.path, NOW - timedelta(seconds=1)).gap_count, 0)
