"""Durable research-only service loop and independently verifiable backup bundles."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .ledger import IntegrityError, Lake, canonical, digest, require_digest, utc
from .runtime_feed import RuntimeSignalFeed
from .supervisor import ResearchPolicy, Supervisor


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_status(path: Path, payload: dict[str, Any]) -> None:
    """Replace a mutable heartbeat atomically; never use it as an evidence anchor."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".heartbeat-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            f.write(canonical(payload) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _sync_directory(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def verify_bundle(bundle: Path, *, retained_anchor: tuple[int, str] | None = None) -> dict[str, Any]:
    """Verify bytes and independently replay the bundled DB on a temporary copy.

    An independently supplied anchor is necessary to prove continuity against
    wholesale replacement. A local manifest alone is not trusted timestamping.
    """
    manifest_path, database = bundle / "manifest.json", bundle / "evidence.sqlite"
    if any(p.is_symlink() or not p.is_file() for p in (manifest_path, database)):
        raise IntegrityError("bundle missing regular files")
    with manifest_path.open("rb") as f:
        content = f.read(65537)
    if len(content) > 65536:
        raise IntegrityError("oversized manifest")
    manifest = json.loads(content)
    checksum = manifest.pop("manifest_hash")
    if (
        manifest["schema"] != "scorpion.evidence.backup.v1"
        or digest(manifest) != checksum
        or manifest["execution_authority"] is not False
        or manifest["database_sha256"] != file_hash(database)
        or manifest["database_bytes"] != database.stat().st_size
    ):
        raise IntegrityError("backup manifest or database bytes do not match")
    expected = (manifest["sequence"], require_digest(manifest["ledger_head"]))
    if type(expected[0]) is not int or expected[0] < 0:
        raise IntegrityError("invalid backup sequence")
    # Opening Lake may change SQLite metadata; never modify the published copy.
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "verification.sqlite"
        shutil.copyfile(database, copy)
        verifier = Lake(copy)
        if verifier.verify(retained_anchor) != expected:
            raise IntegrityError("restored ledger does not match backup anchor")
    return {
        **manifest,
        "manifest_hash": checksum,
        "independent_anchor_verified": retained_anchor is not None,
    }


def publish_bundle(
    lake: Lake,
    destination: Path,
    *,
    retained_anchor: tuple[int, str] | None = None,
) -> dict[str, Any]:
    """Publish a complete, self-contained backup after independent restore verification."""
    destination.mkdir(parents=True, exist_ok=True)
    if destination.resolve() == lake.path.resolve():
        raise ValueError("distinct backup location required")
    with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=destination) as tmp:
        staging = Path(tmp) / "bundle"
        staging.mkdir(mode=0o700)
        database = staging / "evidence.sqlite"
        seq, head = lake.backup(database)
        # No mutable WAL file goes into the archive. Checkpoint after backup opens it.
        with Lake(database).connection() as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        os.chmod(database, 0o600)
        with database.open("rb") as f:
            os.fsync(f.fileno())
        payload = {
            "schema": "scorpion.evidence.backup.v1",
            "sequence": seq,
            "ledger_head": head,
            "database_bytes": database.stat().st_size,
            "database_sha256": file_hash(database),
            "timestamp_scope": "LOCAL_CLOCK_UNATTESTED",
            "execution_authority": False,
        }
        path = staging / "manifest.json"
        with path.open("x", encoding="utf8") as f:
            f.write(canonical({**payload, "manifest_hash": digest(payload)}) + "\n")
            f.flush()
            os.fsync(f.fileno())
        _sync_directory(staging)
        verified = verify_bundle(staging, retained_anchor=retained_anchor)
        final = destination / f"snapshot-{seq:020d}-{head}"
        if final.exists():
            # Same ledger head but possible differing operational queue contents:
            # preserve original immutable snapshot instead of silently replacing it.
            existing = verify_bundle(final, retained_anchor=retained_anchor)
            return {"path": str(final), **existing, "status": "ALREADY_PUBLISHED"}
        try:
            staging.rename(final)
        except OSError:
            if not final.is_dir():
                raise
            existing = verify_bundle(final, retained_anchor=retained_anchor)
            return {"path": str(final), **existing, "status": "ALREADY_PUBLISHED"}
        _sync_directory(destination)
    return {"path": str(final), **verified, "status": "PUBLISHED"}


def read_health(path: Path, *, max_age_seconds: float) -> dict[str, Any]:
    if not math.isfinite(max_age_seconds) or max_age_seconds <= 0:
        raise ValueError("invalid SLO")
    data = json.loads(path.read_text(encoding="utf8"))
    age = (datetime.now(UTC) - datetime.fromisoformat(data["at"])).total_seconds()
    healthy = 0 <= age <= max_age_seconds and data["state"] == "RUNNING"
    return {**data, "heartbeat_age_seconds": age, "healthy": healthy, "execution_authority": False}


def run_campaign_service(
    lake: Lake,
    runtime_feed: RuntimeSignalFeed,
    pipeline: str,
    policy: ResearchPolicy,
    *,
    worker: str,
    stop_file: Path,
    heartbeat: Path,
    iterations: int = 0,
    interval_seconds: float = 0.25,
) -> dict[str, Any]:
    """Single controlled signal capture + research cycle. Quote capture is separate."""
    if runtime_feed.policy.source != policy.signal_source:
        raise IntegrityError("signal intake source does not match pinned campaign policy")
    if not 0.01 <= interval_seconds <= 60 or iterations < 0:
        raise ValueError("invalid service bounds")
    if heartbeat.resolve() in {lake.path.resolve(), runtime_feed.runtime, stop_file.resolve()}:
        raise ValueError("heartbeat must be a distinct output")
    lake.verify()
    supervisor = Supervisor(lake, pipeline, policy, worker)
    supervisor.queue.reconcile()
    loops = 0
    last: dict[str, Any] = {}
    try:
        while (iterations == 0 or loops < iterations) and not stop_file.exists():
            begin = time.monotonic()
            intake = runtime_feed.poll()
            result = supervisor.step()
            loops += 1
            head = lake.head()
            last = {
                "state": "RUNNING",
                "at": utc(datetime.now(UTC)),
                "pipeline": pipeline,
                "iterations": loops,
                "intake": intake,
                "research": result,
                "ledger_anchor": list(head),
                "cycle_seconds": time.monotonic() - begin,
                "execution_authority": False,
            }
            write_status(heartbeat, last)
            if iterations == 0 or loops < iterations:
                time.sleep(interval_seconds)
    except Exception as exc:
        write_status(
            heartbeat,
            {
                "state": "FAILED",
                "at": utc(datetime.now(UTC)),
                "pipeline": pipeline,
                "failure_class": type(exc).__name__,
                "execution_authority": False,
            },
        )
        raise
    output = {
        **last,
        "state": "STOPPED",
        "at": utc(datetime.now(UTC)),
        "pipeline": pipeline,
        "iterations": loops,
        "execution_authority": False,
    }
    write_status(heartbeat, output)
    return output
