"""Aegis: bounded, offline shadow competition on a pinned daily tape.

Simulated open-to-close exposures, not observed fills or causal alpha.
No execution imports, credentials, dynamic strategy code or promotion authority.
"""
from __future__ import annotations

import hashlib
import math
import random
import statistics
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from .confidence_sequence import anytime_bounded_mean_confidence_sequence
from .execution_meta_labels import _bounded_bytes, _fields, _hex, _stamp, _text, _unique_json
from .provenance import stable_hash
from .session_calendar import session_hours

_MAX_ARMS = 256
_MAX_SESSIONS = 252
_REGIMES = ("UP", "DOWN", "SIDEWAYS", "VOLATILE", "LIQUIDITY_STRESS")


def _number(v: object, lo: float, hi: float) -> float:
    if type(v) not in (int, float):
        raise ValueError("aegis numeric type")
    assert isinstance(v, (int, float))
    n = float(v)
    if not math.isfinite(n) or not lo <= n <= hi:
        raise ValueError("aegis numeric bound")
    return n


def _pin(path: Path, pin: str, limit: int) -> dict[str, Any]:
    raw = _bounded_bytes(path, limit)
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("aegis artifact pin mismatch")
    return _unique_json(raw)


@dataclass(frozen=True, slots=True)
class Arm:
    name: str
    kind: str
    lookback: int
    seed: int
    threshold: float
    ablation_of: str | None


@dataclass(frozen=True, slots=True)
class Plan:
    pin: str
    registered: datetime
    reference_revision: str
    sessions: tuple[date, ...]
    arms: tuple[Arm, ...]
    alpha: float
    clip_bps: float
    fee_bps: float
    stress_multipliers: tuple[float, ...]
    minimum_sessions: int
    minimum_regime_sessions: int
    minimum_gain_bps: float
    half_life_sessions: float


def load_plan(path: Path, pin: str) -> Plan:
    d = _pin(path, pin, 262144)
    _fields(d, {"schema", "authority", "registered", "reference_revision", "sessions",
                "arms", "alpha", "clip_bps", "fee_bps", "stress_multipliers",
                "minimum_sessions", "minimum_regime_sessions", "minimum_gain_bps",
                "half_life_sessions"})
    if d["schema"] != "scorpion.aegis-plan.v1" or d["authority"] != "RESEARCH_ONLY":
        raise ValueError("aegis plan authority")
    registered = _stamp(d["registered"])
    revision = _text(d["reference_revision"])
    _hex(revision, 20)
    if not isinstance(d["sessions"], list) or len(d["sessions"]) > _MAX_SESSIONS:
        raise ValueError("aegis session roster bound")
    sessions = tuple(date.fromisoformat(_text(v)) for v in d["sessions"])
    if not 1 <= len(sessions) <= _MAX_SESSIONS or sessions != tuple(sorted(set(sessions))):
        raise ValueError("aegis session roster")
    for day in sessions:
        hours = session_hours(day)
        if hours is None or registered >= hours[0]:
            raise ValueError("aegis plan must precede all sessions")
    # No selective calendar omission inside the fixed evaluation window.
    if (sessions[-1]-sessions[0]).days > 400:
        raise ValueError("aegis calendar span")
    expected = tuple(
        day for i in range((sessions[-1]-sessions[0]).days+1)
        if session_hours(day := sessions[0]+timedelta(days=i)) is not None
    )
    if sessions != expected:
        raise ValueError("aegis missing planned market session")
    rows = d["arms"]
    if not isinstance(rows, list) or not 5 <= len(rows) <= _MAX_ARMS:
        raise ValueError("aegis arm count")
    arms = []
    for row in rows:
        _fields(row, {"name", "kind", "lookback", "seed", "threshold", "ablation_of"})
        name, kind = _text(row["name"]), _text(row["kind"])
        if kind not in ("CASH", "HOLD", "RANDOM", "MOMENTUM", "REVERSION", "REFERENCE"):
            raise ValueError("aegis arm kind")
        lookback, seed = row["lookback"], row["seed"]
        if type(lookback) is not int or not 1 <= lookback <= 60:
            raise ValueError("aegis lookback")
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("aegis seed")
        parent = row["ablation_of"]
        if parent is not None:
            parent = _text(parent)
        arms.append(Arm(name, kind, lookback, seed, _number(row["threshold"], 0, 1), parent))
    names = {a.name for a in arms}
    kinds = {a.kind for a in arms}
    if len(names) != len(arms) or kinds != {
        "CASH", "HOLD", "RANDOM", "MOMENTUM", "REVERSION", "REFERENCE",
    } or sum(a.kind == "REFERENCE" for a in arms) != 1:
        raise ValueError("aegis reference/baseline roster")
    if len({a.seed for a in arms if a.kind == "RANDOM"}) < 3:
        raise ValueError("aegis requires three distinct random seeds")
    if any(a.ablation_of is not None and
           (a.ablation_of not in names or a.ablation_of == a.name) for a in arms):
        raise ValueError("aegis ablation parent")
    if not isinstance(d["stress_multipliers"], list) or len(d["stress_multipliers"]) > 8:
        raise ValueError("aegis stress grid bound")
    stress = tuple(_number(v, 1, 20) for v in d["stress_multipliers"])
    if not 2 <= len(stress) <= 8 or stress != tuple(sorted(set(stress))) or stress[0] != 1:
        raise ValueError("aegis stress grid")
    return Plan(pin, registered, revision, sessions, tuple(arms),
                _number(d["alpha"], 0.000001, 0.05), _number(d["clip_bps"], 1, 10000),
                _number(d["fee_bps"], 0, 100), stress,
                int(_number(d["minimum_sessions"], 20, 252)),
                int(_number(d["minimum_regime_sessions"], 3, 252)),
                _number(d["minimum_gain_bps"], 0, 10000),
                _number(d["half_life_sessions"], 1, 252))


@dataclass(frozen=True, slots=True)
class TapeRow:
    day: date
    prior_return: float
    market_return: float
    benchmark_return: float
    spread_bps: float
    reference_exposure: float
    regime: str


def load_tape(path: Path, pin: str, plan: Plan, as_of: datetime) -> dict[date, TapeRow]:
    d = _pin(path, pin, 1048576)
    _fields(d, {"schema", "authority", "reference_revision", "rows"})
    if (d["schema"], d["authority"], d["reference_revision"]) != (
        "scorpion.aegis-tape.v1", "SIMULATION_ONLY", plan.reference_revision,
    ):
        raise ValueError("aegis tape scope")
    result: dict[date, TapeRow] = {}
    if not isinstance(d["rows"], list) or len(d["rows"]) > len(plan.sessions):
        raise ValueError("aegis tape roster")
    for v in d["rows"]:
        _fields(v, {"day", "feature_available", "decision_at", "outcome_available",
                    "prior_return", "market_return", "benchmark_return", "spread_bps",
                    "reference_exposure", "regime"})
        day = date.fromisoformat(_text(v["day"]))
        hours = session_hours(day)
        if day not in plan.sessions or day in result or hours is None:
            raise ValueError("aegis tape session")
        if not _stamp(v["feature_available"]) <= _stamp(v["decision_at"]) == hours[0] < (
            hours[1]
        ) <= _stamp(v["outcome_available"]) <= as_of:
            raise ValueError("aegis temporal leakage or unavailable outcome")
        regime = _text(v["regime"])
        if regime not in _REGIMES:
            raise ValueError("aegis regime")
        result[day] = TapeRow(day, _number(v["prior_return"], -1, 10),
                              _number(v["market_return"], -1, 10),
                              _number(v["benchmark_return"], -1, 10),
                              _number(v["spread_bps"], 0, 10000),
                              _number(v["reference_exposure"], 0, 1), regime)
    return result


@dataclass(frozen=True, slots=True)
class ShadowDay:
    day: date
    exposure: float | None
    gross_bps: float | None
    exposure_benchmark_bps: float | None
    relative_bps: float | None
    costs_bps: float | None
    net_bps: float | None
    regime: str


@dataclass(frozen=True, slots=True)
class ArmResult:
    name: str
    rows: tuple[ShadowDay, ...]
    known_sessions: int
    net_mean_bps: float | None
    sharpe_unannualized: float | None
    max_drawdown: float | None
    lower_tail_mean_bps: float | None
    abstention_sessions: int
    recent_weighted_mean_bps: float | None
    stress_mean_bps: tuple[float | None, ...]
    comparison_lower_bps: float
    comparison_upper_bps: float
    comparison_reference: str
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArenaReport:
    plan_sha256: str
    tape_sha256: str
    reference_revision: str
    as_of: datetime
    elapsed_sessions: int
    attempted_arms: int
    per_comparison_alpha: float
    results: tuple[ArmResult, ...]
    report_sha256: str
    authority: str = "SIMULATION_ONLY"
    authorizes_orders: bool = False
    authorizes_training: bool = False
    authorizes_promotion: bool = False
    certifies_data_authenticity: bool = False
    certifies_holdout_independence: bool = False


def _position(arm: Arm, row: TapeRow, history: list[float]) -> float:
    if arm.kind == "CASH":
        return 0
    if arm.kind == "HOLD":
        return 1
    if arm.kind == "REFERENCE":
        return row.reference_exposure
    if arm.kind == "RANDOM":
        return float(random.Random(f"{arm.seed}:{row.day}").randrange(2))
    if len(history) < arm.lookback:
        return 0
    value = statistics.fmean(history[-arm.lookback:])
    return float(value > arm.threshold if arm.kind == "MOMENTUM" else value < -arm.threshold)


def prefer_shared_features(arms: tuple[Arm, ...], sessions: int) -> bool:
    """Conservative research-only heuristic; no outcomes or timing-based selection.

    The dense synthetic atlas supports investigating this rule, not universal
    superiority. Small or unfamiliar workloads retain the reference path.
    """
    rolling = tuple(a for a in arms if a.kind in {"MOMENTUM", "REVERSION"})
    unique = len({a.lookback for a in rolling})
    return (
        sessions >= 32 and len(rolling) >= 64 and unique > 0
        and len(rolling) >= 4*unique and len(rolling)*4 >= len(arms)*3
    )


def shared_position_panels(
    arms: tuple[Arm, ...], rows: tuple[TapeRow | None, ...],
) -> tuple[tuple[float | None, ...], ...]:
    """Exact causal feature sharing, scoped to one invocation and data prefix."""
    lookbacks = sorted({a.lookback for a in arms if a.kind in {"MOMENTUM", "REVERSION"}})
    history: list[float] = []
    panels: list[list[float | None]] = [[] for _ in arms]
    for row in rows:
        if row is None:
            history.clear()
            for panel in panels:
                panel.append(None)
            continue
        history.append(row.prior_return)
        means = {n: statistics.fmean(history[-n:]) for n in lookbacks if len(history) >= n}
        for arm, panel in zip(arms, panels, strict=True):
            if arm.kind not in {"MOMENTUM", "REVERSION"}:
                panel.append(_position(arm, row, history))
                continue
            mean = means.get(arm.lookback)
            if mean is None:
                panel.append(0)
            elif arm.kind == "MOMENTUM":
                panel.append(float(mean > arm.threshold))
            else:
                panel.append(float(mean < -arm.threshold))
    return tuple(tuple(panel) for panel in panels)


def evaluate(
    plan: Plan, tape: dict[date, TapeRow], tape_pin: str, as_of: datetime,
    *, shared: bool = False, adaptive: bool = False,
) -> ArenaReport:
    if as_of.tzinfo is None or as_of.utcoffset() is None or as_of > datetime.now(UTC):
        raise ValueError("aegis cutoff")
    elapsed = tuple(day for day in plan.sessions
                    if (hours := session_hours(day)) is not None and hours[1] <= as_of)
    reference = next(a for a in plan.arms if a.kind == "REFERENCE")
    panels: dict[str, tuple[ShadowDay, ...]] = {}
    positions: tuple[tuple[float | None, ...], ...] | None = None
    if shared and adaptive:
        raise ValueError("choose only one research optimization mode")
    if shared or (adaptive and prefer_shared_features(plan.arms, len(elapsed))):
        positions = shared_position_panels(plan.arms, tuple(tape.get(day) for day in elapsed))
    for index, arm in enumerate(plan.arms):
        history: list[float] = []
        generated: list[ShadowDay] = []
        for offset, day in enumerate(elapsed):
            row = tape.get(day)
            if row is None:
                history.clear()
                generated.append(ShadowDay(day, None, None, None, None, None, None, "UNKNOWN"))
                continue
            if positions is None:
                history.append(row.prior_return)
                exposure = _position(arm, row, history)
            else:
                measured = positions[index][offset]
                if measured is None:
                    raise ValueError("shared feature roster mismatch")
                exposure = measured
            # Same conservative round-trip spread and fee convention for every arm.
            gross = exposure*row.market_return*10000
            benchmark = exposure*row.benchmark_return*10000
            cost = exposure*(row.spread_bps+plan.fee_bps)
            generated.append(ShadowDay(day, exposure, gross, benchmark, gross-benchmark,
                                  cost, gross-cost, row.regime))
        panels[arm.name] = tuple(generated)
    results = []
    # One family includes all non-reference comparisons; no selection-based refund.
    alpha = plan.alpha/len(plan.arms)
    for arm in plan.arms:
        rows = panels[arm.name]
        comparator = arm.ablation_of or reference.name
        other = panels[comparator]
        observed = [v.net_bps for v in rows if v.net_bps is not None]
        blockers = {"SIMULATION_ONLY", "INDEPENDENT_PROVENANCE_NOT_ESTABLISHED"}
        if len(observed) != len(elapsed):
            blockers.add("MISSING_SESSION")
        if len(observed) < plan.minimum_sessions:
            blockers.add("INSUFFICIENT_SESSIONS")
        for regime in _REGIMES:
            if sum(v.regime == regime and v.net_bps is not None
                   for v in rows) < plan.minimum_regime_sessions:
                blockers.add("INSUFFICIENT_REGIME_"+regime)
        support = plan.clip_bps
        intervals = []
        for a, b in zip(rows, other, strict=True):
            if a.net_bps is None or b.net_bps is None:
                intervals.append((-support, support))
            else:
                delta = a.net_bps-b.net_bps
                if abs(delta) > support:
                    blockers.add("CLIPPED_COMPARISON")
                clipped = max(-support, min(support, delta))
                intervals.append((clipped, clipped))
        cs = anytime_bounded_mean_confidence_sequence(
            intervals, lower=-support, upper=support, alpha=alpha,
        )
        if cs.lower_bound <= plan.minimum_gain_bps:
            blockers.add("INCREMENTAL_GAIN_NOT_ESTABLISHED")
        # No drawdown or Sharpe from a selectively incomplete equity curve.
        sharpe = drawdown = tail = weighted = None
        if observed and len(observed) == len(elapsed):
            if len(observed) > 1 and statistics.stdev(observed) > 0:
                sharpe = statistics.fmean(observed)/statistics.stdev(observed)
            wealth = peak = 1.0
            dd = 0.0
            for value in observed:
                wealth *= max(0.0, 1+value/10000)
                peak = max(peak, wealth)
                dd = max(dd, 1-wealth/peak)
            drawdown = dd
            tail = statistics.fmean(sorted(observed)[:max(1, math.ceil(len(observed)*0.05))])
            weights = [2**(-(len(observed)-1-i)/plan.half_life_sessions)
                       for i in range(len(observed))]
            weighted = math.fsum(a*b for a, b in zip(observed, weights, strict=True))/sum(weights)
        stress = tuple(
            statistics.fmean(v.gross_bps-m*v.costs_bps for v in rows
                             if v.gross_bps is not None and v.costs_bps is not None)
            if observed and len(observed) == len(elapsed) else None
            for m in plan.stress_multipliers
        )
        if stress[-1] is None or stress[-1] <= 0:
            blockers.add("STRESS_EDGE_UNESTABLISHED")
        results.append(ArmResult(
            arm.name, rows, len(observed),
            statistics.fmean(observed) if observed and len(observed) == len(elapsed) else None,
            sharpe, drawdown, tail, sum(v.exposure == 0 for v in rows), weighted, stress,
            cs.lower_bound, cs.upper_bound, comparator, tuple(sorted(blockers)),
        ))
    fields = (plan.pin, tape_pin, plan.reference_revision, as_of, len(elapsed),
              len(plan.arms), alpha, tuple(results))
    return ArenaReport(*fields, stable_hash(("aegis-arena-v1", fields)))


def run_arena(plan_path: Path, plan_pin: str, tape_path: Path, tape_pin: str,
              as_of: datetime, *, shared: bool = False, adaptive: bool = False) -> ArenaReport:
    plan = load_plan(plan_path, plan_pin)
    return evaluate(plan, load_tape(tape_path, tape_pin, plan, as_of), tape_pin, as_of,
                    shared=shared, adaptive=adaptive)
