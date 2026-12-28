"""Bounded, transactionally appended research memory with externally pinned heads.

Rollback detection requires the independently retained expected head. This is
not a trusted timestamp, independent evidence admission, or execution ledger.
Uses SQLite rollback-journal mode, not WAL, for this low-rate offline writer.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any, cast

from .execution_meta_labels import _unique_json
from .market_intelligence_assets import analyze, digest, pinned, verify_report
from .provenance import canonical_json, stable_hash

GENESIS = "0"*64
MAX_ROWS = 1024
MAX_BYTES = 128 << 20
MAX_REPORT_BYTES = 16 << 20
_SCHEMA = """
CREATE TABLE IF NOT EXISTS asset_reports (
  seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, digest TEXT NOT NULL UNIQUE,
  report_sha256 TEXT NOT NULL UNIQUE, payload BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS asset_studies (
  identity TEXT PRIMARY KEY, seq INTEGER NOT NULL REFERENCES asset_reports(seq)
);
CREATE TABLE IF NOT EXISTS asset_trials (
  identity TEXT PRIMARY KEY, seq INTEGER NOT NULL REFERENCES asset_reports(seq)
);
"""


def _private(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError("private regular journal required")
    parent = path.parent
    info = parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("private journal directory required")


def initialize(path: Path) -> None:
    """Create only a new private journal. No implicit creation from read or append."""
    info = path.parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("private journal directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as db, db:
        db.executescript(_SCHEMA)


def _connect(path: Path) -> sqlite3.Connection:
    _private(path)
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True, timeout=5)
    try:
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        if mode != "delete":
            raise ValueError("research journal mode mismatch")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        return db
    except Exception:
        db.close()
        raise


def _link(seq: int, parent: str, payload: dict[str, Any]) -> str:
    return stable_hash(("scorpion.market-memory.v1", seq, parent, payload))


def _scan(db: sqlite3.Connection, expected: str) -> tuple[int, int, set[str], set[str], int]:
    digest(expected)
    prev = GENESIS
    seen: dict[str, int] = {}
    trials: dict[str, int] = {}
    count = size = last_as_of = 0
    n, total, largest = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(length(payload)),0), COALESCE(MAX(length(payload)),0) "
        "FROM asset_reports"
    ).fetchone()
    if n > MAX_ROWS or total > MAX_BYTES or largest > MAX_REPORT_BYTES:
        raise ValueError("research journal storage bound")
    for seq, parent, head, report_sha, raw in db.execute(
        "SELECT seq,parent,digest,report_sha256,payload FROM asset_reports ORDER BY seq"
    ):
        count += 1
        size += len(raw)
        if (count > MAX_ROWS or size > MAX_BYTES or len(raw) > MAX_REPORT_BYTES
                or seq != count or parent != prev):
            raise ValueError("research journal boundary or link")
        report = cast(dict[str, Any], _unique_json(raw))
        verify_report(report)
        if (report["report_sha256"] != report_sha or _link(seq, parent, report) != head
                or canonical_json(report).encode() != raw or report["as_of_ms"] < last_as_of):
            raise ValueError("research journal integrity")
        for row in report["memory"]:
            identity = row["study"]
            if identity in seen or row["exit_ms"] > report["as_of_ms"]:
                raise ValueError("reused or unelapsed archived study")
            seen[identity] = seq
        for identity in report["research_trial_ids"]:
            if identity in trials:
                raise ValueError("reused research trial")
            trials[identity] = seq
        last_as_of, prev = report["as_of_ms"], head
    if prev != expected:
        raise ValueError("expected journal head mismatch")
    for table, wanted in (("asset_studies", seen), ("asset_trials", trials)):
        indexed: dict[str, int] = {}
        for identity, seq in db.execute(f"SELECT identity,seq FROM {table}"):
            if len(indexed) >= len(wanted) or identity not in wanted:
                raise ValueError("journal index overflow or foreign identity")
            indexed[identity] = seq
        if indexed != wanted:
            raise ValueError("journal index mismatch")
    return count, size, set(seen), set(trials), last_as_of


def verify(path: Path, expected: str) -> dict[str, object]:
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        count, size, identities, trial_ids, _ = _scan(db, expected)
    return {"head": expected, "reports": count, "archived_studies": len(identities),
            "canonical_bytes": size, "archived_trials": len(trial_ids), "authorizes_orders": False,
            "source_authenticity_verified": False}


def append(path: Path, report: dict[str, Any], expected: str) -> str:
    """Append recomputed report once; archive all elapsed studies, including missing marks."""
    verify_report(report)
    raw = canonical_json(report).encode()
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("report byte bound")
    identities = {row["study"] for row in report["memory"]}
    trial_ids = set(report["research_trial_ids"])
    if any(row["exit_ms"] > report["as_of_ms"] for row in report["memory"]):
        raise ValueError("pending studies cannot be archived")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        count, size, seen, trials, last_as_of = _scan(db, expected)
        if (count >= MAX_ROWS or size+len(raw) > MAX_BYTES or seen & identities
                or trials & trial_ids or report["as_of_ms"] < last_as_of):
            raise ValueError("journal bound, study reuse or clock regression")
        head = _link(count+1, expected, report)
        db.execute("INSERT INTO asset_reports VALUES (?,?,?,?,?)",
                   (count+1, expected, head, report["report_sha256"], raw))
        db.executemany("INSERT INTO asset_studies VALUES (?,?)",
                       [(key, count+1) for key in sorted(identities)])
        db.executemany("INSERT INTO asset_trials VALUES (?,?)",
                       [(key, count+1) for key in sorted(trial_ids)])
    return head


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest="command", required=True)
    init = cmd.add_parser("init")
    check = cmd.add_parser("verify")
    add = cmd.add_parser("append")
    for sub in (init, check, add):
        sub.add_argument("--journal", type=Path, required=True)
    for sub in (check, add):
        sub.add_argument("--expected-head", required=True)
    for kind in ("plan", "tape"):
        add.add_argument("--"+kind, type=Path, required=True)
        add.add_argument("--"+kind+"-sha256", required=True)
    add.add_argument("--as-of-ms", type=int, required=True)
    args = p.parse_args()
    try:
        result: dict[str, object]
        if args.command == "init":
            initialize(args.journal)
            result = {"head": GENESIS}
        elif args.command == "verify":
            result = verify(args.journal, args.expected_head)
        else:
            # No user-provided report claims are trusted by the CLI.
            report = analyze(pinned(args.plan, args.plan_sha256, 4 << 20),
                             pinned(args.tape, args.tape_sha256, 32 << 20),
                             plan_pin=args.plan_sha256, tape_pin=args.tape_sha256,
                             as_of=args.as_of_ms)
            result = {"head": append(args.journal, report, args.expected_head)}
        print(canonical_json({**result, "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"MARKET_MEMORY_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
