from pathlib import Path

import pytest

from scorpion.basilisk_compound import Artifact, Opportunity
from scorpion.basilisk_evidence_capital import Observation
from scorpion.basilisk_journal import GENESIS, initialize, verify
from scorpion.basilisk_research_cycle import run_cycle


def test_two_cycles(tmp_path: Path) -> None:
    path = tmp_path / "research.db"
    initialize(path)
    artifacts = (Artifact("dataset"), Artifact("claim", ("dataset",)))
    observations = (Observation("obs", "claim", ("dataset",), 1, 2),)
    opportunities = (Opportunity("study", "fingerprint", 10, 2),)
    first = run_cycle(
        path, expected_head=GENESIS, artifacts=artifacts, invalid=frozenset(),
        observations=observations, opportunities=opportunities, budget=2,
        claims=("claim",),
    )
    assert first.assessment.selected_research == ("study",)
    second = run_cycle(
        path, expected_head=first.journal_head, artifacts=artifacts,
        invalid=frozenset({"dataset"}), observations=observations,
        opportunities=opportunities, budget=2, claims=("claim",),
        completed=frozenset({"fingerprint"}),
    )
    assert second.assessment.evidence == ()
    assert second.assessment.selected_research == ()
    assert second.gaps[0].reason == "INVALIDATED"
    assert verify(path, second.journal_head) == 2


def test_unregistered_claim_does_not_append(tmp_path: Path) -> None:
    path = tmp_path / "research.db"
    initialize(path)
    with pytest.raises(ValueError, match="unregistered"):
        run_cycle(
            path, expected_head=GENESIS, artifacts=(), invalid=frozenset(),
            observations=(), opportunities=(), budget=0, claims=("missing",),
        )
    assert verify(path, GENESIS) == 0
