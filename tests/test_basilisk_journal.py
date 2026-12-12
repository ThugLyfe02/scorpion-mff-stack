import sqlite3
from pathlib import Path

import pytest

from scorpion.basilisk_assessment import Assessment
from scorpion.basilisk_journal import GENESIS, append, initialize, verify


def test_persistence_and_stale_head(tmp_path: Path) -> None:
    path = tmp_path / "research.db"
    initialize(path)
    report = Assessment((), (), (), ("research",))
    first = append(path, report, GENESIS)
    second = append(path, report, first)
    assert verify(path, second) == 2
    with pytest.raises(ValueError, match="head mismatch"):
        append(path, report, first)
    assert verify(path, second) == 2


def test_tampered_payload(tmp_path: Path) -> None:
    path = tmp_path / "research.db"
    initialize(path)
    head = append(path, Assessment((), (), (), ()), GENESIS)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE research_snapshots SET payload = ?", (b"altered",))
    with pytest.raises(ValueError, match="integrity"):
        verify(path, head)


def test_rollback(tmp_path: Path) -> None:
    path = tmp_path / "research.db"
    initialize(path)
    head = append(path, Assessment((), (), (), ()), GENESIS)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM research_snapshots")
    with pytest.raises(ValueError, match="head mismatch"):
        verify(path, head)
