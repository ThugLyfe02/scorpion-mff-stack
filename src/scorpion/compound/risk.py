"""Research-only stress distributions, constrained budget and capacity diagnostics."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from statistics import mean, quantiles


@dataclass(frozen=True, slots=True)
class Exposure:
    strategy: str
    cluster: str
    weight: float
    stress_loadings: dict[str, float]


@dataclass(frozen=True, slots=True)
class StressScenario:
    label: str
    shocks: dict[str, float]
    probability: float


@dataclass(frozen=True, slots=True)
class RuinResult:
    scenario_count: int
    threshold: float
    exceedance_probability: float
    expected_loss: float
    worst_loss: float
    losses: tuple[tuple[str, float], ...]
    scope: str = "ASSUMPTION_CONDITIONAL_NOT_REAL_WORLD_PROBABILITY"


def stress_distribution(
    exposures: tuple[Exposure, ...],
    scenarios: tuple[StressScenario, ...],
    threshold: float,
) -> RuinResult:
    if not scenarios or not exposures or not math.isfinite(threshold) or threshold <= 0:
        raise ValueError("nonempty stress inputs and positive threshold required")
    if len({s.label for s in scenarios}) != len(scenarios):
        raise ValueError("duplicate scenario")
    if len({e.strategy for e in exposures}) != len(exposures):
        raise ValueError("duplicate exposure")
    if any(not math.isfinite(e.weight) or e.weight < 0 for e in exposures):
        raise ValueError("invalid weights")
    if sum(e.weight for e in exposures) > 1 + 1e-9:
        raise ValueError("weights exceed modeled NAV")
    if any(not math.isfinite(s.probability) or s.probability < 0 for s in scenarios):
        raise ValueError("invalid scenario probability")
    if not math.isclose(sum(s.probability for s in scenarios), 1, abs_tol=1e-9):
        raise ValueError("scenario probabilities must total one")
    losses = []
    weighted = 0.0
    exceeded = 0.0
    for s in scenarios:
        if any(not math.isfinite(v) for v in s.shocks.values()):
            raise ValueError("nonfinite shock")
        change = 0.0
        for e in exposures:
            if not e.stress_loadings or not e.stress_loadings.keys() <= s.shocks.keys():
                raise ValueError("unknown factor cannot be treated as zero")
            if any(not math.isfinite(v) for v in e.stress_loadings.values()):
                raise ValueError("nonfinite loading")
            change += e.weight * sum(v * s.shocks[k] for k, v in e.stress_loadings.items())
        loss = max(0.0, -change)
        losses.append((s.label, loss))
        weighted += loss * s.probability
        exceeded += s.probability if loss >= threshold else 0.0
    return RuinResult(
        len(scenarios), threshold, exceeded, weighted, max(x[1] for x in losses), tuple(losses)
    )


@dataclass(frozen=True, slots=True)
class BudgetCandidate:
    strategy: str
    cluster: str
    edge: float
    confidence: float
    independence: float
    liquidity: float
    capacity: float
    regime_fit: float
    decay_survival: float


def research_budget(
    candidates: tuple[BudgetCandidate, ...],
    budget: float,
    *,
    cluster_limit: float,
    strategy_limit: float,
) -> dict[str, float]:
    """Allocate bounded research stress-budget units, not actual trading capital."""
    if len({c.strategy for c in candidates}) != len(candidates):
        raise ValueError("duplicate strategy")
    if any(not math.isfinite(v) or v < 0 for v in (budget, cluster_limit, strategy_limit)):
        raise ValueError("invalid limits")
    ranked = []
    for c in candidates:
        factors = (
            c.confidence,
            c.independence,
            c.liquidity,
            c.capacity,
            c.regime_fit,
            c.decay_survival,
        )
        if not math.isfinite(c.edge) or any(not 0 <= v <= 1 for v in factors):
            raise ValueError("invalid candidate")
        ranked.append((max(0, c.edge) * math.prod(factors), c))
    result = {c.strategy: 0.0 for c in candidates}
    used: dict[str, float] = {}
    remaining = budget
    for score, c in sorted(ranked, key=lambda x: (-x[0], x[1].strategy)):
        if score <= 0 or remaining <= 0:
            break
        amount = min(remaining, strategy_limit, max(0, cluster_limit - used.get(c.cluster, 0)))
        result[c.strategy] = amount
        remaining -= amount
        used[c.cluster] = used.get(c.cluster, 0) + amount
    return result


@dataclass(frozen=True, slots=True)
class CapacityPoint:
    hypothetical_aum: int
    participation: float
    gross_edge_bps: float
    spread_cost_bps: float
    modeled_impact_bps: float
    net_edge_bps: float
    admissible: bool


def capacity_curve(
    aum: tuple[int, ...],
    *,
    turnover: float,
    daily_market_dollars: float,
    gross_edge_bps: float,
    spread_bps: float,
    impact_coefficient_bps: float,
    participation_limit: float,
) -> tuple[CapacityPoint, ...]:
    """Explicit square-root-impact sensitivity; requires calibrated assumptions."""
    args = (
        turnover,
        daily_market_dollars,
        gross_edge_bps,
        spread_bps,
        impact_coefficient_bps,
        participation_limit,
    )
    if any(not math.isfinite(v) for v in args) or daily_market_dollars <= 0:
        raise ValueError("invalid liquidity assumptions")
    if not turnover >= 0 or not 0 < participation_limit <= 1:
        raise ValueError("invalid participation assumptions")
    if min(spread_bps, impact_coefficient_bps) < 0 or any(x <= 0 for x in aum):
        raise ValueError("invalid cost or AUM")
    output = []
    for size in sorted(set(aum)):
        participation = size * turnover / daily_market_dollars
        impact = impact_coefficient_bps * math.sqrt(participation)
        net = gross_edge_bps - spread_bps - impact
        output.append(
            CapacityPoint(
                size,
                participation,
                gross_edge_bps,
                spread_bps,
                impact,
                net,
                participation <= participation_limit and net > 0,
            )
        )
    return tuple(output)


@dataclass(frozen=True, slots=True)
class DrawdownBootstrap:
    paths: int
    path_days: int
    block_days: int
    exceedance_fraction: float
    p95_max_drawdown: float
    average_max_drawdown: float


def block_bootstrap_drawdown(
    portfolio_daily_returns: tuple[float, ...],
    *,
    paths: int,
    path_days: int,
    block_days: int,
    threshold: float,
    seed: int,
) -> DrawdownBootstrap:
    """Historical conditional scenario estimator using whole chronological blocks."""
    values = portfolio_daily_returns
    if (
        len(values) < max(30, block_days * 3)
        or not 1 <= block_days <= path_days
        or not 2 <= paths <= 100_000
        or path_days > 5000
        or not 0 < threshold < 1
        or any(not math.isfinite(x) or x <= -1 for x in values)
    ):
        raise ValueError("invalid bootstrap design")
    rng = random.Random(seed)
    drawdowns = []
    for _ in range(paths):
        path: list[float] = []
        while len(path) < path_days:
            start = rng.randrange(len(values) - block_days + 1)
            path.extend(values[start : start + block_days])
        equity = peak = 1.0
        worst = 0.0
        for r in path[:path_days]:
            equity *= 1 + r
            peak = max(peak, equity)
            worst = max(worst, 1 - equity / peak)
        drawdowns.append(worst)
    return DrawdownBootstrap(
        paths,
        path_days,
        block_days,
        mean(x >= threshold for x in drawdowns),
        quantiles(drawdowns, n=20, method="inclusive")[18],
        mean(drawdowns),
    )
