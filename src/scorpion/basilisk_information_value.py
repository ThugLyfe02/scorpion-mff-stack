"""Offline decision-theoretic research evaluation.

Inputs are declared utility units and probability weights, not market evidence.
No operational authorization is produced.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class Scenario:
    weight: int
    utilities: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class InformationValue:
    baseline: Fraction
    perfect_information: Fraction
    gross_upper_bound: Fraction
    net_upper_bound: Fraction


def perfect_information_bound(
    scenarios: tuple[Scenario, ...], cost: int,
) -> InformationValue:
    """Perfect-information upper bound; not the value of a particular experiment."""
    if not 1 <= len(scenarios) <= 4096:
        raise ValueError("scenario roster")
    if type(cost) is not int or not 0 <= cost <= 10**12:
        raise ValueError("cost")
    width = len(scenarios[0].utilities)
    if not 1 <= width <= 128:
        raise ValueError("action roster")
    totals = [0] * width
    perfect = weight = 0
    for row in scenarios:
        if type(row.weight) is not int or not 1 <= row.weight <= 10**12:
            raise ValueError("weight")
        if len(row.utilities) != width:
            raise ValueError("action mismatch")
        for i, utility in enumerate(row.utilities):
            if type(utility) is not int or abs(utility) > 10**12:
                raise ValueError("utility")
            totals[i] += row.weight * utility
        perfect += row.weight * max(row.utilities)
        weight += row.weight
    baseline = Fraction(max(totals), weight)
    informed = Fraction(perfect, weight)
    gross = informed - baseline
    return InformationValue(baseline, informed, gross, gross - cost)


@dataclass(frozen=True, slots=True)
class Candidate:
    identity: str
    objectives: tuple[int, ...]


def pareto_frontier(rows: tuple[Candidate, ...]) -> tuple[str, ...]:
    """Return nondominated identities; all objectives must be maximized."""
    if not 1 <= len(rows) <= 512:
        raise ValueError("candidate roster")
    width = len(rows[0].objectives)
    if not 1 <= width <= 32:
        raise ValueError("objective roster")
    seen: set[str] = set()
    for row in rows:
        if not row.identity or len(row.identity) > 128 or row.identity in seen:
            raise ValueError("candidate identity")
        seen.add(row.identity)
        if len(row.objectives) != width:
            raise ValueError("objective mismatch")
        if any(type(v) is not int or abs(v) > 10**12 for v in row.objectives):
            raise ValueError("objective range")
    return tuple(sorted(
        row.identity for row in rows
        if not any(
            all(a >= b for a, b in zip(other.objectives, row.objectives, strict=True))
            and other.objectives != row.objectives
            for other in rows
        )
    ))
