import pytest

from scorpion.basilisk_assessment import Assessment
from scorpion.basilisk_evidence_capital import EvidenceCapital
from scorpion.basilisk_knowledge_gap import Gap, inventory


def test_gap_inventory() -> None:
    report = Assessment(
        ("invalid",),
        (
            EvidenceCapital("contested", 2, 2, 1, 1, 0, 5),
            EvidenceCapital("supported", 1, 1, 1, 0, 0, 2),
        ),
        ("contested",),
        (),
    )
    assert inventory(report, ("supported", "missing", "invalid", "contested")) == (
        Gap("contested", "COUNTEREVIDENCE_REVIEW"),
        Gap("invalid", "INVALIDATED"),
        Gap("missing", "NO_ADMITTED_EVIDENCE"),
        Gap("supported", "INDEPENDENT_QUALIFICATION_REQUIRED"),
    )


def test_duplicate_claim() -> None:
    with pytest.raises(ValueError):
        inventory(Assessment((), (), (), ()), ("a", "a"))
