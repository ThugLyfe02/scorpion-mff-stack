import pytest

from scorpion.basilisk_assessment import assess
from scorpion.basilisk_compound import Artifact, Opportunity
from scorpion.basilisk_evidence_capital import Observation


def test_assessment_excludes_invalidated_evidence() -> None:
    graph = (
        Artifact("dataset"),
        Artifact("feature", ("dataset",)),
        Artifact("other"),
        Artifact("claim"),
    )
    observations = (
        Observation("a", "claim", ("feature",), 1, 5),
        Observation("b", "claim", ("other",), -1, 2),
    )
    result = assess(
        artifacts=graph,
        invalid=frozenset({"dataset"}),
        observations=observations,
        opportunities=(
            Opportunity("old", "prior", 20, 1),
            Opportunity("new", "fresh", 10, 2),
        ),
        budget=2,
        completed=frozenset({"prior"}),
    )
    assert result.invalidated == ("dataset", "feature")
    assert result.evidence[0].observations == 1
    assert result.evidence[0].opposing_clusters == 1
    assert result.unresolved_claims == ("claim",)
    assert result.selected_research == ("new",)


def test_unknown_provenance_is_rejected() -> None:
    with pytest.raises(ValueError, match="unregistered"):
        assess(
            artifacts=(Artifact("claim"),),
            invalid=frozenset(),
            observations=(Observation("a", "claim", ("unknown",), 1, 0),),
            opportunities=(),
            budget=0,
        )


def test_invalidated_claim_excluded() -> None:
    result = assess(
        artifacts=(Artifact("claim"), Artifact("root")),
        invalid=frozenset({"claim"}),
        observations=(Observation("a", "claim", ("root",), 1, 0),),
        opportunities=(),
        budget=0,
    )
    assert result.evidence == ()
    assert result.selected_research == ()
