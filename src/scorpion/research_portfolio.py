from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ResearchCandidate:
    candidate_id: str
    expected_information_gain: float
    expected_economic_value: float
    novelty: float
    replication_need: float
    falsification_value: float
    compute_cost: float
    correlation_to_active: float
    authority_risk: float


@dataclass(frozen=True, slots=True)
class RankedResearchCandidate:
    candidate_id: str
    score: float
    allocation_weight: float
    reasons: tuple[str, ...]


def rank_research_portfolio(
    candidates: tuple[ResearchCandidate, ...],
) -> tuple[RankedResearchCandidate, ...]:
    if not candidates:
        return ()
    raw = []
    for c in candidates:
        vals = (
            c.expected_information_gain,
            c.expected_economic_value,
            c.novelty,
            c.replication_need,
            c.falsification_value,
            c.compute_cost,
            c.correlation_to_active,
            c.authority_risk,
        )
        if any(not math.isfinite(v) for v in vals):
            raise ValueError("research inputs must be finite")
        if c.compute_cost <= 0:
            raise ValueError("compute_cost must be positive")
        if any(
            v < 0 or v > 1
            for v in (c.novelty, c.replication_need, c.correlation_to_active, c.authority_risk)
        ):
            raise ValueError("bounded research inputs must be in [0,1]")
        benefit = (
            0.30 * c.expected_information_gain
            + 0.25 * c.expected_economic_value
            + 0.15 * c.novelty
            + 0.15 * c.replication_need
            + 0.15 * c.falsification_value
        )
        diversification = 1.0 - 0.6 * c.correlation_to_active
        authority_penalty = 1.0 - 0.8 * c.authority_risk
        score = max(0.0, benefit * diversification * authority_penalty / c.compute_cost)
        reasons = ("information_gain", "economic_value", "novelty", "replication", "falsification")
        raw.append((c, score, reasons))
    total = sum(x[1] for x in raw)
    ranked = [
        RankedResearchCandidate(c.candidate_id, s, (s / total if total else 0.0), r)
        for c, s, r in raw
    ]
    return tuple(sorted(ranked, key=lambda x: (-x.score, x.candidate_id)))
