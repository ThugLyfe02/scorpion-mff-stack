"""Deterministic offline research assessment, without operational authority."""
from __future__ import annotations

from dataclasses import dataclass

from .basilisk_compound import Artifact, Opportunity, allocate, invalidation_closure
from .basilisk_evidence_capital import EvidenceCapital, Observation, account


@dataclass(frozen=True, slots=True)
class Assessment:
    invalidated: tuple[str, ...]
    evidence: tuple[EvidenceCapital, ...]
    unresolved_claims: tuple[str, ...]
    selected_research: tuple[str, ...]


def assess(
    *,
    artifacts: tuple[Artifact, ...],
    invalid: frozenset[str],
    observations: tuple[Observation, ...],
    opportunities: tuple[Opportunity, ...],
    budget: int,
    completed: frozenset[str] = frozenset(),
) -> Assessment:
    """Combine declared inputs into a descriptive research-only snapshot.

    Evidence claims and roots must refer to registered artifacts. Observations
    depending on invalidated artifacts are excluded. A selected opportunity
    is a research recommendation, not an authorization or a verified discovery.
    """
    affected = invalidation_closure(artifacts, invalid)
    unavailable = set(affected)
    known = {a.identity for a in artifacts}
    # Validate the complete roster before filtering.
    account(observations)
    for row in observations:
        if row.claim not in known or not set(row.roots) <= known:
            raise ValueError("unregistered evidence dependency")
    admitted = tuple(
        row for row in observations
        if row.claim not in unavailable and not unavailable.intersection(row.roots)
    )
    evidence = account(admitted)
    unresolved = tuple(
        row.claim for row in evidence
        if row.mixed_clusters or row.opposing_clusters
    )
    return Assessment(
        affected, evidence, unresolved, allocate(opportunities, budget, completed),
    )
