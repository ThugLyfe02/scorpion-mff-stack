from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReplicationResult:
    experiment_id: str
    implementation_hash: str
    dataset_hash: str
    metric: float
    direction: int


@dataclass(frozen=True, slots=True)
class ReplicationVerdict:
    passed: bool
    independent_implementations: int
    independent_datasets: int
    metric_spread: float
    reason: str


def evaluate_replication(
    results: tuple[ReplicationResult, ...],
    *,
    minimum_runs: int = 2,
    maximum_relative_spread: float = 0.25,
) -> ReplicationVerdict:
    if minimum_runs < 2:
        raise ValueError("minimum_runs must be >=2")
    if len(results) < minimum_runs:
        return ReplicationVerdict(
            False,
            len({r.implementation_hash for r in results}),
            len({r.dataset_hash for r in results}),
            0,
            "insufficient_runs",
        )
    if any(not math.isfinite(r.metric) or r.direction not in (-1, 1) for r in results):
        raise ValueError("invalid replication result")
    impl = len({r.implementation_hash for r in results})
    data = len({r.dataset_hash for r in results})
    if impl < 2:
        return ReplicationVerdict(False, impl, data, 0, "not_independent_implementation")
    if len({r.direction for r in results}) > 1:
        return ReplicationVerdict(False, impl, data, 0, "direction_disagreement")
    vals = [abs(r.metric) for r in results]
    mean = sum(vals) / len(vals)
    spread = (max(vals) - min(vals)) / mean if mean else 0
    passed = spread <= maximum_relative_spread
    return ReplicationVerdict(
        passed, impl, data, spread, "replicated" if passed else "effect_size_instability"
    )
