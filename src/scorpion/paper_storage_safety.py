"""Fail-closed version screening for the paper worker's SQLite WAL storage."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass


def sqlite_wal_patch_supported(version: tuple[int, ...] | None = None) -> bool:
    """Upstream fixed releases, not verification of downstream vendor backports.

    See https://sqlite.org/wal.html#the_wal_reset_bug .
    3.52.0 was withdrawn; conservatively refuse that series.
    """
    value = sqlite3.sqlite_version_info if version is None else version
    if len(value) != 3 or any(type(part) is not int or part < 0 for part in value):
        return False
    return (
        value >= (3, 53, 0)
        or (3, 51, 3) <= value < (3, 52, 0)
        or (3, 50, 7) <= value < (3, 51, 0)
        or (3, 44, 6) <= value < (3, 45, 0)
    )


@dataclass(frozen=True, slots=True)
class PaperStorageRuntime:
    sqlite_version: str
    wal_reset_fix_known: bool
    blocker: str | None
    certifies_storage: bool = False


def paper_storage_runtime(version: str | None = None) -> PaperStorageRuntime:
    value = sqlite3.sqlite_version if version is None else version
    match = re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)", value)
    fixed = bool(match) and sqlite_wal_patch_supported(
        tuple(int(part) for part in match.groups()) if match else (),
    )
    return PaperStorageRuntime(
        value, fixed, None if fixed else "sqlite_wal_reset_fix_not_verified",
    )


def require_paper_storage_runtime() -> None:
    if not paper_storage_runtime().wal_reset_fix_known:
        raise ValueError("SQLite WAL-reset fix required for network paper operation")
