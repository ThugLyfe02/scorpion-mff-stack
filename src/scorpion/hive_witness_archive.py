"""Private, bounded append-only archive of declared synthetic regression cases."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from .hive_cross_order_modelcheck import cases, matches, replay_witness, row
from .hive_fastlane_bundle import canonical, digest, read_report
from .hive_paper_audit import audit

GENESIS = "0" * 64
MAX_RECORDS = 256
MAX_RECORD_BYTES = 32_768
FIELDS = frozenset({
    "schema", "authority", "revision_claim", "source_report_sha256", "witness_id",
    "archived_actual_sha256", "case", "historical_failure_verified",
})


def _hex(value: object, size: int) -> str:
    if not isinstance(value, str) or len(value) != size or any(
        c not in "0123456789abcdef" for c in value
    ):
        raise ValueError("invalid archive digest or revision")
    return value


def _private_parent(path: Path) -> None:
    parent = path.parent
    info = parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("existing owner-only archive directory required")


def _connect(path: Path) -> sqlite3.Connection:
    _private_parent(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("owner-only archive file required")
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=5)
    db.execute("PRAGMA synchronous=FULL")
    return db


def initialize(path: Path) -> None:
    """Create a new archive, never repair or replace an existing file."""
    _private_parent(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE witness_entries(seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, "
            "head TEXT UNIQUE NOT NULL, payload BLOB NOT NULL)",
        )
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@dataclass(frozen=True, slots=True)
class Entry:
    sequence: int
    head: str
    payload: dict[str, object]


def _payload(raw: bytes) -> dict[str, object]:
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_RECORD_BYTES:
        raise ValueError("archive payload exceeds bounds")
    value = json.loads(raw)
    if not isinstance(value, dict) or set(value) != FIELDS or canonical(value) != raw:
        raise ValueError("invalid canonical archive payload")
    if (value["schema"], value["authority"]) != (
        "hive-witness-archive-entry-v1", "SYNTHETIC_REVIEW_ONLY",
    ) or value["historical_failure_verified"] is not False:
        raise ValueError("archive scope mismatch")
    _hex(value["revision_claim"], 40)
    for name in ("source_report_sha256", "witness_id", "archived_actual_sha256"):
        _hex(value[name], 64)
    if hashlib.sha256(canonical(value["case"])).hexdigest() != value["witness_id"]:
        raise ValueError("case pin differs")
    return cast(dict[str, object], value)


def _head(parent: str, sequence: int, payload: dict[str, object]) -> str:
    return digest(["hive-witness-chain-v1", parent, sequence, payload])


def _scan(db: sqlite3.Connection, expected: str) -> tuple[Entry, ...]:
    _hex(expected, 64)
    previous = GENESIS
    rows: list[Entry] = []
    identities: set[tuple[object, object]] = set()
    for seq, parent, head, raw in db.execute(
        "SELECT seq,parent,head,payload FROM witness_entries ORDER BY seq LIMIT ?",
        (MAX_RECORDS + 1,),
    ):
        if len(rows) >= MAX_RECORDS or seq != len(rows) + 1 or parent != previous:
            raise ValueError("invalid archive sequence or bound")
        payload = _payload(raw)
        identity = (payload["revision_claim"], payload["witness_id"])
        if identity in identities or head != _head(previous, seq, payload):
            raise ValueError("archive chain or identity differs")
        identities.add(identity)
        rows.append(Entry(seq, head, payload))
        previous = head
    if previous != expected:
        raise ValueError("external archive head mismatch")
    return tuple(rows)


def _insert(db: sqlite3.Connection, entry: Entry, parent: str) -> None:
    db.execute("INSERT INTO witness_entries VALUES (?,?,?,?)",
               (entry.sequence, parent, entry.head, canonical(entry.payload)))


def append(
    path: Path, expected_head: str, witness: dict[str, object],
    revision: str, report_pin: str,
) -> str:
    """Record only a case in the frozen domain; historical verdict is an unverified label."""
    _hex(revision, 40)
    _hex(report_pin, 64)
    if len(canonical(witness)) > MAX_RECORD_BYTES:
        raise ValueError("witness exceeds archive bound")
    # Reconstruct the known model case before storage, not from supplied expectations.
    replay = replay_witness(witness)
    current = replay["current"]
    if not isinstance(current, dict):
        raise ValueError("invalid replay")
    payload = {
        "schema": "hive-witness-archive-entry-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "revision_claim": revision, "source_report_sha256": report_pin,
        "witness_id": witness["witness_id"], "archived_actual_sha256": digest(witness["actual"]),
        "case": current["case"], "historical_failure_verified": False,
    }
    encoded = canonical(payload)
    payload = _payload(encoded)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        entries = _scan(db, expected_head)
        for entry in entries:
            if (entry.payload["revision_claim"], entry.payload["witness_id"]) == (
                revision, witness["witness_id"],
            ):
                if canonical(entry.payload) != encoded:
                    raise ValueError("conflicting prior declaration")
                return expected_head
        if len(entries) == MAX_RECORDS:
            raise ValueError("archive capacity reached")
        sequence = len(entries) + 1
        head = _head(expected_head, sequence, payload)
        _insert(db, Entry(sequence, head, payload), expected_head)
        return head


def qualify(path: Path, expected_head: str) -> dict[str, object]:
    """Revalidate every archived case against one enumeration of the current model domain."""
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        entries = _scan(db, expected_head)
    pending: dict[bytes, list[Entry]] = {}
    for entry in entries:
        pending.setdefault(canonical(entry.payload["case"]), []).append(entry)
    results: list[dict[str, object]] = []
    if pending:
        for case in cases():
            key = canonical(asdict(case))
            matched = pending.pop(key, None)
            if matched is None:
                continue
            actual = audit(case.intents, case.events, case.snapshot)
            for member in matched:
                results.append({
                    "sequence": member.sequence, "entry_head": member.head,
                    "witness_id": member.payload["witness_id"],
                    "result": "NO_LONGER_REPRODUCES" if matches(case, actual)
                    else "REPRODUCED_FAILURE", "current": row(case, actual),
                })
            if not pending:
                break
    if pending:
        raise ValueError("archived case outside frozen domain")
    results.sort(key=lambda item: cast(int, item["sequence"]))
    body = {
        "schema": "hive-witness-archive-review-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "head": expected_head, "entries": len(entries), "results": results,
        "reproduced_failures": sum(r["result"] == "REPRODUCED_FAILURE" for r in results),
        "historical_failure_verified": False, "external_readiness": "NOT_TESTED",
    }
    return {**body, "report_sha256": digest(body)}


def synthetic_rehearsal() -> dict[str, object]:
    """Exercise the actual archive, using an intentionally mutated synthetic verdict."""
    case = next(c for c in cases() if c.variant == "cross_order_collision")
    actual = audit(case.intents, case.events, case.snapshot)
    fixture = row(case, replace(actual, reason="MATCHED", disposition="MATCHED_SYNTHETIC"))
    witness = {**fixture, "witness_id": digest(fixture["case"])}
    with TemporaryDirectory() as directory:
        path = Path(directory) / "synthetic.db"
        initialize(path)
        head = append(path, GENESIS, witness, "a" * 40, digest(witness))
        report = qualify(path, head)
    return {"evidence_class": "SYNTHETIC_MUTATION_FIXTURE", "review": report}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("synthetic")
    init = sub.add_parser("init")
    init.add_argument("path", type=Path)
    add = sub.add_parser("append")
    add.add_argument("path", type=Path)
    add.add_argument("--head", required=True)
    add.add_argument("--witness", type=Path, required=True)
    add.add_argument("--revision", required=True)
    add.add_argument("--report-pin", required=True)
    check = sub.add_parser("qualify")
    check.add_argument("path", type=Path)
    check.add_argument("--head", required=True)
    args = parser.parse_args()
    try:
        if args.command == "synthetic":
            rehearsal = synthetic_rehearsal()
            print(json.dumps(rehearsal, sort_keys=True))
            review = rehearsal["review"]
            if not isinstance(review, dict) or review["reproduced_failures"] != 0:
                raise SystemExit(1)
        elif args.command == "init":
            initialize(args.path)
            print(GENESIS)
        elif args.command == "append":
            print(append(args.path, args.head, read_report(args.witness),
                         args.revision, args.report_pin))
        else:
            result = qualify(args.path, args.head)
            print(json.dumps(result, sort_keys=True))
            if result["reproduced_failures"] != 0:
                raise SystemExit(1)
    except (ValueError, OSError, sqlite3.Error, RecursionError):
        raise SystemExit("WITNESS_ARCHIVE_REFUSED") from None


if __name__ == "__main__":
    main()
