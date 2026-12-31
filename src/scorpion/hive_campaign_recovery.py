"""Bounded, offline backup and restore for the private HIVE campaign registry.

The archive and registry head must be pinned independently. No credentials,
raw broker evidence, external storage, or execution authority are implied.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import sys
import zipfile
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp
from time import monotonic
from typing import Any, cast

from . import hive_campaign_registry as registry
from .hive_fastlane_bundle import canonical, digest, read_report

MAX_DB_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 128 * 1024
MANIFEST = "manifest.json"
DATABASE = "registry.db"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _private_file(path: Path, limit: int) -> bytes:
    registry._private_parent(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or not 0 < info.st_size <= limit):
            raise ValueError("private recovery file bound or permissions")
        raw = stream.read(limit + 1)
        if len(raw) != info.st_size or len(raw) > limit:
            raise ValueError("recovery file changed or exceeded bound")
        return raw


def _publish(path: Path, raw: bytes) -> None:
    registry._private_parent(path)
    fd, name = mkstemp(prefix=".hive-recovery-", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            if stream.write(raw) != len(raw):
                raise OSError("short recovery write")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, path, follow_symlinks=False)
        dirfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        temp.unlink(missing_ok=True)


def _state(path: Path, scope: registry.Scope, head: str) -> registry.State:
    with closing(registry._connect(path)) as conn, conn:
        conn.execute("BEGIN")
        if conn.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
            raise ValueError("SQLite recovery integrity check failed")
        objects = conn.execute(
            "SELECT type,name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name",
        ).fetchall()
        if objects != [("table", "registry_entries"), ("table", "registry_meta")]:
            raise ValueError("unexpected registry schema objects")
        return registry._scan(conn, scope, head)


def _pins(state: registry.State) -> tuple[str, ...]:
    pins = {registry._hex(row["enrollment_record_sha256"])
            for row in state.enrollments.values()}
    pins.update(registry._hex(row["review_sha256"]) for row in state.closures.values())
    if len(pins) != state.count:
        raise ValueError("receipt roster cardinality mismatch")
    return tuple(sorted(pins))


def _snapshot(source: Path, target: Path, scope: registry.Scope, head: str) -> None:
    """Use SQLite backup, never copy a potentially inconsistent database file."""
    _state(source, scope, head)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(registry._connect(source)) as origin, closing(sqlite3.connect(target)) as saved:
        # Bound page volume before backup. A subsequent head check rejects a mixed
        # or advanced snapshot, including a concurrent campaign mutation.
        page_count = origin.execute("PRAGMA page_count").fetchone()[0]
        page_size = origin.execute("PRAGMA page_size").fetchone()[0]
        if page_count * page_size > MAX_DB_BYTES:
            raise ValueError("registry database exceeds recovery bound")
        deadline = monotonic() + 10

        def progress(status: int, remaining: int, total: int) -> None:
            if monotonic() > deadline or total * page_size > MAX_DB_BYTES:
                raise ValueError("registry backup resource bound")

        origin.backup(saved, pages=64, sleep=0.01, progress=progress)
    _state(target, scope, head)


def backup(source: Path, receipts: Path, scope: registry.Scope, head: str,
           output: Path) -> dict[str, object]:
    """Capture the pinned database and exact committed receipt roster."""
    registry._private_parent(output)
    with TemporaryDirectory(dir=output.parent) as tmp:
        scratch = Path(tmp)
        db = scratch / DATABASE
        _snapshot(source, db, scope, head)
        state = _state(db, scope, head)
        pins = _pins(state)
        copies = scratch / "receipts"
        copies.mkdir(mode=0o700)
        db_bytes = _private_file(db, MAX_DB_BYTES)
        data: dict[str, bytes] = {DATABASE: db_bytes}
        total = len(db_bytes)
        for pin in pins:
            artifact = registry._retained(receipts, pin)
            raw = canonical(artifact)
            total += len(raw)
            if total > MAX_ARCHIVE_BYTES - MAX_MANIFEST_BYTES:
                raise ValueError("archive content exceeds recovery bound")
            registry.retain(copies, artifact, pin)
            data["receipts/" + pin + ".json"] = raw
        registry.audit_artifacts(db, scope, head, copies)
        manifest = {
            "schema": "hive-campaign-recovery-v1", "scope": asdict(scope),
            "registry_head": head, "entries": state.count,
            "files": {name: _sha(raw) for name, raw in sorted(data.items())},
            "authorizes_orders": False,
        }
        encoded = canonical(manifest)
        if len(encoded) > MAX_MANIFEST_BYTES:
            raise ValueError("recovery manifest bound")
        buffer = io.BytesIO()
        # No compression makes expanded size predictable and avoids zip bombs.
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, raw in sorted({**data, MANIFEST: encoded}.items()):
                entry = zipfile.ZipInfo(name)
                entry.external_attr = 0o600 << 16
                archive.writestr(entry, raw)
        raw = buffer.getvalue()
        if len(raw) > MAX_ARCHIVE_BYTES:
            raise ValueError("recovery archive bound")
        _publish(output, raw)
    return {"archive_sha256": _sha(raw), "manifest_sha256": digest(manifest),
            "head": head, "entries": state.count, "retained_receipts": len(pins),
            "external_storage_verified": False, "authorizes_orders": False}


def _decode(raw: bytes, scope: registry.Scope, head: str) -> tuple[
    dict[str, object], dict[str, bytes],
]:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        names = [i.filename for i in infos]
        if (not 2 <= len(names) <= registry.MAX_ENTRIES + 2 or len(names) != len(set(names))
                or MANIFEST not in names or DATABASE not in names):
            raise ValueError("invalid recovery archive roster")
        total = 0
        for info in infos:
            name = info.filename
            if name == MANIFEST:
                limit = MAX_MANIFEST_BYTES
            elif name == DATABASE:
                limit = MAX_DB_BYTES
            elif name.startswith("receipts/") and name.endswith(".json"):
                registry._hex(name[len("receipts/"):-len(".json")])
                limit = registry.MAX_ROW_BYTES
            else:
                raise ValueError("unexpected recovery member")
            if (info.compress_type != zipfile.ZIP_STORED or info.flag_bits & 1
                    or not 0 < info.file_size <= limit
                    or info.compress_size != info.file_size):
                raise ValueError("recovery member size or codec")
            total += info.file_size
            if total > MAX_ARCHIVE_BYTES:
                raise ValueError("recovery archive expanded bound")
        data = {name: archive.read(name) for name in names}
    encoded = data.pop(MANIFEST)
    value = json.loads(encoded)
    if not isinstance(value, dict) or canonical(value) != encoded:
        raise ValueError("noncanonical recovery manifest")
    manifest = cast(dict[str, object], value)
    if (set(manifest) != {"schema", "scope", "registry_head", "entries", "files",
                          "authorizes_orders"}
            or manifest["schema"] != "hive-campaign-recovery-v1"
            or manifest["scope"] != asdict(scope) or manifest["registry_head"] != head
            or manifest["authorizes_orders"] is not False
            or type(manifest["entries"]) is not int
            or not 0 <= manifest["entries"] <= registry.MAX_ENTRIES
            or manifest["files"] != {name: _sha(blob) for name, blob in sorted(data.items())}):
        raise ValueError("recovery manifest mismatch")
    return manifest, data


def restore(archive: Path, expected_archive: str, scope: registry.Scope, head: str,
            destination: Path) -> dict[str, object]:
    """Restore only to a new private directory; verify before leaving it in place."""
    registry._hex(expected_archive)
    registry._hex(head)
    raw = _private_file(archive, MAX_ARCHIVE_BYTES)
    if _sha(raw) != expected_archive:
        raise ValueError("independently retained archive pin mismatch")
    manifest, data = _decode(raw, scope, head)
    registry._private_parent(destination)
    # mkdir is the exclusive reservation; an existing destination is never replaced.
    destination.mkdir(mode=0o700)
    try:
        db = destination / DATABASE
        copies = destination / "receipts"
        copies.mkdir(mode=0o700)
        for name, blob in data.items():
            _publish(destination / name, blob)
        state = _state(db, scope, head)
        pins = _pins(state)
        if (manifest["entries"] != state.count
                or set(data) != {DATABASE, *("receipts/" + p + ".json" for p in pins)}):
            raise ValueError("restored receipt roster does not match registry")
        retained = registry.audit_artifacts(db, scope, head, copies)
        # No success marker exists until all independent pins and receipts match.
        report = {
            "schema": "hive-campaign-recovery-review-v1", "archive_sha256": expected_archive,
            "head": head, "entries": state.count, "retained_receipts": len(pins),
            "retention": retained, "restored_integrity_verified": True,
            "raw_evidence_replayed": False, "external_storage_verified": False,
            "authorizes_orders": False,
        }
        _publish(destination / "restore-receipt.json", canonical(report))
        dirfd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("backup", "restore"):
        sub = subs.add_parser(name)
        sub.add_argument("--scope", type=Path, required=True)
        sub.add_argument("--head", required=True)
        sub.add_argument("--archive", type=Path, required=True)
        if name == "backup":
            sub.add_argument("--registry", type=Path, required=True)
            sub.add_argument("--receipts", type=Path, required=True)
        else:
            sub.add_argument("--archive-pin", required=True)
            sub.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        scope = registry.Scope(**cast(dict[str, Any], read_report(args.scope)))
        if args.command == "backup":
            result = backup(args.registry, args.receipts, scope, args.head, args.archive)
        else:
            result = restore(args.archive, args.archive_pin, scope, args.head, args.destination)
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, RecursionError, sqlite3.Error,
            zipfile.BadZipFile):
        print("CAMPAIGN_RECOVERY_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
