"""Owner-authorized push envelope verifier; no Discord retrieval or receiver daemon.

Raw body is signed by a separately provisioned publisher. The isolated durable
writer owns replay deduplication; no broker or execution dependency.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .domain import RawDiscordMessage
from .options_king_campaign import CaptureScope, capture_authorized_revision

_FIELDS = frozenset({
    "schema", "publisher", "sent_at", "message_id", "guild_id", "channel_id", "author_id",
    "content", "source_at", "edited_at", "referenced_message_id",
})


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("invalid timestamp")
    ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if ts.utcoffset() is None:
        raise ValueError("timezone required")
    return ts.astimezone(UTC)


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,32}", value):
        raise ValueError("invalid Discord identifier")
    return value


@dataclass(frozen=True, slots=True, repr=False)
class PublisherGrant:
    """Pin to a grant provided by the channel owner, not a subscriber token."""

    publisher: str
    key: bytes
    scope: CaptureScope
    max_transport_age: timedelta

    def __post_init__(self) -> None:
        if (
            not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", self.publisher)
            or len(self.key) < 32
            or not timedelta(0) < self.max_transport_age <= timedelta(minutes=5)
        ):
            raise ValueError("invalid publisher grant")

    def capture(
        self, body: bytes, signature_hex: str, received_at: datetime,
        append: Callable[[RawDiscordMessage], bool],
    ) -> bool:
        """Verify exact publisher bytes, event chronology and scope before capture."""
        if (
            not 0 < len(body) <= 32_768 or received_at.utcoffset() is None
            or not re.fullmatch(r"[a-f0-9]{64}", signature_hex)
        ):
            return False
        expected = hmac.new(self.key, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature_hex):
            return False
        try:
            data = json.loads(body, object_pairs_hook=_pairs)
            if (
                not isinstance(data, dict) or data.keys() != _FIELDS
                or data["schema"] != "scorpion.options-king.publisher.v1"
                or data["publisher"] != self.publisher
            ):
                return False
            sent = _timestamp(data["sent_at"])
            source = _timestamp(data["source_at"])
            edited = None if data["edited_at"] is None else _timestamp(data["edited_at"])
            if (
                not source <= (edited or source) <= sent <= received_at
                or received_at - sent > self.max_transport_age
                or not isinstance(data["content"], str)
                or len(data["content"]) > 8000
            ):
                return False
            raw = RawDiscordMessage(
                _identifier(data["message_id"]), _identifier(data["guild_id"]),
                _identifier(data["channel_id"]), _identifier(data["author_id"]),
                data["content"], source, received_at, edited,
                None if data["referenced_message_id"] is None else
                _identifier(data["referenced_message_id"]),
            )
        except (ValueError, TypeError, RecursionError):
            return False
        # Propagate writer failure: never falsely acknowledge durable capture.
        return capture_authorized_revision(raw, self.scope, append)
