from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ResearchMethodOutcome:
    method_id: str
    experiments: int
    replicated_discoveries: int
    falsifications: int
    compute_cost: float
    information_gain: float
    calibration_error: float


@dataclass(frozen=True, slots=True)
class ResearchMethodScore:
    method_id: str
    score: float
    discovery_yield: float
    falsification_yield: float
    information_per_cost: float


def score_research_method(item: ResearchMethodOutcome) -> ResearchMethodScore:
    if item.experiments <= 0 or item.compute_cost <= 0:
        raise ValueError("experiments and compute_cost must be positive")
    if item.replicated_discoveries < 0 or item.falsifications < 0:
        raise ValueError("outcome counts cannot be negative")
    values = (item.information_gain, item.calibration_error, item.compute_cost)
    if any(not math.isfinite(value) for value in values):
        raise ValueError("research metrics must be finite")
    discovery = item.replicated_discoveries / item.experiments
    falsification = item.falsifications / item.experiments
    info_per_cost = max(0.0, item.information_gain) / item.compute_cost
    calibration = max(0.0, 1.0 - max(0.0, item.calibration_error))
    score = (
        0.40 * discovery
        + 0.20 * falsification
        + 0.25 * info_per_cost
        + 0.15 * calibration
    )
    return ResearchMethodScore(
        item.method_id,
        score,
        discovery,
        falsification,
        info_per_cost,
    )


def rank_research_methods(
    outcomes: tuple[ResearchMethodOutcome, ...],
) -> tuple[ResearchMethodScore, ...]:
    return tuple(
        sorted(
            (score_research_method(item) for item in outcomes),
            key=lambda item: (-item.score, item.method_id),
        )
    )
