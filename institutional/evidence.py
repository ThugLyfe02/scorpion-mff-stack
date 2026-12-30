"""Immutable, bounded, point-in-time synthetic research evidence ledger.

SQLite is the small authoritative lab ledger, not a market-data warehouse.
Revisions are append-only; prior cutoffs never see late corrections.
"""
import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

MAX_ROWS = 10_000
PAGE_LIMIT = 250
NAME = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
 symbol TEXT NOT NULL, event_us INTEGER NOT NULL, known_us INTEGER NOT NULL,
 price REAL NOT NULL, digest TEXT NOT NULL UNIQUE,
 PRIMARY KEY(symbol,event_us,known_us)
);
CREATE TABLE IF NOT EXISTS snapshots (
 digest TEXT PRIMARY KEY, symbol TEXT NOT NULL, cutoff_us INTEGER NOT NULL,
 payload TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS obs_no_update BEFORE UPDATE ON observations
 BEGIN SELECT RAISE(ABORT,'immutable observations'); END;
CREATE TRIGGER IF NOT EXISTS obs_no_delete BEFORE DELETE ON observations
 BEGIN SELECT RAISE(ABORT,'immutable observations'); END;
CREATE TRIGGER IF NOT EXISTS snap_no_update BEFORE UPDATE ON snapshots
 BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END;
CREATE TRIGGER IF NOT EXISTS snap_no_delete BEFORE DELETE ON snapshots
 BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END;
"""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def micros(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be ISO-8601")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timestamp must be timezone aware")
    delta = dt.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def check_symbol(symbol):
    if not isinstance(symbol, str) or not NAME.fullmatch(symbol):
        raise ValueError("invalid synthetic symbol")
    return symbol


def bounded_integer(value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError("integer out of range")
    return value


@dataclass(frozen=True)
class Observation:
    symbol: str
    event_time: str
    known_time: str
    price: float

    def record(self):
        symbol = check_symbol(self.symbol)
        event, known = micros(self.event_time), micros(self.known_time)
        if known < event:
            raise ValueError("knowledge precedes event")
        if type(self.price) not in (int, float) or not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("invalid positive price")
        return [symbol, event, known, float(self.price)]


class Ledger:
    def __init__(self, path):
        self.path = Path(path).resolve()

    def writer(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def initialize(self):
        with closing(self.writer()) as conn, conn:
            conn.executescript(SCHEMA)

    def reader(self):
        connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=5)
        connection.execute("PRAGMA query_only=ON")
        return connection

    def admit_synthetic(self, observations):
        records = []
        for observation in observations:
            if len(records) == MAX_ROWS:
                raise ValueError("batch exceeds research bound")
            records.append(observation.record())
        if not records:
            raise ValueError("empty batch")
        with closing(self.writer()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in records:
                prior = conn.execute(
                    "SELECT digest FROM observations WHERE symbol=? AND event_us=? AND known_us=?",
                    row[:3],
                ).fetchone()
                hashed = digest(row)
                if prior:
                    if prior[0] != hashed:
                        raise ValueError("conflicting revision")
                    continue
                # Once a symbol/cutoff is sealed, reject backdated admission that
                # would alter the set of facts available at that cutoff.
                if conn.execute(
                    "SELECT 1 FROM snapshots WHERE symbol=? AND cutoff_us>=? LIMIT 1",
                    (row[0], row[2]),
                ).fetchone():
                    raise ValueError("late admission conflicts with sealed knowledge cutoff")
                conn.execute("INSERT INTO observations VALUES (?,?,?,?,?)", (*row, hashed))

    def seal(self, symbol, cutoff):
        symbol, cutoff_us = check_symbol(symbol), micros(cutoff)
        with closing(self.writer()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """SELECT o.event_us,o.known_us,o.price,o.digest FROM observations o
                WHERE o.symbol=? AND o.known_us<=? AND o.event_us<=?
                AND NOT EXISTS(SELECT 1 FROM observations later
                  WHERE later.symbol=o.symbol AND later.event_us=o.event_us
                  AND later.known_us<=? AND later.known_us>o.known_us)
                ORDER BY o.event_us LIMIT ?""",
                (symbol, cutoff_us, cutoff_us, cutoff_us, MAX_ROWS + 1),
            ).fetchall()
            if not rows or len(rows) > MAX_ROWS:
                raise ValueError("empty or oversized snapshot")
            payload = {"schema": 1, "scope": "synthetic-only", "symbol": symbol,
                       "cutoff_us": cutoff_us, "rows": [list(row) for row in rows]}
            key = digest(payload)
            conn.execute("INSERT OR IGNORE INTO snapshots VALUES (?,?,?,?)",
                         (key, symbol, cutoff_us, canonical(payload)))
            return key

    def load(self, key):
        if not isinstance(key, str) or not HASH.fullmatch(key):
            raise ValueError("invalid snapshot digest")
        with closing(self.reader()) as conn:
            row = conn.execute("SELECT payload FROM snapshots WHERE digest=?", (key,)).fetchone()
        if row is None:
            raise KeyError("snapshot not found")
        payload = json.loads(row[0])
        if digest(payload) != key or payload.get("scope") != "synthetic-only":
            raise RuntimeError("snapshot integrity/scope failure")
        return payload

    def page(self, key, offset=0, limit=100):
        bounded_integer(offset, 0, MAX_ROWS)
        bounded_integer(limit, 1, PAGE_LIMIT)
        payload = self.load(key)
        rows = payload["rows"]
        end = min(offset + limit, len(rows))
        return {"snapshot": key, "symbol": payload["symbol"], "cutoff_us": payload["cutoff_us"],
                "total": len(rows), "offset": offset, "next_offset": end if end < len(rows) else None,
                "columns": ["event_us", "known_us", "price", "observation_digest"],
                "rows": rows[offset:end]}
