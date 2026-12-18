"""Isolated, authorized Options King evidence intake; never an execution queue."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .domain import RawDiscordMessage
from .durable_ingress import append_raw_with_receipt
from .options_king_campaign import CaptureScope
from .options_king_publisher import PublisherGrant

_SCHEMA = """
CREATE TABLE capture_identity (version INTEGER NOT NULL, scope_digest TEXT NOT NULL);
CREATE TABLE capture_gaps (seq INTEGER PRIMARY KEY, observed_utc TEXT NOT NULL,
    reason TEXT NOT NULL);
CREATE TABLE raw_discord_events (
    raw_event_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL, author_id TEXT NOT NULL, source_ts_utc TEXT NOT NULL,
    received_ts_utc TEXT NOT NULL, edited_ts_utc TEXT, referenced_message_id TEXT,
    content TEXT NOT NULL, content_sha256 TEXT NOT NULL,
    UNIQUE(message_id, content_sha256, edited_ts_utc)
);
CREATE TABLE raw_processing (
    raw_event_id TEXT PRIMARY KEY REFERENCES raw_discord_events(raw_event_id),
    status TEXT NOT NULL DEFAULT 'PENDING', updated_ts_utc TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE raw_receipt_order (
    receipt_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id TEXT NOT NULL UNIQUE REFERENCES raw_discord_events(raw_event_id)
);
"""
_GAPS = frozenset({
    "disconnect", "permission_missing", "uncached_edit", "source_delete",
    "callback_failure", "startup_failure", "unobserved_interval", "unmaterialized_signal",
})


class CaptureJournal:
    """Private SQLite evidence only, with scope pinned for the lifetime of a campaign."""

    def __init__(self, path: Path, scope: CaptureScope, approval_ref: str) -> None:
        if not scope.allowed_authors or scope.max_lag.total_seconds() <= 0:
            raise ValueError("nonempty scope and positive lag required")
        if not approval_ref.strip():
            raise ValueError("owner authorization reference required")
        self.path = path.absolute()
        self.scope = scope
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError("symlink capture path refused")
        if not self.path.parent.is_dir() or self.path.parent.stat().st_mode & 0o077:
            raise ValueError("capture directory must be private (0700)")
        payload = json.dumps(
            [sorted(scope.allowed_authors), scope.max_lag.total_seconds(), approval_ref],
            separators=(",", ":"),
        )
        digest = hashlib.sha256(payload.encode()).hexdigest()
        created = False
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not self.path.is_file() or self.path.stat().st_mode & 0o077:
                raise ValueError("capture file must be private (0600)") from None
        else:
            os.close(fd)
            created = True
        with closing(sqlite3.connect(self.path)) as db:
            if created:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")
                db.executescript(_SCHEMA)
                db.execute("INSERT INTO capture_identity VALUES (1, ?)", (digest,))
                db.commit()
            else:
                # Never initialize a general-purpose or damaged database in place.
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_identity'"
                ).fetchone()
                if not exists:
                    raise ValueError("not an isolated capture database")
                identities = db.execute(
                    "SELECT version, scope_digest FROM capture_identity"
                ).fetchall()
                if identities != [(1, digest)]:
                    raise ValueError("capture scope changed; use a new reviewed campaign")
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name IN "
                    "('proposed_effects', 'approvals', 'signal_events')"
                ).fetchone():
                    raise ValueError("execution-capable database refused")
        if not created:
            # A restart cannot establish completeness of an unobserved interval.
            self.gap("unobserved_interval")

    def capture(self, raw: RawDiscordMessage) -> str:
        if not self.scope.admit(raw):
            return "REJECTED_SCOPE_OR_TIME"
        return "CAPTURED" if append_raw_with_receipt(self.path, raw) else "DUPLICATE"

    def gap(self, reason: str) -> None:
        if reason not in _GAPS:
            raise ValueError("unknown gap reason")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute(
                "INSERT INTO capture_gaps(observed_utc, reason) VALUES (?, ?)",
                (datetime.now(UTC).isoformat(), reason),
            )

    def status(self) -> dict[str, int | str]:
        # Never return caller IDs, message bodies, credentials or trading instructions.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            receipts = int(db.execute("SELECT COUNT(*) FROM raw_receipt_order").fetchone()[0])
            raw_count = int(db.execute("SELECT COUNT(*) FROM raw_discord_events").fetchone()[0])
            pending = int(db.execute("SELECT COUNT(*) FROM raw_processing").fetchone()[0])
            gaps = int(db.execute("SELECT COUNT(*) FROM capture_gaps").fetchone()[0])
            revisions = int(db.execute(
                "SELECT COUNT(*) FROM raw_discord_events WHERE edited_ts_utc IS NOT NULL"
            ).fetchone()[0])
        return {
            "authority": "CAPTURE_ONLY",
            "coverage": "UNPROVEN" if gaps == 0 else "GAP_REVIEW_REQUIRED",
            "integrity": "COUNTS_MATCH" if receipts == raw_count == pending else "REVIEW",
            "receipts": receipts,
            "revisions": revisions,
            "gaps": gaps,
        }


def capture_signed_publisher(
    journal: CaptureJournal,
    grant: PublisherGrant,
    body: bytes,
    signature_hex: str,
    received_at: datetime,
) -> bool:
    """Share receipt identity with the bot; the separately approved grant authenticates the feed.

    A false result is not a durable acknowledgement. The caller must distinguish
    verification failure from replay via a separately reviewed transport contract.
    """
    if grant.scope != journal.scope:
        raise ValueError("publisher grant differs from pinned capture scope")
    return grant.capture(
        body, signature_hex, received_at, lambda raw: journal.capture(raw) == "CAPTURED",
    )
