"""Frozen-cadence review of explicitly supplied, content-free service observations."""
from __future__ import annotations

import json
from dataclasses import dataclass
from fractions import Fraction

from .hive_fastlane_bundle import digest

MAX_SLOTS = 10_080  # one week at one-minute cadence
MAX_CLOCK = 2**63 - 1
STATES = frozenset({"HEALTHY", "UNHEALTHY", "UNKNOWN"})


def _integer(value: int, lower: int, upper: int) -> None:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError("integer outside review bounds")


@dataclass(frozen=True, slots=True)
class Plan:
    start_ns: int
    cadence_ns: int
    slots: int
    max_delay_ns: int
    target_ppm: int

    def __post_init__(self) -> None:
        _integer(self.start_ns, 1, MAX_CLOCK)
        _integer(self.cadence_ns, 1, MAX_CLOCK)
        _integer(self.slots, 1, MAX_SLOTS)
        _integer(self.max_delay_ns, 0, self.cadence_ns - 1)
        _integer(self.target_ppm, 1, 1_000_000)
        _integer(self.end_ns, self.start_ns, MAX_CLOCK)

    @property
    def end_ns(self) -> int:
        return self.start_ns + (self.slots - 1) * self.cadence_ns + self.max_delay_ns


@dataclass(frozen=True, slots=True)
class Observation:
    slot: int
    observed_ns: int
    state: str
    evidence_sha256: str

    def __post_init__(self) -> None:
        _integer(self.slot, 0, MAX_SLOTS - 1)
        _integer(self.observed_ns, 1, MAX_CLOCK)
        if self.state not in STATES:
            raise ValueError("unknown observation state")
        if len(self.evidence_sha256) != 64 or any(
            c not in "0123456789abcdef" for c in self.evidence_sha256
        ):
            raise ValueError("invalid evidence label")


def _ratio(numerator: int, denominator: int) -> dict[str, int]:
    ratio = Fraction(numerator, denominator)
    return {"numerator": ratio.numerator, "denominator": ratio.denominator}


def _longest_nonhealthy(states: list[str]) -> int:
    longest = current = 0
    for state in states:
        current = 0 if state == "HEALTHY" else current + 1
        longest = max(longest, current)
    return longest


def review(plan: Plan, observations: tuple[Observation, ...], *, as_of_ns: int) -> dict[str, object]:
    """Missing slots remain unknown; no time interpolation or service authority."""
    _integer(as_of_ns, plan.end_ns, MAX_CLOCK)
    if len(observations) > plan.slots:
        raise ValueError("observation count exceeds frozen roster")
    rows: dict[int, Observation] = {}
    seen: set[str] = set()
    for item in observations:
        if item.slot >= plan.slots or item.slot in rows or item.evidence_sha256 in seen:
            raise ValueError("duplicate or foreign observation")
        start = plan.start_ns + item.slot * plan.cadence_ns
        if not start <= item.observed_ns <= start + plan.max_delay_ns:
            raise ValueError("observation outside frozen window")
        rows[item.slot] = item
        seen.add(item.evidence_sha256)
    states = [rows[i].state if i in rows else "UNKNOWN" for i in range(plan.slots)]
    healthy = states.count("HEALTHY")
    unhealthy = states.count("UNHEALTHY")
    unknown = states.count("UNKNOWN")
    lower = Fraction(healthy, plan.slots)
    upper = Fraction(healthy + unknown, plan.slots)
    target = Fraction(plan.target_ppm, 1_000_000)
    if upper < target:
        disposition = "TARGET_MISSED"
    elif unknown:
        disposition = "INCOMPLETE_REVIEW"
    elif lower >= target:
        disposition = "OBSERVATION_TARGET_MET"
    else:
        disposition = "TARGET_MISSED"
    roster = [
        {"slot": i, "state": state, "observed_ns": rows[i].observed_ns if i in rows else None,
         "evidence_sha256": rows[i].evidence_sha256 if i in rows else None}
        for i, state in enumerate(states)
    ]
    body = {
        "schema": "hive-reliability-review-v1", "authority": "OBSERVATION_ONLY",
        "plan": {
            "start_ns": plan.start_ns, "cadence_ns": plan.cadence_ns, "slots": plan.slots,
            "max_delay_ns": plan.max_delay_ns, "target_ppm": plan.target_ppm,
        },
        "as_of_ns": as_of_ns, "healthy": healthy, "unhealthy": unhealthy,
        "unknown": unknown, "missing": plan.slots - len(rows),
        "healthy_slot_lower_bound": _ratio(healthy, plan.slots),
        "healthy_slot_upper_bound": _ratio(healthy + unknown, plan.slots),
        "longest_nonhealthy_slot_run": _longest_nonhealthy(states),
        "observation_roster_sha256": digest(roster), "disposition": disposition,
        "continuous_uptime_verified": False, "source_coverage_verified": False,
        "measurement_origin_verified": False, "authorizes_service_action": False,
    }
    return {**body, "report_sha256": digest(body)}


def synthetic_review() -> dict[str, object]:
    """Fixed incomplete observation roster, not a report of an actual service."""
    plan = Plan(100, 10, 4, 2, 750_000)
    observations = (
        Observation(0, 101, "HEALTHY", "a" * 64),
        Observation(1, 111, "UNHEALTHY", "b" * 64),
        Observation(3, 131, "HEALTHY", "c" * 64),
    )
    report = review(plan, observations, as_of_ns=132)
    return {"evidence_class": "SYNTHETIC", "review": report}


if __name__ == "__main__":
    print(json.dumps(synthetic_review(), sort_keys=True))
