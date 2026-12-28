"""Descriptive scoring of resolved research forecasts against a fixed baseline.

This module does not establish statistical significance, authenticate labels,
or authorize any operational action.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class Forecast:
    identity: str
    probability_bp: int
    reference_bp: int
    outcome: bool | None


@dataclass(frozen=True, slots=True)
class Calibration:
    resolved: int
    unresolved: int
    candidate_brier: Fraction | None
    reference_brier: Fraction | None
    paired_improvement: Fraction | None


def score_forecasts(rows: tuple[Forecast, ...]) -> Calibration:
    """Score a fixed declared roster without imputing unresolved outcomes."""
    if len(rows) > 10000:
        raise ValueError("forecast roster bound")
    seen: set[str] = set()
    candidate = reference = resolved = 0
    for row in rows:
        if not row.identity or len(row.identity) > 128 or row.identity in seen:
            raise ValueError("forecast identity")
        seen.add(row.identity)
        for probability in (row.probability_bp, row.reference_bp):
            if type(probability) is not int or not 0 <= probability <= 10000:
                raise ValueError("probability range")
        if row.outcome is None:
            continue
        if type(row.outcome) is not bool:
            raise ValueError("outcome")
        target = 10000 if row.outcome else 0
        candidate += (row.probability_bp - target) ** 2
        reference += (row.reference_bp - target) ** 2
        resolved += 1
    if not resolved:
        return Calibration(0, len(rows), None, None, None)
    denominator = resolved * 10000**2
    return Calibration(
        resolved, len(rows) - resolved,
        Fraction(candidate, denominator),
        Fraction(reference, denominator),
        Fraction(reference - candidate, denominator),
    )
