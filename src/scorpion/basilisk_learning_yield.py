"""Descriptive offline learning economics on matched, declared observations."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class Trial:
    identity: str
    domain: str
    baseline_cost: int
    candidate_cost: int
    baseline_success: bool
    candidate_success: bool


@dataclass(frozen=True, slots=True)
class Yield:
    domain: str
    pairs: int
    baseline_yield: Fraction
    candidate_yield: Fraction
    paired_success_delta: int
    cost_saved: int
    regressions: int


def compare(rows: tuple[Trial, ...]) -> tuple[Yield, ...]:
    """Compare matched declared trials; no causal or statistical certification."""
    if not 1 <= len(rows) <= 10000:
        raise ValueError("trial roster")
    seen: set[str] = set()
    groups: dict[str, list[Trial]] = {}
    for row in rows:
        if not row.identity or len(row.identity) > 128 or row.identity in seen:
            raise ValueError("trial identity")
        seen.add(row.identity)
        if not row.domain or len(row.domain) > 128:
            raise ValueError("domain")
        for cost in (row.baseline_cost, row.candidate_cost):
            if type(cost) is not int or not 1 <= cost <= 10**12:
                raise ValueError("cost")
        if type(row.baseline_success) is not bool or type(row.candidate_success) is not bool:
            raise ValueError("success label")
        groups.setdefault(row.domain, []).append(row)
    result = []
    for domain, group in sorted(groups.items()):
        bc = sum(r.baseline_cost for r in group)
        cc = sum(r.candidate_cost for r in group)
        bs = sum(r.baseline_success for r in group)
        cs = sum(r.candidate_success for r in group)
        result.append(Yield(
            domain, len(group), Fraction(bs, bc), Fraction(cs, cc),
            cs - bs, bc - cc,
            sum(r.baseline_success and not r.candidate_success for r in group),
        ))
    return tuple(result)
