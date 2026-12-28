from dataclasses import replace

import pytest

from scorpion.basilisk_assessment import Assessment
from scorpion.basilisk_knowledge_snapshot import matches_snapshot, snapshot, snapshot_digest


def test_snapshot_identity() -> None:
    assessment = Assessment(("a",), (), (), ("b",))
    raw = snapshot(assessment)
    digest = snapshot_digest(assessment)
    assert matches_snapshot(raw, assessment, digest)
    assert not matches_snapshot(raw + b" ", assessment, digest)
    assert not matches_snapshot(raw, assessment, "0" * 64)
    assert not matches_snapshot(raw, replace(assessment, selected_research=()), digest)


def test_invalid_digest() -> None:
    assessment = Assessment((), (), (), ())
    with pytest.raises(ValueError, match="digest"):
        matches_snapshot(snapshot(assessment), assessment, "invalid")
