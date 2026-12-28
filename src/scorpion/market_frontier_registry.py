"""Private single-writer holdout consumption registry with externally pinned heads.

Conservatively refuses reuse of any declared study/event/record across campaigns,
including FIT. Scope is this journal; renamed or fabricated identities, rollback
without external head, and external journals are not independently detected.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import stat
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

from .execution_meta_labels import _unique_json
from .market_asset_memory import GENESIS, MAX_BYTES, MAX_REPORT_BYTES, _connect
from .market_intelligence_assets import digest, pinned
from .market_research_frontier import analyze_frontier, verify_frontier
from .provenance import canonical_json, stable_hash

MAX_BATCHES = 512
_IDENTITIES = ("study", "source_event_sha256", "source_record_sha256")


def initialize(path: Path) -> None:
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o077):
        raise ValueError("private registry directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as db, db:
        db.execute("CREATE TABLE batches (seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, "
                   "head TEXT UNIQUE NOT NULL, payload BLOB NOT NULL)")


class Admission:
    def __init__(self) -> None:
        self.identities: dict[str, set[str]] = {name: set() for name in _IDENTITIES}
        self.intervals: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.as_of = 0
        self.claims = 0

    def consume(self, report: dict[str, Any]) -> None:
        verify_frontier(report)
        if report["as_of_ms"] < self.as_of:
            raise ValueError("registry clock regression")
        pending: dict[str, list[tuple[int, int]]] = defaultdict(list)
        # Extend both ends by each campaign's embargo: conservatively reject
        # overlapping declared leakage group windows across batches.
        for row in report["admission_claims"]:
            for field in _IDENTITIES:
                if row[field] in self.identities[field]:
                    raise ValueError("campaign evidence already consumed")
            group = row["leakage_group"]
            start = row["feature_start_ms"]-report["embargo_ms"]
            end = row["label_available_ms"]+report["embargo_ms"]
            previous = self.intervals.get(group, [])
            # Prior intervals are merged, sorted and disjoint.
            position = bisect_right(previous, (end, 10**30))-1
            if position >= 0 and previous[position][1] >= start:
                raise ValueError("cross-campaign declared leakage interval")
            pending[group].append((start, end))
        for row in report["admission_claims"]:
            for field in _IDENTITIES:
                self.identities[field].add(row[field])
            self.claims += 1
        for group, additions in pending.items():
            merged: list[tuple[int, int]] = []
            for start, end in sorted(self.intervals[group]+additions):
                if merged and start <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            self.intervals[group] = merged
        self.as_of = report["as_of_ms"]


def _link(seq: int, parent: str, report: dict[str, Any]) -> str:
    return stable_hash(("scorpion.frontier-registry.v1", seq, parent, report))


def _scan(db: sqlite3.Connection, expected: str) -> tuple[int, int, Admission]:
    digest(expected)
    count, total, largest = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(payload)),0),COALESCE(MAX(length(payload)),0) "
        "FROM batches"
    ).fetchone()
    if count > MAX_BATCHES or total > MAX_BYTES or largest > MAX_REPORT_BYTES:
        raise ValueError("registry storage bound")
    admission = Admission()
    prev = GENESIS
    for index, (seq, parent, head, raw) in enumerate(db.execute(
        "SELECT seq,parent,head,payload FROM batches ORDER BY seq"
    ), 1):
        report = _unique_json(raw)
        if (seq != index or parent != prev or _link(seq, parent, report) != head
                or canonical_json(report).encode() != raw):
            raise ValueError("registry link integrity")
        admission.consume(report)
        prev = head
    if prev != expected:
        raise ValueError("registry expected head mismatch")
    return count, total, admission


def verify(path: Path, expected: str) -> dict[str, object]:
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        count, total, admission = _scan(db, expected)
    return {"head": expected, "campaigns": count, "claims": admission.claims,
            "canonical_bytes": total, "source_authenticity_verified": False,
            "authorizes_orders": False}


def append(path: Path, report: dict[str, Any], expected: str) -> str:
    """Call with a report recomputed from pinned source files by a trusted caller."""
    verify_frontier(report)
    raw = canonical_json(report).encode()
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("registry report size")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        count, total, admission = _scan(db, expected)
        if count >= MAX_BATCHES or total+len(raw) > MAX_BYTES:
            raise ValueError("registry storage bound")
        admission.consume(report)
        head = _link(count+1, expected, report)
        db.execute("INSERT INTO batches VALUES (?,?,?,?)", (count+1, expected, head, raw))
    return head


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init, check, add = (sub.add_parser(x) for x in ("init", "verify", "append"))
    for command in (init, check, add):
        command.add_argument("--journal", type=Path, required=True)
    for command in (check, add):
        command.add_argument("--expected-head", required=True)
    for kind in ("plan", "tape", "gate"):
        add.add_argument("--"+kind, type=Path, required=True)
        add.add_argument("--"+kind+"-sha256", required=True)
    add.add_argument("--as-of-ms", type=int, required=True)
    args = parser.parse_args()
    try:
        output: dict[str, object]
        if args.command == "init":
            initialize(args.journal)
            output = {"head": GENESIS}
        elif args.command == "verify":
            output = verify(args.journal, args.expected_head)
        else:
            report = analyze_frontier(pinned(args.plan, args.plan_sha256, 4 << 20),
                                      pinned(args.tape, args.tape_sha256, 32 << 20),
                                      pinned(args.gate, args.gate_sha256, 4 << 20),
                                      plan_pin=args.plan_sha256, tape_pin=args.tape_sha256,
                                      gate_pin=args.gate_sha256, as_of=args.as_of_ms)
            output = {"head": append(args.journal, report, args.expected_head)}
        print(canonical_json({**output, "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"FRONTIER_REGISTRY_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
