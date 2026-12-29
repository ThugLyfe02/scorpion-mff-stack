"""Append-only, content-addressed research lake with replayable truth snapshots.

A local hash chain is tamper-evident relative to an independently retained head,
not an externally trusted timestamp. Event availability is distinct from its
source timestamp and historical imports are explicitly labelled.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
SCHEMA_VERSION = 1
KINDS = frozenset(
    {
        "SIGNAL",
        "QUOTE",
        "TRADE",
        "BOOK",
        "REGIME",
        "NEWS",
        "MACRO",
        "DECISION",
        "FILL",
        "REJECTION",
        "LATENCY",
        "HUMAN",
        "PREDICTION",
        "OUTCOME",
        "COUNTERFACTUAL",
        "GENOME",
        "FALSIFICATION",
        "REPLICATION",
        "FORECAST",
        "REVIEW",
        "INCIDENT",
        "CHAOS",
        "CAPACITY",
        "MANIFEST",
        "DATASET",
        "RESEARCH",
        "STOCK_OBSERVATION",
        "STOCK_SOURCE_INDEX",
        "STOCK_CAPTURE",
        "STOCK_CAPTURE_CHECKPOINT",
        "STOCK_FORWARD_CERTIFICATE",
        "RESEARCH_JOB",
        "CAMPAIGN_CASE",
        "CAMPAIGN_RESULT",
        "EXCHANGE_CHECKPOINT",
        "OBSERVATION_CHECKPOINT",
        "CAMPAIGN_CERTIFICATE",
        "CAMPAIGN_REGISTRATION",
        "CAMPAIGN_SEAL",
        "CAMPAIGN_EVIDENCE",
    }
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS compound_meta (version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS compound_events (
  seq INTEGER PRIMARY KEY,
  event_id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  source TEXT NOT NULL,
  source_id TEXT NOT NULL,
  subject TEXT NOT NULL,
  occurred TEXT NOT NULL,
  available TEXT NOT NULL,
  ingested TEXT NOT NULL,
  provenance TEXT NOT NULL,
  payload TEXT NOT NULL,
  previous TEXT NOT NULL,
  digest TEXT NOT NULL UNIQUE,
  UNIQUE(source, source_id)
);
CREATE INDEX IF NOT EXISTS compound_causal
 ON compound_events(subject, available, seq);
CREATE INDEX IF NOT EXISTS compound_kind
 ON compound_events(kind, seq);
CREATE INDEX IF NOT EXISTS compound_quote_window
 ON compound_events(kind, provenance, subject, source, occurred, ingested, seq);
CREATE TRIGGER IF NOT EXISTS compound_no_update
 BEFORE UPDATE ON compound_events BEGIN SELECT RAISE(ABORT, 'immutable event'); END;
CREATE TRIGGER IF NOT EXISTS compound_no_delete
 BEFORE DELETE ON compound_events BEGIN SELECT RAISE(ABORT, 'immutable event'); END;
"""


class IntegrityError(RuntimeError):
    """Evidence is conflicting, invalid, or does not match an anchor."""


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def require_digest(value: str) -> str:
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("expected lowercase SHA-256")
    return value


def utc(value: str | datetime) -> str:
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timezone required")
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def nonempty(value: str) -> str:
    if not value.strip():
        raise ValueError("empty identifier")
    return value


@dataclass(frozen=True, slots=True)
class Event:
    kind: str
    source: str
    source_id: str
    subject: str
    occurred: str
    available: str
    provenance: str
    payload: Mapping[str, Any]

    def body(self) -> dict[str, Any]:
        if self.kind not in KINDS:
            raise ValueError(f"unknown event kind {self.kind}")
        if self.provenance not in {"OBSERVED", "HISTORICAL", "SYNTHETIC"}:
            raise ValueError("invalid provenance")
        occurred, available = utc(self.occurred), utc(self.available)
        if occurred > available:
            raise ValueError("source event cannot occur after availability")
        return {
            "kind": self.kind,
            "source": nonempty(self.source),
            "source_id": nonempty(self.source_id),
            "subject": nonempty(self.subject),
            "occurred": occurred,
            "available": available,
            "provenance": self.provenance,
            "payload": json.loads(canonical(dict(self.payload))),
        }

    @property
    def event_id(self) -> str:
        return digest(self.body())


@dataclass(frozen=True, slots=True)
class Record:
    seq: int
    event_id: str
    body: dict[str, Any]
    ingested: str
    previous: str
    digest: str

    def verify(self, expected_previous: str) -> None:
        if self.previous != expected_previous or digest(self.body) != self.event_id:
            raise IntegrityError(f"broken event chain at {self.seq}")
        expected = digest(
            {
                "version": SCHEMA_VERSION,
                "seq": self.seq,
                "event_id": self.event_id,
                "ingested": self.ingested,
                "previous": self.previous,
            }
        )
        if self.digest != expected:
            raise IntegrityError(f"record digest mismatch at {self.seq}")


@dataclass(frozen=True, slots=True)
class Snapshot:
    subject: str
    cutoff: str
    sequence: int
    head: str
    event_ids: tuple[str, ...]
    fingerprint: str


class Lake:
    """Single-writer serialized transactions, with deduplication and strict conflicts."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            versions = db.execute("SELECT version FROM compound_meta").fetchall()
            if not versions:
                db.execute("INSERT INTO compound_meta VALUES (?)", (SCHEMA_VERSION,))
            elif len(versions) != 1 or versions[0][0] != SCHEMA_VERSION:
                raise IntegrityError("unsupported evidence schema")
            db.commit()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("PRAGMA foreign_keys=ON")
            yield db
        finally:
            db.close()

    @staticmethod
    def _record(row: sqlite3.Row) -> Record:
        payload = json.loads(row["payload"])
        body = {
            key: row[key]
            for key in (
                "kind",
                "source",
                "source_id",
                "subject",
                "occurred",
                "available",
                "provenance",
            )
        }
        body["payload"] = payload
        return Record(
            row["seq"],
            row["event_id"],
            body,
            row["ingested"],
            row["previous"],
            row["digest"],
        )

    @staticmethod
    def _head(db: sqlite3.Connection) -> tuple[int, str]:
        row = db.execute(
            "SELECT seq,digest FROM compound_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        return (int(row[0]), str(row[1])) if row else (0, GENESIS)

    def head(self) -> tuple[int, str]:
        with self.connection() as db:
            return self._head(db)

    @staticmethod
    def _insert(
        db: sqlite3.Connection,
        body: dict[str, Any],
        ingested: str,
    ) -> str:
        event_id = digest(body)
        row = db.execute(
            "SELECT event_id FROM compound_events WHERE source=? AND source_id=?",
            (body["source"], body["source_id"]),
        ).fetchone()
        if row:
            if row[0] != event_id:
                raise IntegrityError("source revision changed; use explicit new source revision ID")
            return event_id
        if body["available"] > ingested:
            raise ValueError("future availability")
        seq, previous = Lake._head(db)
        last = db.execute("SELECT ingested FROM compound_events ORDER BY seq DESC LIMIT 1").fetchone()
        if last and ingested < last[0]:
            raise IntegrityError("ingestion clock regressed; do not backdate new evidence")
        seq += 1
        chain = digest(
            {
                "version": SCHEMA_VERSION,
                "seq": seq,
                "event_id": event_id,
                "ingested": ingested,
                "previous": previous,
            }
        )
        db.execute(
            "INSERT INTO compound_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                seq,
                event_id,
                body["kind"],
                body["source"],
                body["source_id"],
                body["subject"],
                body["occurred"],
                body["available"],
                ingested,
                body["provenance"],
                canonical(body["payload"]),
                previous,
                chain,
            ),
        )
        return event_id

    def append(self, events: Iterable[Event], *, now: datetime | None = None) -> tuple[str, ...]:
        bodies = tuple(event.body() for event in events)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            ingested = utc(now or datetime.now(UTC))
            try:
                ids = tuple(self._insert(db, body, ingested) for body in bodies)
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return ids

    def records(self, *, kind: str | None = None, through: int | None = None) -> tuple[Record, ...]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT * FROM compound_events WHERE (? IS NULL OR kind=?) "
                "AND (? IS NULL OR seq<=?) ORDER BY seq",
                (kind, kind, through, through),
            )
            return tuple(self._record(row) for row in rows)

    def verify(self, anchor: tuple[int, str] | None = None) -> tuple[int, str]:
        previous = GENESIS
        count = 0
        matched = anchor is None or anchor == (0, GENESIS)
        last_stamp = ""
        # Stream the verified immutable prefix under one read snapshot. Avoid
        # allocating a second copy of the market event lake for anchor checks.
        with self.connection() as db:
            db.execute("BEGIN")
            for row in db.execute("SELECT * FROM compound_events ORDER BY seq"):
                rec = self._record(row)
                count += 1
                if rec.seq != count:
                    raise IntegrityError("missing or reordered sequence")
                if rec.ingested < last_stamp or rec.body["available"] > rec.ingested:
                    raise IntegrityError("inconsistent evidence ingestion chronology")
                rec.verify(previous)
                previous, last_stamp = rec.digest, rec.ingested
                if anchor == (count, previous):
                    matched = True
            db.commit()
        if not matched:
            raise IntegrityError("independent anchor absent from history")
        return count, previous

    def snapshot(self, subject: str, cutoff: str, *, observed_only: bool = True) -> Snapshot:
        cutoff = utc(cutoff)
        with self.connection() as db:
            db.execute("BEGIN")
            seq, head = self._head(db)
            # Live truth requires data actually appended by the cutoff, not just an
            # old event timestamp added later. Historical mode is a distinct replay.
            ids = tuple(
                str(row[0])
                for row in db.execute(
                    "SELECT event_id FROM compound_events WHERE subject=? AND available<=? "
                    "AND (?=0 OR (provenance='OBSERVED' AND ingested<=?)) "
                    "AND kind IN ('SIGNAL','QUOTE','TRADE','BOOK','REGIME','NEWS','MACRO','LATENCY') "
                    "ORDER BY available,seq",
                    (subject, cutoff, observed_only, cutoff),
                )
            )
            db.commit()
        fingerprint = digest(
            {
                "subject": subject,
                "cutoff": cutoff,
                "sequence": seq,
                "head": head,
                "event_ids": ids,
                "observed_only": observed_only,
            }
        )
        return Snapshot(subject, cutoff, seq, head, ids, fingerprint)

    def get(self, event_id: str) -> Record:
        with self.connection() as db:
            row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (event_id,)).fetchone()
            if row is None:
                raise KeyError(event_id)
            return self._record(row)

    def backup(self, target: Path) -> tuple[int, str]:
        if target.resolve() == self.path.resolve() or target.exists():
            raise ValueError("backup target must be a new distinct path")
        with self.connection() as source, sqlite3.connect(target) as dest:
            source.backup(dest)
        return Lake(target).verify()


@dataclass(frozen=True, slots=True)
class DatasetIdentity:
    dataset_hash: str
    code_hash: str
    policy_hash: str
    assumptions_hash: str

    def key(self) -> str:
        return digest(
            {
                "dataset": require_digest(self.dataset_hash),
                "code": require_digest(self.code_hash),
                "policy": require_digest(self.policy_hash),
                "assumptions": require_digest(self.assumptions_hash),
            }
        )
