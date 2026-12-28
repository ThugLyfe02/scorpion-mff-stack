"""Bounded offline snapshot journal. Local hashes are not signatures."""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from .basilisk_assessment import Assessment
from .basilisk_knowledge_snapshot import snapshot

GENESIS = "0" * 64
MAX_ROWS = 10000
MAX_BYTES = 64 * 1024 * 1024


def _digest(previous: str, raw: bytes) -> str:
    return hashlib.sha256(bytes.fromhex(previous) + raw).hexdigest()


def _verify(db: sqlite3.Connection, expected: str) -> tuple[int, int]:
    previous = GENESIS
    total = count = 0
    for seq, parent, raw, digest in db.execute(
        "SELECT seq, parent, payload, digest FROM research_snapshots ORDER BY seq"
    ):
        count += 1
        total += len(raw)
        if count > MAX_ROWS or total > MAX_BYTES:
            raise ValueError("journal bound")
        if seq != count or parent != previous or digest != _digest(previous, raw):
            raise ValueError("journal integrity")
        previous = digest
    if previous != expected:
        raise ValueError("journal head mismatch")
    return count, total


def initialize(path: Path) -> None:
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS research_snapshots ("
            "seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, "
            "payload BLOB NOT NULL, digest TEXT NOT NULL UNIQUE)"
        )


def verify(path: Path, expected: str) -> int:
    """Verify against an independently retained head, including rollback detection."""
    with sqlite3.connect(path) as db:
        db.execute("BEGIN")
        return _verify(db, expected)[0]


def append(path: Path, assessment: Assessment, expected: str) -> str:
    """Append atomically, rejecting stale heads and bounded journal overflow."""
    raw = snapshot(assessment)
    with sqlite3.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        count, total = _verify(db, expected)
        if count >= MAX_ROWS or total + len(raw) > MAX_BYTES:
            raise ValueError("journal bound")
        digest = _digest(expected, raw)
        db.execute(
            "INSERT INTO research_snapshots VALUES (?, ?, ?, ?)",
            (count + 1, expected, raw, digest),
        )
    return digest
