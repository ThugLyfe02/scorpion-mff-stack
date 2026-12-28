"""Offline statistical immune diagnostics, rebuilt from the original pinned arena.

No rank, simulated result or heuristic can promote an arm or operate a venue.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import ArmResult, run_arena
from .cost_adjusted_policy_value import SessionMeanDiagnostics, session_mean_diagnostics
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Autopsy:
    arm: str
    sessions: int
    mean_exposure: float | None
    benchmark_component_bps: float | None
    relative_component_bps: float | None
    friction_bps: float | None
    net_bps: float | None
    residual_bps: float | None
    beta: float | None
    intercept_bps: float | None
    diagnostics: SessionMeanDiagnostics | None
    recent_minus_full_bps: float | None
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Redundancy:
    first: str
    second: str
    identical_exposures: bool
    exposure_correlation: float | None
    return_correlation: float | None
    joint_loss_fraction: float
    paired_sessions: int


@dataclass(frozen=True, slots=True)
class ImmuneReport:
    arena_sha256: str
    autopsies: tuple[Autopsy, ...]
    redundancy: tuple[Redundancy, ...]
    missing_pairs: int
    report_sha256: str
    authority: str = "SIMULATION_ONLY"
    authorizes_orders: bool = False
    authorizes_training: bool = False
    authorizes_promotion: bool = False


def _correlation(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3 or min(a) == max(a) or min(b) == max(b):
        return None
    return statistics.correlation(a, b)


def _autopsy(arm: ArmResult, comparator: ArmResult, alpha: float) -> Autopsy:
    findings = set(arm.blockers)
    rows = arm.rows
    if not rows or any(row.net_bps is None for row in rows):
        findings.add("AUTOPSY_INCOMPLETE")
        return Autopsy(arm.name, len(rows), *(None,)*10, tuple(sorted(findings)))
    exposure = [float(row.exposure) for row in rows if row.exposure is not None]
    market = [float(row.exposure_benchmark_bps) for row in rows
              if row.exposure_benchmark_bps is not None]
    relative = [float(row.relative_bps) for row in rows if row.relative_bps is not None]
    friction = [float(row.costs_bps) for row in rows if row.costs_bps is not None]
    net = [float(row.net_bps) for row in rows if row.net_bps is not None]
    if not all(len(v) == len(rows) for v in (exposure, market, relative, friction, net)):
        raise ValueError("autopsy component roster")
    m, rel, cost, n = map(statistics.fmean, (market, relative, friction, net))
    residual = n-(m+rel-cost)
    if abs(residual) > 1e-8:
        raise ValueError("autopsy conservation")
    # This regresses on the exposure-weighted benchmark, not raw market beta.
    beta = intercept = None
    if len(net) >= 3 and min(market) != max(market):
        fit = statistics.linear_regression(market, net)
        beta, intercept = fit.slope, fit.intercept
    if n > 0 and rel-cost <= 0:
        findings.add("POSITIVE_NET_NOT_SUPPORTED_WITHOUT_BENCHMARK_COMPONENT")
    if arm.recent_weighted_mean_bps is not None and arm.recent_weighted_mean_bps < n:
        findings.add("RECENCY_WEIGHTED_RETURN_LOWER")
    delta = [a.net_bps-b.net_bps for a, b in zip(rows, comparator.rows, strict=True)
             if a.net_bps is not None and b.net_bps is not None]
    diag = None
    if len(delta) == len(rows):
        # Descriptive dependent-session bootstrap; not a promotion or DSR test.
        diag = session_mean_diagnostics(delta, block_days=5, trials=256, alpha=alpha)
        if diag.bootstrap_lower is None or diag.bootstrap_lower <= 0:
            findings.add("BLOCK_BOOTSTRAP_GAIN_UNESTABLISHED")
        if diag.leave_one_out_min is not None and diag.leave_one_out_min <= 0:
            findings.add("LEAVE_ONE_SESSION_OUT_GAIN_FRAGILE")
    else:
        findings.add("COMPARATOR_INCOMPLETE")
    recent = arm.recent_weighted_mean_bps
    return Autopsy(arm.name, len(rows), statistics.fmean(exposure), m, rel, cost, n,
                   residual, beta, intercept, diag, recent-n if recent is not None else None,
                   tuple(sorted(findings)))


def build_immune_report(
    plan: Path, plan_pin: str, tape: Path, tape_pin: str, as_of: datetime,
) -> ImmuneReport:
    arena = run_arena(plan, plan_pin, tape, tape_pin, as_of)
    by_name = {arm.name: arm for arm in arena.results}
    autopsies = tuple(_autopsy(arm, by_name[arm.comparison_reference],
                               arena.per_comparison_alpha) for arm in arena.results)
    pairs = []
    missing = 0
    for i, first in enumerate(arena.results):
        for second in arena.results[i+1:]:
            if not first.rows or any(
                a.exposure is None or b.exposure is None or a.net_bps is None or b.net_bps is None
                for a, b in zip(first.rows, second.rows, strict=True)
            ):
                missing += 1
                continue
            x = [a.exposure for a in first.rows if a.exposure is not None]
            y = [a.exposure for a in second.rows if a.exposure is not None]
            u = [a.net_bps for a in first.rows if a.net_bps is not None]
            v = [a.net_bps for a in second.rows if a.net_bps is not None]
            assert len(x) == len(y) == len(u) == len(v) > 0
            ec, rc = _correlation(x, y), _correlation(u, v)
            if x == y or (ec is not None and ec >= 0.95) or (
                rc is not None and rc >= 0.95
            ):
                pairs.append(Redundancy(
                    first.name, second.name, x == y, ec, rc,
                    math.fsum(float(a < 0 and b < 0) for a, b in zip(u, v, strict=True))/len(u),
                    len(u),
                ))
    material = (arena.report_sha256, autopsies, tuple(pairs), missing)
    return ImmuneReport(*material, stable_hash(("aegis-immune-v1", material)))
