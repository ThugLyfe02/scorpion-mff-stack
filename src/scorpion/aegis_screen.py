"""Bounded high-throughput Arena screening. No execution or promotion imports.

Screening results are descriptive, not independent qualification. All candidates,
including behaviorally equivalent and rejected variants, remain in the ledger.
"""
from __future__ import annotations

import math
import platform
import statistics
import time
from dataclasses import dataclass
from datetime import date, timedelta

from .aegis_arena import Arm, TapeRow, _position, shared_position_panels
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ScreenRow:
    name: str
    kind: str
    lookback: int
    threshold: float
    decision_sha256: str
    known: int
    active: int
    net_mean_bps: float | None
    stressed_mean_bps: float | None
    worst_regime_bps: float | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ScreenReport:
    roster_sha256: str
    tape_sha256: str
    candidates: tuple[ScreenRow, ...]
    distinct_behaviors: int
    shortlist: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "SIMULATION_SCREEN_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def grid_arms(count: int) -> tuple[Arm, ...]:
    if type(count) is not int or not 2 <= count <= 12000:
        raise ValueError("screen candidate bound")
    return tuple(Arm(f"grid-{i:05d}", ("MOMENTUM", "REVERSION")[i%2],
                     1+(i//2)%60, 0, (i//120)*0.0001, None) for i in range(count))


def screen(arms: tuple[Arm, ...], tape: tuple[TapeRow | None, ...], *,
           batch_size: int = 128, shortlist_limit: int = 16) -> ScreenReport:
    if not 2 <= len(arms) <= 12000 or not 20 <= len(tape) <= 252:
        raise ValueError("screen workload bounds")
    if type(batch_size) is not int or not 1 <= batch_size <= 256:
        raise ValueError("screen batch bound")
    if type(shortlist_limit) is not int or not 1 <= shortlist_limit <= 64:
        raise ValueError("screen shortlist bound")
    if len({a.name for a in arms}) != len(arms):
        raise ValueError("duplicate candidate identity")
    if len({(a.kind, a.lookback, a.threshold) for a in arms}) != len(arms):
        raise ValueError("duplicate candidate mechanism")
    if any(a.kind not in ("MOMENTUM", "REVERSION") or type(a.lookback) is not int
           or not 1 <= a.lookback <= 60 or not 0 <= a.threshold <= 1
           or a.ablation_of is not None or a.seed != 0 for a in arms):
        raise ValueError("invalid screen mechanism")
    dates = tuple(r.day for r in tape if r is not None)
    if dates != tuple(sorted(set(dates))):
        raise ValueError("screen tape order")
    regimes = {"UP", "DOWN", "SIDEWAYS", "VOLATILE", "LIQUIDITY_STRESS"}
    for r in tape:
        if r is not None and (
            r.regime not in regimes or not all(math.isfinite(x) for x in (
                r.prior_return, r.market_return, r.spread_bps, r.reference_exposure,
            )) or not -1 <= r.prior_return <= 10 or not -1 <= r.market_return <= 10
            or not 0 <= r.spread_bps <= 10000 or not 0 <= r.reference_exposure <= 1
        ):
            raise ValueError("screen tape domain")
    rows = []
    for start in range(0, len(arms), batch_size):
        batch = arms[start:start+batch_size]
        panels = shared_position_panels(batch, tape)
        for arm, panel in zip(batch, panels, strict=True):
            net = []
            stress = []
            buckets: dict[str, list[float]] = {}
            active = 0
            for position, row in zip(panel, tape, strict=True):
                if position is None or row is None:
                    continue
                active += int(position != 0)
                cost = row.spread_bps+1.0
                value = position*(row.market_return*10000-cost)
                net.append(value)
                stress.append(position*(row.market_return*10000-3*cost))
                buckets.setdefault(row.regime, []).append(value)
            complete = len(net) == len(tape)
            mean = statistics.fmean(net) if complete else None
            stressed = statistics.fmean(stress) if complete else None
            worst = min(map(statistics.fmean, buckets.values())) if complete else None
            blockers = []
            if not complete:
                blockers.append("MISSING_SESSION")
            if active < 5:
                blockers.append("INSUFFICIENT_ACTIVITY")
            if set(buckets) != regimes or any(len(v) < 3 for v in buckets.values()):
                blockers.append("REGIME_COVERAGE")
            if mean is None or mean <= 0 or stressed is None or stressed <= 0:
                blockers.append("COST_STRESS_FAILURE")
            if worst is None or worst < 0:
                blockers.append("ADVERSE_REGIME")
            rows.append(ScreenRow(
                arm.name, arm.kind, arm.lookback, arm.threshold, stable_hash(panel),
                len(net), active, mean, stressed, worst, tuple(blockers),
            ))
    # One representative per identical decision panel; no discarded ledger rows.
    ranked = sorted((v for v in rows if not v.blockers),
                    key=lambda v: (-(v.stressed_mean_bps or 0), v.name))
    seen: set[str] = set()
    selected: list[str] = []
    for v in ranked:
        if v.decision_sha256 not in seen and len(selected) < shortlist_limit:
            selected.append(v.name)
            seen.add(v.decision_sha256)
    material = (stable_hash(arms), stable_hash(tape), tuple(rows),
                len({v.decision_sha256 for v in rows}), tuple(selected),
                "RESEARCH_SHORTLIST_ONLY" if selected else "ABSTAIN")
    return ScreenReport(*material, stable_hash(("arena-screen-v1", material)))


@dataclass(frozen=True, slots=True)
class ScreenBenchmark:
    screen: ScreenReport
    slots: int
    cpu_ns: int
    wall_ns: int
    slots_per_second: float
    reference_agreement: bool
    host_sha256: str
    report_sha256: str
    certifies_execution_latency: bool = False


def benchmark_screen(count: int = 10000) -> ScreenBenchmark:
    arms = grid_arms(count)
    tape = tuple(TapeRow(date(2025, 1, 1)+timedelta(days=i),
                         ((i%17)-8)/1000, ((i%13)-6)/1000, 0.0,
                         2.0+i%5, 0.5, regime)
                 for i in range(100) for regime in (
                     ("UP", "DOWN", "SIDEWAYS", "VOLATILE", "LIQUIDITY_STRESS")[i%5],
                 ))
    cpu, wall = time.process_time_ns(), time.perf_counter_ns()
    report = screen(arms, tape)
    elapsed, consumed = time.perf_counter_ns()-wall, time.process_time_ns()-cpu
    # Independently compute every decision panel using the existing scalar mechanism.
    agreement = True
    for arm, result in zip(arms, report.candidates, strict=True):
        history: list[float] = []
        panel = []
        for row in tape:
            history.append(row.prior_return)
            panel.append(_position(arm, row, history))
        agreement = agreement and stable_hash(tuple(panel)) == result.decision_sha256
    slots = len(arms)*len(tape)
    host = stable_hash((platform.platform(), platform.machine(), platform.python_version()))
    material = (report, slots, consumed, elapsed, slots*1e9/max(1, elapsed), agreement, host)
    return ScreenBenchmark(*material, stable_hash(("arena-screen-benchmark-v1", material)))
