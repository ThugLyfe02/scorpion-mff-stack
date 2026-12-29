"""Durable local storage for signed forward-source evidence, not a gateway.

Replay verifies each signed batch and chain head. Independent checkpoints are
required at export to detect rollback; local storage alone cannot prove truth.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import Claim, TrustKey, verify
from .apex_forward_receipts import (
    GENESIS,
    Batch,
    CaptureReview,
    Checkpoint,
    Observation,
    Scope,
    SignedBatch,
    review,
)
from .provenance import canonical_json, stable_hash

MAX_BATCHES = 4096
MAX_EVENTS = 150_000
MAX_ROW_BYTES = 3_000_000
MAX_SPOOL_BYTES = 128_000_000


@dataclass(frozen=True, slots=True)
class Head:
    scope_sha256: str
    count: int
    head_sha256: str
    last_sequence: int
    last_close_ms: int
    last_signed_ms: int
    last_received_ms: int
    events: int

    def checkpoint(self) -> Checkpoint:
        return Checkpoint(self.scope_sha256, self.count, self.head_sha256, self.last_sequence)


def _connect(path: Path) -> sqlite3.Connection:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > MAX_SPOOL_BYTES:
        raise ValueError("bounded private receipt spool required")
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA max_page_count=32768")
    return db


def initialize(path: Path, scope: Scope, observer: TrustKey) -> None:
    if observer.role != "SOURCE_OBSERVER":
        raise ValueError("source observer required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE header(binding TEXT NOT NULL)")
        db.execute("INSERT INTO header VALUES (?)", (stable_hash((scope, observer)),))
        db.execute("CREATE TABLE batches(ordinal INTEGER PRIMARY KEY, payload TEXT NOT NULL,"
                   " digest TEXT NOT NULL)")
        db.execute("COMMIT")
    finally:
        db.close()


def _advance(scope: Scope, observer: TrustKey, state: Head, signed: SignedBatch) -> Head:
    b, claim = signed.batch, signed.claim
    verify(claim, observer, "apex-forward-batch", "SOURCE_OBSERVER", stable_hash(b))
    if (b.scope_sha256 != state.scope_sha256 or b.ordinal != state.count+1
            or b.previous_sha256 != state.head_sha256
            or not state.last_close_ms <= b.opened_ms < b.closed_ms <= scope.ends_ms
            or claim.signed_ms < max(b.closed_ms, state.last_signed_ms)
            or b.ordinal > MAX_BATCHES or state.events+len(b.events) > MAX_EVENTS):
        raise ValueError("spool chain, chronology or bounds")
    seq, clock = state.last_sequence, state.last_received_ms
    for e in b.events:
        if (e.sequence <= seq or e.received_ms < clock or e.channel not in scope.channels
                or not b.opened_ms <= e.received_ms < b.closed_ms):
            raise ValueError("spool observation chronology or scope")
        seq, clock = e.sequence, e.received_ms
    return Head(state.scope_sha256, b.ordinal, stable_hash(signed), seq, b.closed_ms,
                claim.signed_ms, clock, state.events+len(b.events))


def _decode(raw: str) -> SignedBatch:
    if len(raw.encode("utf-8")) > MAX_ROW_BYTES:
        raise ValueError("spool row too large")
    d = json.loads(raw)
    b = dict(d["batch"])
    signed = SignedBatch(Batch(events=tuple(Observation(**r) for r in b.pop("events")), **b),
                         Claim(**d["claim"]))
    if raw != canonical_json(signed):
        raise ValueError("spool row not canonical")
    return signed


def _read(db: sqlite3.Connection, scope: Scope,
          observer: TrustKey) -> tuple[Head, tuple[SignedBatch, ...]]:
    if db.execute("SELECT binding FROM header").fetchall() != [(stable_hash((scope, observer)),)]:
        raise ValueError("spool binding")
    state = Head(stable_hash(scope), 0, GENESIS, 0, scope.starts_ms, 0, scope.starts_ms, 0)
    batches: list[SignedBatch] = []
    for ordinal, raw, head in db.execute(
        "SELECT ordinal,payload,digest FROM batches ORDER BY ordinal LIMIT ?", (MAX_BATCHES+1,)
    ):
        signed = _decode(raw)
        state = _advance(scope, observer, state, signed)
        if ordinal != state.count or head != state.head_sha256:
            raise ValueError("spool digest mismatch")
        batches.append(signed)
    return state, tuple(batches)


def append(path: Path, scope: Scope, observer: TrustKey, signed: SignedBatch) -> Head:
    """Serialized append: concurrent writers cannot commit two heads at one ordinal."""
    raw = canonical_json(signed)
    if len(raw.encode("utf-8")) > MAX_ROW_BYTES:
        raise ValueError("spool row too large")
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        state, _ = _read(db, scope, observer)
        result = _advance(scope, observer, state, signed)
        db.execute("INSERT INTO batches VALUES (?,?,?)", (result.count, raw, result.head_sha256))
        db.execute("COMMIT")
        return result
    finally:
        db.close()


def head(path: Path, scope: Scope, observer: TrustKey) -> Head:
    db = _connect(path)
    try:
        db.execute("BEGIN")
        state, _ = _read(db, scope, observer)
        return state
    finally:
        db.close()


def export(path: Path, scope: Scope, observer: TrustKey, checkpoint: Checkpoint,
           claim: Claim, custodian: TrustKey) -> CaptureReview:
    db = _connect(path)
    try:
        db.execute("BEGIN")
        state, batches = _read(db, scope, observer)
        if state.checkpoint() != checkpoint:
            raise ValueError("spool checkpoint mismatch or rollback")
        return review(scope, batches, checkpoint, claim, custodian, observer)
    finally:
        db.close()
