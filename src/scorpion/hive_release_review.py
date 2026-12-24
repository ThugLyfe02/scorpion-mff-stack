"""Offline release-evidence milestone; review only, with no deployment authority."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from .hive_paper_audit import Action, Event, Intent, Observation, State, audit
from .hive_qualification import run_qualification
from .hive_replay_matrix import fixture, run_matrix

# Fixed child program, only for a throwaway database in the local test directory.
_CHILD = """
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute('PRAGMA journal_mode=WAL')
con.execute('PRAGMA synchronous=FULL')
con.execute('BEGIN IMMEDIATE')
con.execute('INSERT INTO fixture VALUES (?, ?)', ('new', 7))
if sys.argv[2] == 'committed':
    con.commit()
os._exit(73)
"""


@dataclass(frozen=True, slots=True)
class Result:
    name: str
    passed: bool
    detail: str


def crash_rehearsal() -> tuple[Result, ...]:
    results: list[Result] = []
    with TemporaryDirectory() as directory:
        for mode in ("uncommitted", "committed"):
            path = Path(directory) / f"{mode}.db"
            with closing(sqlite3.connect(path)) as con, con:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=FULL")
                con.execute("CREATE TABLE fixture (id TEXT PRIMARY KEY, value INTEGER NOT NULL)")
                con.execute("INSERT INTO fixture VALUES (?, ?)", ("original", 3))
            try:
                child = subprocess.run(
                    [sys.executable, "-c", _CHILD, str(path), mode],
                    capture_output=True, timeout=5, check=False,
                )
                with closing(sqlite3.connect(path)) as con:
                    rows = con.execute("SELECT id, value FROM fixture ORDER BY id").fetchall()
                    integrity = con.execute("PRAGMA integrity_check").fetchall()
                expected = [("original", 3)] if mode == "uncommitted" else [
                    ("new", 7), ("original", 3),
                ]
                passed = child.returncode == 73 and rows == expected and integrity == [("ok",)]
                detail = "abrupt_process_exit_and_exact_rows" if passed else "recovery_mismatch"
            except (OSError, sqlite3.Error, subprocess.TimeoutExpired):
                passed, detail = False, "recovery_error"
            results.append(Result(f"sqlite_{mode}", passed, detail))
    return tuple(results)


def regression_memory() -> tuple[Result, ...]:
    """Pinned reproductions of previously covered failure modes, not production incidents."""
    intent = (Intent("fixture", 5),)
    accepted = Event(1, "accept", "fixture", Action.ACCEPT)
    filled = Event(2, "fill", "fixture", Action.FILL, 5)
    expected = (Observation("fixture", State.FILLED, 5),)
    fixtures = (
        ("duplicate_event_conflict", (
            accepted, filled, Event(3, "fill", "fixture", Action.FILL, 4),
        ), expected, "CONFLICTING_EVENT_ID"),
        ("unresolved_cancellation", (
            accepted, Event(2, "cancel", "fixture", Action.CANCEL_REQUEST),
        ), expected, "UNRESOLVED_ORDER"),
        ("terminal_snapshot_disagreement", (accepted, filled),
         (Observation("fixture", State.FILLED, 4),), "SNAPSHOT_STATE_MISMATCH"),
        ("receipt_sequence_gap", (
            accepted, Event(3, "fill", "fixture", Action.FILL, 5),
        ), expected, "SEQUENCE_GAP_OR_REORDER"),
    )
    return tuple(
        Result(name, actual.reason == reason and actual.disposition == "BLOCKED",
               actual.evidence_digest)
        for name, events, snapshot, reason in fixtures
        for actual in (audit(intent, events, snapshot),)
    )


def differential(seed_count: int = 64) -> Result:
    """Independent quantity oracle for valid synthetic histories, not state-machine equivalence."""
    if type(seed_count) is not int or not 1 <= seed_count <= 256:
        raise ValueError("invalid seed count")
    compared = 0
    for seed in range(seed_count):
        sample = fixture(seed, 16)
        # Deliberately simple independent calculation, not the audit transition implementation.
        expected = {
            intent.order_id: sum(
                e.quantity for e in sample.events
                if e.order_id == intent.order_id and e.action == Action.FILL
            )
            for intent in sample.intents
        }
        result = audit(sample.intents, sample.events, sample.snapshot)
        actual = {item.order_id: item.filled for item in result.observations}
        if (
            actual != expected or len(result.observations) != len(expected)
            or result.reason != "MATCHED" or result.disposition != "MATCHED_SYNTHETIC"
        ):
            return Result("quantity_differential", False, f"seed={seed}")
        compared += len(expected)
    return Result("quantity_differential", True, f"orders={compared}")


def performance_budget(samples: tuple[int, ...], limit_ns: int) -> bool:
    if (
        len(samples) != 3 or type(limit_ns) is not int or limit_ns <= 0
        or any(type(s) is not int or s <= 0 for s in samples)
    ):
        raise ValueError("invalid timing evidence")
    return max(samples) <= limit_ns


def manifest(revision: str = "LOCAL_UNPINNED") -> dict[str, object]:
    if revision != "LOCAL_UNPINNED" and (
        len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision)
    ):
        raise ValueError("invalid revision")
    fixed = run_qualification()
    matrix_reports: list[dict[str, object]] = []
    timings: list[int] = []
    for _ in range(3):
        start = time.perf_counter_ns()
        matrix_reports.append(run_matrix())
        timings.append(max(1, time.perf_counter_ns() - start))
    matrix_ok = all(
        report["failed"] == 0 and report["total"] == 512 for report in matrix_reports
    ) and all(report == matrix_reports[0] for report in matrix_reports)
    results = (
        Result("fixed_qualification", fixed["failed"] == 0 and fixed["total"] == 61,
               str(fixed["evidence_digest"])),
        Result("matrix_reproducibility", matrix_ok, str(matrix_reports[0]["evidence_digest"])),
        Result("matrix_absolute_budget", performance_budget(tuple(timings), 5_000_000_000),
               "max_5_seconds_per_run"),
        *regression_memory(),
        differential(),
        *crash_rehearsal(),
    )
    body: dict[str, object] = {
        "schema": "hive-release-review-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "revision_claim": revision,
        "result": "READY_FOR_REVIEW" if all(row.passed for row in results) else "BLOCKED",
        "checks": [asdict(row) for row in results],
        "matrix_runs_ns": timings,
        "matrix_median_ns": median(timings),
        "matrix_limit_ns": 5_000_000_000,
        "historical_performance_comparison": "NOT_ENABLED",
        "crash_scope": "TEMPORARY_SYNTHETIC_SQLITE_WAL",
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    return {**body, "manifest_sha256": hashlib.sha256(encoded).hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", default="LOCAL_UNPINNED")
    args = parser.parse_args()
    report = manifest(args.revision)
    print(json.dumps(report, sort_keys=True))
    if report["result"] != "READY_FOR_REVIEW":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
