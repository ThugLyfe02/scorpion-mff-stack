"""Offline institutional knowledge durability; no operational permissions."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .basilisk_compound import Artifact, invalidation_closure


@dataclass(frozen=True, slots=True)
class Outage:
    identity: str
    unavailable: frozenset[str]


@dataclass(frozen=True, slots=True)
class Durability:
    scenario: str
    affected: tuple[str, ...]
    retained_value: Fraction


def evaluate(
    artifacts: tuple[Artifact, ...],
    values: dict[str, int],
    outages: tuple[Outage, ...],
) -> tuple[Durability, ...]:
    """Measure retained declared value, not observed resilience or financial value."""
    if not 1 <= len(outages) <= 128:
        raise ValueError("outage roster")
    if len({o.identity for o in outages}) != len(outages):
        raise ValueError("duplicate outage")
    if set(values) != {a.identity for a in artifacts}:
        raise ValueError("value roster")
    if any(type(v) is not int or not 0 <= v <= 10**12 for v in values.values()):
        raise ValueError("value range")
    total = sum(values.values())
    if not total:
        raise ValueError("zero total value")
    results = []
    for outage in sorted(outages, key=lambda o: o.identity):
        if not outage.identity or len(outage.identity) > 128:
            raise ValueError("outage identity")
        affected = invalidation_closure(artifacts, outage.unavailable)
        retained = total - sum(values[k] for k in affected)
        results.append(Durability(outage.identity, affected, Fraction(retained, total)))
    return tuple(results)
