"""Dual-attested, bounded normalized capture admission, without network or order authority.

An external checkpoint is mandatory. Signatures attribute declarations to pinned
keys, not to the vendor, and do not establish exchange license or trusted time.
The journal is a low-rate admission archive, not an exchange packet recorder.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any, cast

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex, _unique_json
from .institutional_book import Book, BookEvent
from .institutional_evidence_vault import _read
from .institutional_filings import MAX_NS
from .institutional_flow import Print, Quote, symbol
from .market_asset_memory import GENESIS, _connect
from .market_intelligence_assets import digest, integer
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

POLICY = "scorpion.capture-policy.v1"
SEGMENT = "scorpion.capture-segment.v1"
MAX_SEGMENTS = 2048
MAX_RECORDS = 100_000
MAX_SEGMENT_BYTES = 2 << 20
MAX_TOTAL_BYTES = 128 << 20
_SCHEMA = """
CREATE TABLE capture_segments (
    seq INTEGER PRIMARY KEY, head TEXT UNIQUE NOT NULL, payload BLOB NOT NULL
);
CREATE TABLE capture_policy (pin TEXT NOT NULL CHECK(length(pin)=64));
"""


def _policy(policy: dict[str, Any], pin: str) -> None:
    _fields(policy, {"schema", "authority", "data_class", "dataset", "stream", "instrument",
                     "producer_key", "reviewer_key", "entitlement_reference_sha256",
                     "valid_from_ns", "valid_until_ns", "max_lag_ns", "max_records"})
    if (policy["schema"], policy["authority"]) != (POLICY, "NORMALIZED_RESEARCH_ONLY"):
        raise ValueError("capture policy scope")
    if policy["data_class"] not in ("SYNTHETIC", "DECLARED_ENTITLED"):
        raise ValueError("capture data class")
    if stable_hash(policy) != digest(pin):
        raise ValueError("capture policy pin")
    for field in ("dataset", "stream", "instrument"):
        symbol(policy[field])
    producer = _hex(policy["producer_key"], 32)
    reviewer = _hex(policy["reviewer_key"], 32)
    if producer == reviewer:
        raise ValueError("distinct producer and reviewer keys required")
    digest(policy["entitlement_reference_sha256"])
    start = integer(policy["valid_from_ns"], 1, MAX_NS)
    integer(policy["valid_until_ns"], start, MAX_NS)
    integer(policy["max_lag_ns"], 1, 86_400*10**9)
    integer(policy["max_records"], 1, 4096)


def signing_bytes(role: str, payload: dict[str, Any]) -> bytes:
    if role not in ("producer", "reviewer"):
        raise ValueError("capture signing role")
    return b"scorpion.capture.v1\0"+role.encode()+b"\0"+canonical_json(payload).encode()


def _signature(key: object, sig: object, role: str, payload: dict[str, Any]) -> None:
    try:
        Ed25519PublicKey.from_public_bytes(_hex(key, 32)).verify(
            _hex(sig, 64), signing_bytes(role, payload))
    except InvalidSignature as exc:
        raise ValueError("capture signature invalid") from exc


class _Replay:
    def __init__(self, policy: dict[str, Any]) -> None:
        self.policy = policy
        self.head = GENESIS
        self.segments = self.records = self.known = self.reviewed = self.byte_count = 0
        self.identities: set[str] = set()
        self.prints: dict[str, Print] = {}
        self.book = Book(stream=policy["stream"], instrument=policy["instrument"],
                         replenishment_ns=100_000)

    def add(self, envelope: dict[str, Any], as_of: int) -> None:
        _fields(envelope, {"segment", "producer_signature", "review", "reviewer_signature"})
        segment, review = envelope["segment"], envelope["review"]
        _fields(segment, {"schema", "policy_sha256", "sequence", "parent", "created_ns",
                          "first_record", "records", "normalized_sha256"})
        _fields(review, {"segment_sha256", "reviewed_ns", "decision", "policy_sha256"})
        p = self.policy
        pin = stable_hash(p)
        if (segment["schema"], segment["policy_sha256"], segment["parent"]) != (
                SEGMENT, pin, self.head):
            raise ValueError("capture chain or scope")
        if integer(segment["sequence"], 1, MAX_SEGMENTS) != self.segments+1:
            raise ValueError("capture segment discontinuity")
        if integer(segment["first_record"], 1, MAX_RECORDS) != self.records+1:
            raise ValueError("capture record discontinuity")
        created = integer(segment["created_ns"], p["valid_from_ns"], p["valid_until_ns"])
        reviewed = integer(review["reviewed_ns"], max(created, self.reviewed),
                           min(as_of, p["valid_until_ns"]))
        if (review["segment_sha256"], review["policy_sha256"], review["decision"]) != (
            stable_hash(segment), pin, "ADMIT_NORMALIZED_RESEARCH"):
            raise ValueError("capture review binding")
        _signature(p["producer_key"], envelope["producer_signature"], "producer", segment)
        _signature(p["reviewer_key"], envelope["reviewer_signature"], "reviewer", review)
        rows = segment["records"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= p["max_records"]:
            raise ValueError("capture segment row bound")
        if stable_hash(rows) != digest(segment["normalized_sha256"]):
            raise ValueError("normalized bytes commitment")
        if self.records+len(rows) > MAX_RECORDS:
            raise ValueError("capture archive row capacity")
        for row in rows:
            _fields(row, {"source_id", "kind", "data"})
            identity = digest(row["source_id"])
            if identity in self.identities:
                raise ValueError("duplicate source event")
            data = row["data"]
            if row["kind"] == "QUOTE":
                event: Quote | Print | BookEvent = Quote(**data)
            elif row["kind"] == "PRINT":
                event = Print(**data)
                prior = self.prints.get(event.identity)
                if prior is None and event.revision != 0:
                    raise ValueError("orphan print correction")
                if prior is not None and (event.revision != prior.revision+1
                        or event.known_ns <= prior.known_ns or prior.cancelled
                        or event.event_ns != prior.event_ns or event.venue != prior.venue):
                    raise ValueError("conflicting print revision")
                self.prints[event.identity] = event
            elif row["kind"] == "BOOK":
                event = BookEvent(**data)
                self.book.apply(event)
            else:
                raise ValueError("unsupported capture record")
            if event.instrument != p["instrument"]:
                raise ValueError("capture instrument scope")
            integer(event.event_ns, p["valid_from_ns"], created)
            integer(event.known_ns, max(event.event_ns, self.known), created)
            if event.known_ns-event.event_ns > p["max_lag_ns"]:
                raise ValueError("capture lateness bound")
            self.known = event.known_ns
            self.identities.add(identity)
        raw = canonical_json(envelope).encode()
        self.byte_count += len(raw)
        if len(raw) > MAX_SEGMENT_BYTES or self.byte_count > MAX_TOTAL_BYTES:
            raise ValueError("capture archive byte capacity")
        self.head = stable_hash(("scorpion.capture-link.v1", self.head, envelope))
        self.segments += 1
        self.records += len(rows)
        self.reviewed = reviewed

    def report(self) -> dict[str, Any]:
        report = {"schema": "scorpion.capture-admission.v1", "authority": "RESEARCH_ONLY",
                  "head": self.head, "segments": self.segments, "records": self.records,
                  "normalized_bytes": self.byte_count, "last_knowledge_ns": self.known,
                  "last_review_ns": self.reviewed, "policy_sha256": stable_hash(self.policy),
                  "data_class": self.policy["data_class"], "vendor_authenticity_verified": False,
                  "entitlement_independently_verified": False, "authorizes_orders": False,
                  "authorizes_model_promotion": False, "authorizes_redistribution": False}
        return {**report, "report_sha256": stable_hash(report)}


def initialize(path: Path, policy: dict[str, Any], pin: str) -> None:
    _policy(policy, pin)
    parent = path.parent.lstat()
    if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        raise ValueError("private journal directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as db, db:
        db.executescript(_SCHEMA)
        db.execute("INSERT INTO capture_policy VALUES(?)", (pin,))


def _object(raw: bytes) -> dict[str, Any]:
    result = _unique_json(raw)
    if not isinstance(result, dict) or canonical_json(result).encode() != raw:
        raise ValueError("canonical capture object required")
    return cast(dict[str, Any], result)


def _scan(db: sqlite3.Connection, policy: dict[str, Any], pin: str,
          expected: str, as_of: int) -> _Replay:
    _policy(policy, pin)
    digest(expected)
    integer(as_of, policy["valid_from_ns"], MAX_NS)
    if db.execute("SELECT pin FROM capture_policy").fetchall() != [(pin,)]:
        raise ValueError("journal policy binding")
    n, total, largest = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(payload)),0),COALESCE(MAX(length(payload)),0) "
        "FROM capture_segments").fetchone()
    if n > MAX_SEGMENTS or total > MAX_TOTAL_BYTES or largest > MAX_SEGMENT_BYTES:
        raise ValueError("capture storage capacity")
    state = _Replay(policy)
    for seq, head, raw in db.execute("SELECT seq,head,payload FROM capture_segments ORDER BY seq"):
        state.add(_object(raw), as_of)
        if seq != state.segments or head != state.head:
            raise ValueError("capture journal tampering")
    if state.head != expected:
        raise ValueError("external checkpoint conflict")
    return state


def verify(path: Path, policy: dict[str, Any], pin: str,
           expected: str, as_of: int) -> dict[str, Any]:
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        return _scan(db, policy, pin, expected, as_of).report()


def drain(path: Path, spool: Path, policy: dict[str, Any], pin: str,
          expected: str, as_of: int, limit: int = 8) -> dict[str, Any]:
    """Atomic bounded prefix. Retain spool bytes until independent checkpoint advances."""
    integer(limit, 1, 64)
    info = spool.lstat()

    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077):
        raise ValueError("private spool directory required")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        state = _scan(db, policy, pin, expected, as_of)
        for _ in range(limit):
            next_path = spool / f"segment-{state.segments+1:08d}.json"
            try:
                raw = _read(next_path, MAX_SEGMENT_BYTES, private=True)
            except FileNotFoundError:
                break
            state.add(_object(raw), as_of)
            db.execute("INSERT INTO capture_segments VALUES(?,?,?)",
                       (state.segments, state.head, raw))
        return state.report()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "verify", "drain"))
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--policy-pin", required=True)
    parser.add_argument("--expected-head", default=None)
    parser.add_argument("--as-of-ns", type=int, required=True)
    parser.add_argument("--spool", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    policy = _object(_read(args.policy, 32 << 10, private=True))
    if args.command == "init":
        initialize(args.journal, policy, args.policy_pin)
        return
    if args.expected_head is None:
        parser.error("external checkpoint required")
    if args.command == "drain":
        if args.spool is None or args.receipt is None:
            parser.error("spool and unique private receipt path required")
        if args.receipt.exists() or args.receipt.is_symlink():
            parser.error("receipt must not exist")
        report = drain(args.journal, args.spool, policy, args.policy_pin,
                       args.expected_head, args.as_of_ns)
    else:
        report = verify(args.journal, policy, args.policy_pin, args.expected_head, args.as_of_ns)
    raw = canonical_json(report).encode()
    if args.receipt is not None:
        publish_private_artifact(args.receipt, raw)
    print(raw.decode())


if __name__ == "__main__":
    main()
