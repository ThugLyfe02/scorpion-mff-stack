"""Run a credential-free release host rehearsal on the intended paper filesystem."""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .aegis_hyperion import run_hyperion
from .paper_artifact_io import publish_private_artifact
from .paper_release_checks import contention_blockers, exact_revision, object_json
from .paper_storage_safety import paper_storage_runtime
from .provenance import canonical_json


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True,
        text=True, timeout=15,
    )
    return result.stdout.strip()


def _storage_trial(root: Path) -> bool:
    """Commit, abandon an uncommitted transaction, reopen and integrity-check WAL."""
    path = root / "probe.db"
    with closing(sqlite3.connect(path)) as writer:
        mode = writer.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        writer.execute("PRAGMA synchronous=FULL")
        writer.execute("CREATE TABLE probe(id INTEGER PRIMARY KEY, payload TEXT)")
        writer.execute("INSERT INTO probe VALUES (1, 'committed')")
        writer.commit()
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO probe VALUES (2, 'uncommitted')")
        with closing(sqlite3.connect(path)) as reader:
            visible = reader.execute("SELECT id FROM probe ORDER BY id").fetchall()
        if mode != "wal" or visible != [(1,)]:
            return False
    with closing(sqlite3.connect(path)) as recovered:
        return (
            recovered.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            and recovered.execute("SELECT id FROM probe ORDER BY id").fetchall() == [(1,)]
            and recovered.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        )


def probe_host(*, repo: Path, revision: str, state: Path,
               benchmark_output: Path) -> dict[str, object]:
    exact_revision(revision)
    repo, state = repo.resolve(strict=True), state.resolve(strict=True)
    started = datetime.now(UTC)
    blockers: list[str] = []
    if _git(repo, "rev-parse", "HEAD") != revision:
        blockers.append("host_revision_mismatch")
    if _git(repo, "status", "--porcelain", "--untracked-files=all"):
        blockers.append("host_checkout_dirty")
    if Path(__file__).resolve().parents[2] != repo:
        blockers.append("host_import_outside_checkout")
    if sys.version_info[:2] != (3, 13):
        blockers.append("host_python_not_pinned_minor")
    if not paper_storage_runtime().wal_reset_fix_known:
        blockers.append("host_sqlite_wal_fix_unverified")
    dependency_check = subprocess.run(
        [sys.executable, "-m", "pip", "check"], capture_output=True, timeout=60,
    )
    if dependency_check.returncode:
        blockers.append("host_dependency_conflict")
    free = shutil.disk_usage(state).free
    if free < 5 * 1024**3:
        blockers.append("host_storage_headroom")
    with tempfile.TemporaryDirectory(prefix="paper-host-", dir=state) as directory:
        root = Path(directory)
        if not _storage_trial(root):
            blockers.append("host_storage_trial_failed")
        # Force Hyperion's new synthetic databases onto the intended filesystem.
        previous = tempfile.tempdir
        try:
            tempfile.tempdir = str(root)
            benchmark = run_hyperion(core_count=5000, durable_count=256, candidates=2000)
        finally:
            tempfile.tempdir = previous
    raw = canonical_json(benchmark).encode()
    benchmark_pin = publish_private_artifact(benchmark_output, raw)
    blockers.extend(contention_blockers(object_json(raw)))
    if _git(repo, "rev-parse", "HEAD") != revision or _git(
        repo, "status", "--porcelain", "--untracked-files=all",
    ):
        blockers.append("host_checkout_changed_during_probe")
    return {
        "schema": "scorpion.paper-host-rehearsal.v1",
        "authority": "REVIEW_ONLY",
        "revision": revision,
        "started_at": started,
        "completed_at": datetime.now(UTC),
        "python": ".".join(map(str, sys.version_info[:3])),
        "sqlite": sqlite3.sqlite_version,
        "state_device": os.stat(state).st_dev,
        "free_bytes": free,
        "benchmark_sha256": benchmark_pin,
        "blockers": sorted(set(blockers)),
        "authorizes_orders": False,
        "certifies_production_isolation": False,
        "certifies_clock_sync": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "state", "benchmark-out", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        report = probe_host(repo=args.repo, revision=args.revision, state=args.state,
                            benchmark_output=args.benchmark_out)
        publish_private_artifact(args.out, canonical_json(report).encode())
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
        print('{"status":"HOST_REHEARSAL_FAILED","authorizes_orders":false}')
        return 1
    print(canonical_json(report))
    return int(bool(report["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())
