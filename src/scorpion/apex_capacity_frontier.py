"""Fixed subscriber scaling sensitivity over the same admitted capture.

No market impact, monetization or actual membership growth estimate. Every
scale starts from the same independent visible-book scenario.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction

from .apex_crowding import CapacityPolicy, CohortArrival, capacity_stress
from .apex_futures import Plan, integer
from .apex_native import NativeAdmission, NativePolicy
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class CapacityPoint:
    multiplier: int
    scenario_sha256: str
    requested: int
    allocated: int
    unknown: int
    visible_shortfall: int
    allocation_lower: Rational
    allocation_upper: Rational


@dataclass(frozen=True, slots=True)
class CapacityFrontier:
    capture_sha256: str
    configuration_sha256: str
    points: tuple[CapacityPoint, ...]
    first_below_threshold: int | None
    report_sha256: str
    authority: str = "ILLUSTRATIVE_RESEARCH_ONLY"
    estimates_real_capacity: bool = False
    authorizes_orders: bool = False


def frontier(plan: Plan, capture: NativeAdmission, native: NativePolicy,
             cohorts: tuple[CohortArrival, ...], policy: CapacityPolicy,
             scales: tuple[int, ...], minimum_allocation_bps: int) -> CapacityFrontier:
    integer(minimum_allocation_bps, 1, 10000)
    if (not 1 <= len(scales) <= 16 or scales != tuple(sorted(set(scales)))
            or len(plan.signals)*len(cohorts)*len(scales) > 100000):
        raise ValueError("capacity grid")
    for scale in scales:
        integer(scale, 1, 100)
    points: list[CapacityPoint] = []
    first = None
    for scale in scales:
        scaled = tuple(replace(c, accounts=c.accounts*scale) for c in cohorts)
        result = capacity_stress(plan, capture, native, scaled, policy)
        low = Fraction(result.allocated_accounts, result.requested_accounts)
        high = Fraction(result.allocated_accounts+result.unknown_accounts,
                        result.requested_accounts)
        shortfall = result.requested_accounts-result.allocated_accounts-result.unknown_accounts
        if first is None and high*10000 < minimum_allocation_bps:
            first = scale
        points.append(CapacityPoint(scale, result.report_sha256, result.requested_accounts,
                                    result.allocated_accounts, result.unknown_accounts, shortfall,
                                    Rational.of(low), Rational.of(high)))
    values = (capture.report_sha256,
              stable_hash((plan, native, cohorts, policy, scales, minimum_allocation_bps)),
              tuple(points), first)
    return CapacityFrontier(*values, stable_hash(("apex-capacity-frontier-v1", values)))
