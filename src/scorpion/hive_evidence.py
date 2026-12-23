"""Point-in-time, read-only evidence audit for the isolated capture journal.

Not a promotion gate: authorization, completeness, and economic evidence require
separate independent review. No broker, signal parser or network dependencies.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .domain import RawDiscordMessage


@dataclass(frozen=True, slots=True)
class Receipt:
    sequence: int
    raw: RawDiscordMessage


@dataclass(frozen=True, slots=True)
class Snapshot:
    as_of: datetime
    receipts: tuple[Receipt, ...]
    latest: tuple[Receipt, ...]
    gap_count: int
    conflicts: int
    digest: str

    @property
    def disposition(self) -> str:
        return "REVIEW_REQUIRED" if self.gap_count or self.conflicts else "COVERAGE_UNPROVEN"


def load_snapshot(path: Path, as_of: datetime) -> Snapshot:
    """Read a consistent snapshot, retaining superseded revisions and ambiguities."""
    if as_of.utcoffset() is None or not path.is_file() or path.is_symlink():
        raise ValueError("existing journal and aware cutoff required")
    uri = path.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        identities = db.execute("SELECT version, scope_digest FROM capture_identity").fetchall()
        if len(identities) != 1 or identities[0]["version"] != 1:
            raise ValueError("invalid journal identity")
        scope_digest = identities[0]["scope_digest"]
        if not isinstance(scope_digest, str) or len(scope_digest) != 64:
            raise ValueError("invalid journal identity")
        if db.execute(
            "SELECT name FROM sqlite_master WHERE name IN "
            "('proposed_effects','approvals','signal_events')"
        ).fetchone():
            raise ValueError("execution-capable database refused")
        counts = db.execute(
            "SELECT (SELECT COUNT(*) FROM raw_discord_events), "
            "(SELECT COUNT(*) FROM raw_receipt_order), (SELECT COUNT(*) FROM raw_processing)"
        ).fetchone()
        rows = db.execute(
            "SELECT o.receipt_seq, r.* FROM raw_receipt_order o "
            "JOIN raw_discord_events r ON o.raw_event_id=r.raw_event_id "
            "JOIN raw_processing p ON p.raw_event_id=r.raw_event_id "
            "ORDER BY o.receipt_seq"
        ).fetchall()
        if tuple(counts) != (len(rows),) * 3:
            raise ValueError("orphan receipt or incomplete journal")
        gap_rows = db.execute(
            "SELECT observed_utc, reason FROM capture_gaps ORDER BY seq"
        ).fetchall()

    observed: list[Receipt] = []
    latest: dict[str, Receipt] = {}
    blocked: set[str] = set()
    digest = hashlib.sha256()
    digest.update(json.dumps(["hive-evidence-v1", scope_digest, as_of.isoformat()]).encode())
    for row in rows:
        raw = RawDiscordMessage(
            row["message_id"], row["guild_id"], row["channel_id"], row["author_id"],
            row["content"], datetime.fromisoformat(row["source_ts_utc"]),
            datetime.fromisoformat(row["received_ts_utc"]),
            datetime.fromisoformat(row["edited_ts_utc"]) if row["edited_ts_utc"] else None,
            row["referenced_message_id"],
        )
        if raw.received_ts_utc > as_of:
            continue
        revision = raw.edited_ts_utc or raw.source_ts_utc
        if not raw.source_ts_utc <= revision <= raw.received_ts_utc:
            raise ValueError("invalid receipt chronology")
        if raw.revision_id != row["raw_event_id"] or raw.content_sha256 != row["content_sha256"]:
            raise ValueError("receipt hash mismatch")
        receipt = Receipt(row["receipt_seq"], raw)
        observed.append(receipt)
        digest.update(json.dumps([
            receipt.sequence, raw.revision_id, raw.guild_id, raw.channel_id, raw.author_id,
            raw.source_ts_utc.isoformat(), raw.received_ts_utc.isoformat(),
            raw.referenced_message_id,
        ], separators=(",", ":")).encode())
        previous = latest.get(raw.message_id)
        if previous is not None:
            before = previous.raw
            old_revision = before.edited_ts_utc or before.source_ts_utc
            if (
                (before.guild_id, before.channel_id, before.author_id, before.source_ts_utc)
                != (raw.guild_id, raw.channel_id, raw.author_id, raw.source_ts_utc)
                or (revision == old_revision and raw.content_sha256 != before.content_sha256)
            ):
                blocked.add(raw.message_id)
            if revision < old_revision:
                continue
        latest[raw.message_id] = receipt

    gaps = 0
    for row in gap_rows:
        at = datetime.fromisoformat(row["observed_utc"])
        if at.utcoffset() is None:
            raise ValueError("invalid gap time")
        if at <= as_of:
            gaps += 1
            digest.update(json.dumps([at.isoformat(), row["reason"]]).encode())
    eligible = tuple(v for k, v in latest.items() if k not in blocked)
    return Snapshot(as_of, tuple(observed), eligible, gaps, len(blocked), digest.hexdigest())
