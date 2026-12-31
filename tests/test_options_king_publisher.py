import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from unittest import TestCase

from scorpion.config import CHANNELS, GUILD_ID
from scorpion.domain import RawDiscordMessage
from scorpion.options_king_campaign import CaptureScope
from scorpion.options_king_publisher import PublisherGrant

NOW = datetime(2026, 12, 17, 16, tzinfo=UTC)
KEY = b"synthetic-fixture-key-not-a-real-secret"


class TestPublisherGrant(TestCase):
    def setUp(self) -> None:
        self.payload: dict[str, object] = {
            "schema": "scorpion.options-king.publisher.v1", "publisher": "fixture-grant",
            "sent_at": NOW.isoformat(), "source_at": NOW.isoformat(), "edited_at": None,
            "message_id": "123", "guild_id": GUILD_ID,
            "channel_id": CHANNELS["options-king"], "author_id": "456",
            "content": "synthetic fixture", "referenced_message_id": None,
        }
        self.grant = PublisherGrant(
            "fixture-grant", KEY, CaptureScope(frozenset({"456"}), timedelta(seconds=30)),
            timedelta(seconds=10),
        )
        self.seen: set[str] = set()

    def append(self, raw: RawDiscordMessage) -> bool:
        if raw.revision_id in self.seen:
            return False
        self.seen.add(raw.revision_id)
        return True

    def sign(self, body: bytes) -> str:
        return hmac.new(KEY, body, hashlib.sha256).hexdigest()

    def capture(self, received_at: datetime = NOW) -> bool:
        body = json.dumps(self.payload).encode()
        return self.grant.capture(body, self.sign(body), received_at, self.append)

    def test_valid_and_replay(self) -> None:
        self.assertTrue(self.capture())
        self.assertFalse(self.capture())
        self.assertEqual(len(self.seen), 1)

    def test_tampering_and_wrong_scope(self) -> None:
        body = json.dumps(self.payload).encode()
        self.assertFalse(self.grant.capture(body + b" ", self.sign(body), NOW, self.append))
        self.payload["channel_id"] = CHANNELS["etf-options"]
        self.assertFalse(self.capture())
        self.payload["channel_id"] = CHANNELS["options-king"]
        self.payload["author_id"] = "999"
        self.assertFalse(self.capture())
        self.assertFalse(self.seen)

    def test_reject_stale_future_and_duplicate_keys(self) -> None:
        self.assertFalse(self.capture(NOW + timedelta(seconds=11)))
        self.assertFalse(self.capture(NOW - timedelta(seconds=1)))
        body = json.dumps(self.payload).encode()
        duplicate = body[:-1] + b', "publisher":"fixture-grant"}'
        self.assertFalse(self.grant.capture(duplicate, self.sign(duplicate), NOW, self.append))

    def test_durable_write_failure_not_acknowledged(self) -> None:
        body = json.dumps(self.payload).encode()

        def fail(_: RawDiscordMessage) -> bool:
            raise OSError("simulated storage failure")

        with self.assertRaises(OSError):
            self.grant.capture(body, self.sign(body), NOW, fail)
