import hashlib
import hmac
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.config import CHANNELS, GUILD_ID
from scorpion.domain import RawDiscordMessage
from scorpion.options_king_campaign import CaptureScope
from scorpion.options_king_publisher import PublisherGrant
from scorpion.options_king_receipts import CaptureJournal, capture_signed_publisher

NOW = datetime(2026, 12, 17, 16, tzinfo=UTC)
SCOPE = CaptureScope(frozenset({"synthetic-author"}), timedelta(seconds=30))


def raw(*, message: str = "synthetic-message", content: str = "synthetic",
        channel: str = CHANNELS["options-king"], author: str = "synthetic-author",
        lag: int = 1, edited: bool = False) -> RawDiscordMessage:
    return RawDiscordMessage(
        message, GUILD_ID, channel, author, content, NOW,
        NOW + timedelta(seconds=lag),
        NOW + timedelta(seconds=1) if edited else None,
    )


class TestCaptureJournal(TestCase):
    def test_revisions_scope_and_restart(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "capture.db"
            journal = CaptureJournal(path, SCOPE, "synthetic-approval")
            self.assertEqual(journal.capture(raw()), "CAPTURED")
            self.assertEqual(journal.capture(raw()), "DUPLICATE")
            self.assertEqual(journal.capture(raw(edited=True, content="updated")), "CAPTURED")
            self.assertEqual(journal.capture(raw(author="other")), "REJECTED_SCOPE_OR_TIME")
            self.assertEqual(journal.capture(raw(channel="other")), "REJECTED_SCOPE_OR_TIME")
            self.assertEqual(journal.capture(raw(lag=31)), "REJECTED_SCOPE_OR_TIME")
            self.assertEqual(journal.capture(raw(content="")), "REJECTED_SCOPE_OR_TIME")
            self.assertEqual(journal.status()["receipts"], 2)
            self.assertEqual(journal.status()["revisions"], 1)
            self.assertEqual(journal.status()["integrity"], "COUNTS_MATCH")
            reopened = CaptureJournal(path, SCOPE, "synthetic-approval")
            self.assertEqual(reopened.capture(raw()), "DUPLICATE")
            self.assertEqual(reopened.status()["coverage"], "GAP_REVIEW_REQUIRED")

    def test_parallel_replay_only_one_receipt(self) -> None:
        with TemporaryDirectory() as folder:
            journal = CaptureJournal(Path(folder) / "capture.db", SCOPE, "synthetic")
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: journal.capture(raw()), range(20)))
            self.assertEqual(results.count("CAPTURED"), 1)
            self.assertEqual(results.count("DUPLICATE"), 19)
            self.assertEqual(journal.status()["receipts"], 1)

    def test_refuse_foreign_database_and_scope_change(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "existing.db"
            path.touch(mode=0o600)
            with self.assertRaises(ValueError):
                CaptureJournal(path, SCOPE, "synthetic")
            journal = CaptureJournal(Path(folder) / "capture.db", SCOPE, "synthetic")
            with self.assertRaises(ValueError):
                CaptureJournal(journal.path, SCOPE, "changed")
            with self.assertRaises(ValueError):
                CaptureJournal(Path(folder) / "no.db", SCOPE, "")
            journal.gap("disconnect")
            self.assertEqual(journal.status()["coverage"], "GAP_REVIEW_REQUIRED")

    def test_no_execution_tables(self) -> None:
        with TemporaryDirectory() as folder:
            journal = CaptureJournal(Path(folder) / "capture.db", SCOPE, "synthetic")
            with closing(sqlite3.connect(journal.path)) as db, db:
                names = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
            self.assertFalse(names & {"proposed_effects", "approvals", "signal_events"})

    def test_transaction_failure_does_not_leave_partial_receipt(self) -> None:
        with TemporaryDirectory() as folder:
            journal = CaptureJournal(Path(folder) / "capture.db", SCOPE, "synthetic")
            with closing(sqlite3.connect(journal.path)) as db, db:
                db.execute(
                    "CREATE TRIGGER reject_receipt BEFORE INSERT ON raw_receipt_order "
                    "BEGIN SELECT RAISE(ABORT, 'synthetic fault'); END"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                journal.capture(raw())
            self.assertEqual(journal.status()["receipts"], 0)
            self.assertEqual(journal.status()["integrity"], "COUNTS_MATCH")
            with closing(sqlite3.connect(journal.path)) as db, db:
                db.execute("DROP TRIGGER reject_receipt")
            self.assertEqual(journal.capture(raw()), "CAPTURED")

    def test_private_permissions_fail_closed(self) -> None:
        with TemporaryDirectory() as folder:
            private = Path(folder) / "capture.db"
            journal = CaptureJournal(private, SCOPE, "synthetic")
            self.assertEqual(private.stat().st_mode & 0o777, 0o600)
            private.chmod(0o644)
            with self.assertRaises(ValueError):
                CaptureJournal(journal.path, SCOPE, "synthetic")


    def test_signed_publisher_and_bot_share_receipt_identity(self) -> None:
        scope = CaptureScope(frozenset({"123"}), timedelta(seconds=30))
        with TemporaryDirectory() as folder:
            journal = CaptureJournal(Path(folder) / "capture.db", scope, "synthetic")
            grant = PublisherGrant("synthetic", b"x" * 32, scope, timedelta(seconds=10))
            message = raw(message="456", author="123")
            self.assertEqual(journal.capture(message), "CAPTURED")
            body = json.dumps({
                "schema": "scorpion.options-king.publisher.v1",
                "publisher": "synthetic",
                "sent_at": NOW.isoformat(),
                "message_id": message.message_id,
                "guild_id": message.guild_id,
                "channel_id": message.channel_id,
                "author_id": message.author_id,
                "content": message.content,
                "source_at": NOW.isoformat(),
                "edited_at": None,
                "referenced_message_id": None,
            }).encode()
            signature = hmac.new(grant.key, body, hashlib.sha256).hexdigest()
            received = NOW + timedelta(seconds=1)
            self.assertFalse(capture_signed_publisher(journal, grant, body, signature, received))
            self.assertFalse(capture_signed_publisher(journal, grant, body, "0" * 64, received))
            self.assertEqual(journal.status()["receipts"], 1)
            payload = json.loads(body)
            payload["message_id"] = "789"
            new_body = json.dumps(payload).encode()
            new_signature = hmac.new(grant.key, new_body, hashlib.sha256).hexdigest()
            self.assertTrue(
                capture_signed_publisher(journal, grant, new_body, new_signature, received)
            )
            self.assertEqual(journal.capture(raw(message="789", author="123")), "DUPLICATE")
            self.assertEqual(journal.status()["receipts"], 2)
            other = PublisherGrant("synthetic", b"x" * 32, SCOPE, timedelta(seconds=10))
            with self.assertRaises(ValueError):
                capture_signed_publisher(journal, other, body, signature, received)
