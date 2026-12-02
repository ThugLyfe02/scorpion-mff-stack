"""Fail-closed version screening for the paper worker's SQLite WAL storage."""
from __future__ import annotations

import sqlite3


def sqlite_wal_patch_supported(version: tuple[int, ...] | None = None) -> bool:
    """Upstream fixed releases, not verification of downstream vendor backports.

    See https://sqlite.org/wal.html#the_wal_reset_bug .
    3.52.0 was withdrawn; conservatively refuse that series.
    """
    value = sqlite3.sqlite_version_info if version is None else version
    return (
        value >= (3, 53, 0)
        or (3, 51, 3) <= value < (3, 52, 0)
        or (3, 50, 7) <= value < (3, 51, 0)
        or (3, 44, 6) <= value < (3, 45, 0)
    )
