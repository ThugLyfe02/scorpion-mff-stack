from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StrategyExposure:
    strategy_id: str
    factors: frozenset[str]
    regimes: frozenset[str]
    liquidity_buckets: frozenset[str]
    failure_modes: frozenset[str]


@dataclass(frozen=True, slots=True)
class DependencyEdge:
    left_id: str
    right_id: str
    dependency_score: float
    shared_failure_modes: tuple[str, ...]
    hidden_cluster_risk: bool


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def dependency_edge(left: StrategyExposure, right: StrategyExposure) -> DependencyEdge:
    if left.strategy_id == right.strategy_id:
        raise ValueError("dependency edge requires two distinct strategies")
    factor = _jaccard(left.factors, right.factors)
    regime = _jaccard(left.regimes, right.regimes)
    liquidity = _jaccard(left.liquidity_buckets, right.liquidity_buckets)
    failures = tuple(sorted(left.failure_modes & right.failure_modes))
    failure = _jaccard(left.failure_modes, right.failure_modes)
    score = 0.30 * factor + 0.20 * regime + 0.15 * liquidity + 0.35 * failure
    if not math.isfinite(score):
        raise ValueError("dependency score must be finite")
    return DependencyEdge(
        left.strategy_id,
        right.strategy_id,
        score,
        failures,
        score >= 0.65 or (failure >= 0.5 and bool(failures)),
    )


def build_dependency_graph(
    strategies: tuple[StrategyExposure, ...],
) -> tuple[DependencyEdge, ...]:
    edges = []
    for index, left in enumerate(strategies):
        for right in strategies[index + 1 :]:
            edges.append(dependency_edge(left, right))
    return tuple(
        sorted(edges, key=lambda item: (-item.dependency_score, item.left_id, item.right_id))
    )
