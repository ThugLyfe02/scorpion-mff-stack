import pytest

from scorpion.basilisk_evidence_capital import EvidenceCapital, Observation, account


def test_transitive_overlap_and_conflict() -> None:
    rows = (
        Observation("a", "claim", ("dataset",), 1, 4),
        Observation("b", "claim", ("dataset", "method"), 1, 5),
        Observation("c", "claim", ("method",), -1, 6),
        Observation("d", "claim", ("other",), 1, 7),
        Observation("e", "claim", ("third",), -1, 8),
    )
    expected = (EvidenceCapital("claim", 5, 3, 1, 1, 1, 30),)
    assert account(rows) == expected
    assert account(tuple(reversed(rows))) == expected


def test_claims_separate_and_empty() -> None:
    rows = (
        Observation("a", "z", ("root",), 1, 0),
        Observation("b", "a", ("root",), -1, 0),
    )
    assert account(rows) == (
        EvidenceCapital("a", 1, 1, 0, 1, 0, 0),
        EvidenceCapital("z", 1, 1, 1, 0, 0, 0),
    )
    assert account(()) == ()


@pytest.mark.parametrize("row", [
    Observation("a", "claim", (), 1, 1),
    Observation("a", "claim", ("root", "root"), 1, 1),
    Observation("a", "claim", ("root",), 0, 1),
    Observation("a", "claim", ("root",), 1, -1),
    Observation("", "claim", ("root",), 1, 1),
])
def test_reject_invalid_observation(row: Observation) -> None:
    with pytest.raises(ValueError):
        account((row,))


def test_duplicate_identity() -> None:
    row = Observation("a", "claim", ("root",), 1, 1)
    with pytest.raises(ValueError):
        account((row, row))
