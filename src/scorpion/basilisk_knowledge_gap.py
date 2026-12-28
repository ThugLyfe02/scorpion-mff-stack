"""Offline research gap inventory over the canonical assessment."""
from __future__ import annotations

from dataclasses import dataclass

from .basilisk_assessment import Assessment


@dataclass(frozen=True, slots=True)
class Gap:
    claim: str
    reason: str


def inventory(assessment: Assessment, claims: tuple[str, ...]) -> tuple[Gap, ...]:
    """Classify gaps without inferring truth from supporting observations."""
    if len(claims) > 10000 or len(set(claims)) != len(claims):
        raise ValueError("claim roster")
    if any(not claim or len(claim) > 128 for claim in claims):
        raise ValueError("claim identity")
    invalidated = set(assessment.invalidated)
    evidence = {row.claim: row for row in assessment.evidence}
    result = []
    for claim in sorted(claims):
        row = evidence.get(claim)
        if claim in invalidated:
            result.append(Gap(claim, "INVALIDATED"))
        elif row is None:
            result.append(Gap(claim, "NO_ADMITTED_EVIDENCE"))
        elif row.mixed_clusters or row.opposing_clusters:
            result.append(Gap(claim, "COUNTEREVIDENCE_REVIEW"))
        else:
            result.append(Gap(claim, "INDEPENDENT_QUALIFICATION_REQUIRED"))
    return tuple(result)
