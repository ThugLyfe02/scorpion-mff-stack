"""Bounded offline research cycle; no execution or promotion permissions."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .basilisk_assessment import Assessment, assess
from .basilisk_compound import Artifact, Opportunity
from .basilisk_evidence_capital import Observation
from .basilisk_journal import append
from .basilisk_knowledge_gap import Gap, inventory


@dataclass(frozen=True, slots=True)
class Cycle:
    assessment: Assessment
    gaps: tuple[Gap, ...]
    journal_head: str


def run_cycle(
    path: Path,
    *,
    expected_head: str,
    artifacts: tuple[Artifact, ...],
    invalid: frozenset[str],
    observations: tuple[Observation, ...],
    opportunities: tuple[Opportunity, ...],
    budget: int,
    claims: tuple[str, ...],
    completed: frozenset[str] = frozenset(),
) -> Cycle:
    """Evaluate declared research inputs and persist the assessment atomically.

    Gap reports are derived outputs, not separately journaled records.
    The caller retains the returned head independently.
    """
    known = {item.identity for item in artifacts}
    if not set(claims) <= known:
        raise ValueError("unregistered claim")
    report = assess(
        artifacts=artifacts,
        invalid=invalid,
        observations=observations,
        opportunities=opportunities,
        budget=budget,
        completed=completed,
    )
    gaps = inventory(report, claims)
    head = append(path, report, expected_head)
    return Cycle(report, gaps, head)
