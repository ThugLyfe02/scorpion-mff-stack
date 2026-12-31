"""Conservative quote-supported counterfactuals and observed execution learning."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean

from .ledger import utc

DELAYS_MS = (50, 100, 250, 500, 1000, 2000, 5000)
STYLES = ("PASSIVE", "MID", "MID_PLUS_1", "MID_PLUS_2", "CROSS")


@dataclass(frozen=True, slots=True)
class Tick:
    event_id: str
    timestamp: str
    available: str
    bid: float
    ask: float
    bid_depth: int | None
    ask_depth: int | None

    def validate(self) -> None:
        if (
            not self.event_id
            or not 0 < self.bid <= self.ask
            or not math.isfinite(self.bid + self.ask)
        ):
            raise ValueError("invalid quote")
        if utc(self.timestamp) > utc(self.available):
            raise ValueError("quote available before event time")
        if any(x is not None and x < 0 for x in (self.bid_depth, self.ask_depth)):
            raise ValueError("negative quote depth")


@dataclass(frozen=True, slots=True)
class Alternative:
    delay_ms: int
    style: str
    status: str
    limit: float | None
    supported_quantity: int
    model_price: float | None
    quote_id: str | None
    implementation_shortfall_bps: float | None
    economic_value_bps: float | None
    exit_supported_quantity: int | None = None


def execution_grid(
    ticks: tuple[Tick, ...],
    decision: str,
    side: int,
    size: int,
    tick_size: float,
    *,
    fee_bps: float,
    horizon_seconds: int = 10,
    max_age_ms: int = 1000,
) -> tuple[Alternative, ...]:
    """One instantaneous quote-crossing scenario per delay/style, no passive queue fiction.

    Unfilled and unknown-depth cases remain explicit. This is a displayed-depth model,
    not an actual fill assertion. The endpoint is shared across all alternatives.
    """
    if side not in (-1, 1) or size <= 0 or tick_size <= 0 or fee_bps < 0:
        raise ValueError("invalid scenario")
    if not math.isfinite(tick_size + fee_bps) or horizon_seconds <= 5 or max_age_ms <= 0:
        raise ValueError("invalid horizon or cost")
    for tick in ticks:
        tick.validate()
    ordered = sorted(ticks, key=lambda q: (utc(q.available), q.event_id))
    if len({q.event_id for q in ticks}) != len(ticks):
        raise ValueError("duplicate quote IDs")
    origin = datetime.fromisoformat(utc(decision))
    endpoint = origin + timedelta(seconds=horizon_seconds)

    def lookup(at: datetime) -> Tick | None:
        eligible = [t for t in ordered if utc(t.available) <= utc(at)]
        if not eligible:
            return None
        q = eligible[-1]
        age = (at - datetime.fromisoformat(utc(q.timestamp))).total_seconds() * 1000
        return q if 0 <= age <= max_age_ms else None

    base, end = lookup(origin), lookup(endpoint)
    rows = []
    for delay in DELAYS_MS:
        q = lookup(origin + timedelta(milliseconds=delay))
        for style in STYLES:
            if base is None or q is None:
                rows.append(
                    Alternative(delay, style, "MISSING_QUOTE", None, 0, None, None, None, None)
                )
                continue
            mid = (base.bid + base.ask) / 2
            opposite = q.ask if side == 1 else q.bid
            passive = q.bid if side == 1 else q.ask
            qmid = (q.bid + q.ask) / 2
            limit = {
                "PASSIVE": passive,
                "MID": qmid,
                "MID_PLUS_1": qmid + side * tick_size,
                "MID_PLUS_2": qmid + side * 2 * tick_size,
                "CROSS": opposite,
            }[style]
            crossing = side * (limit - opposite) >= -1e-10
            depth = q.ask_depth if side == 1 else q.bid_depth
            if not crossing:
                rows.append(
                    Alternative(
                        delay, style, "PASSIVE_UNKNOWN", limit, 0, None, q.event_id, None, None
                    )
                )
                continue
            if depth is None:
                rows.append(
                    Alternative(delay, style, "DEPTH_UNKNOWN", limit, 0, None, q.event_id, None, None)
                )
                continue
            qty = min(size, depth)
            if qty == 0:
                rows.append(
                    Alternative(
                        delay, style, "NO_DISPLAYED_DEPTH", limit, 0, None, q.event_id, None, None
                    )
                )
                continue
            shortfall = side * (opposite - mid) / mid * 10000 + fee_bps
            value = None
            exit_qty = None
            status = "DISPLAYED_DEPTH_MODEL" if qty == size else "PARTIAL_DEPTH_MODEL"
            if end is not None:
                exit_depth = end.bid_depth if side == 1 else end.ask_depth
                exit_qty = min(qty, exit_depth) if exit_depth is not None else None
                if exit_qty is None:
                    status = "EXIT_DEPTH_UNKNOWN"
                elif exit_qty < qty:
                    status = "EXIT_DEPTH_INSUFFICIENT"
            if end is not None and exit_qty == qty:
                # Liquidate at the adverse side of the endpoint, not mid.
                exit_price = end.bid if side == 1 else end.ask
                value = (side * (exit_price - opposite) / mid * 10000 - 2 * fee_bps) * qty / size
            rows.append(
                Alternative(
                    delay,
                    style,
                    status,
                    limit,
                    qty,
                    opposite,
                    q.event_id,
                    shortfall,
                    value,
                    exit_qty,
                )
            )
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class FillAttempt:
    attempt_id: str
    regime: str
    price_offset_ticks: int
    spread_ticks: int
    displayed_depth_bucket: str
    volatility_bucket: str
    queue_age_bucket: str
    duration_ms: int
    filled: bool
    adverse_markout_bps: float | None


@dataclass(frozen=True, slots=True)
class HazardBucket:
    conditions: tuple[str, ...]
    attempts: int
    fills: int
    fill_probability_by_horizon: float
    markouts: int
    adverse_probability: float | None


def fill_hazard(
    attempts: tuple[FillAttempt, ...], horizons_ms: tuple[int, ...]
) -> dict[int, tuple[HazardBucket, ...]]:
    """Grouped Kaplan–Meier fill incidence, with right-censoring and markout coverage.

    Measures associations only; caller must supply actual observation/attempt records.
    """
    if len({a.attempt_id for a in attempts}) != len(attempts):
        raise ValueError("duplicate attempt")
    if not horizons_ms or any(h <= 0 for h in horizons_ms):
        raise ValueError("invalid horizon")
    buckets: dict[tuple[str, ...], list[FillAttempt]] = {}
    for a in attempts:
        if a.duration_ms < 0 or (
            a.adverse_markout_bps is not None
            and (not math.isfinite(a.adverse_markout_bps) or not a.filled)
        ):
            raise ValueError("invalid fill observation")
        key: tuple[str, ...] = (
            a.regime,
            str(a.price_offset_ticks),
            str(a.spread_ticks),
            a.displayed_depth_bucket,
            a.volatility_bucket,
            a.queue_age_bucket,
        )
        buckets.setdefault(key, []).append(a)
    results: dict[int, tuple[HazardBucket, ...]] = {}
    for horizon in sorted(set(horizons_ms)):
        out = []
        for key, bucket in sorted(buckets.items()):
            survival = 1.0
            for duration in sorted({a.duration_ms for a in bucket if a.duration_ms <= horizon}):
                at_risk = sum(a.duration_ms >= duration for a in bucket)
                events = sum(a.duration_ms == duration and a.filled for a in bucket)
                survival *= 1 - events / at_risk
            marks = [
                a.adverse_markout_bps
                for a in bucket
                if a.filled and a.duration_ms <= horizon and a.adverse_markout_bps is not None
            ]
            out.append(
                HazardBucket(
                    key,
                    len(bucket),
                    sum(a.filled and a.duration_ms <= horizon for a in bucket),
                    1 - survival,
                    len(marks),
                    mean(m < 0 for m in marks) if marks else None,
                )
            )
        results[horizon] = tuple(out)
    return results


def latency_value(
    alternatives: tuple[Alternative, ...],
) -> tuple[tuple[str, int, int, float], ...]:
    """Paired modeled value only when both alternatives have defined outcomes."""
    rows = {(x.style, x.delay_ms): x for x in alternatives}
    values = []
    for style in STYLES:
        for fast, slow in zip(DELAYS_MS[:-1], DELAYS_MS[1:], strict=True):
            a, b = rows.get((style, fast)), rows.get((style, slow))
            if a and b and a.economic_value_bps is not None and b.economic_value_bps is not None:
                values.append((style, fast, slow, a.economic_value_bps - b.economic_value_bps))
    return tuple(values)


@dataclass(frozen=True, slots=True)
class TwinVerdict:
    opportunities: int
    common_supported: int
    missing: int
    mean_delta_bps: float | None
    worse_fraction: float | None
    recommendation: str


def compare_twins(
    champion: dict[str, float | None],
    challenger: dict[str, float | None],
    *,
    minimum: int = 100,
) -> TwinVerdict:
    if champion.keys() != challenger.keys() or minimum <= 0:
        raise ValueError("must compare identical opportunity denominator")
    if any(
        not math.isfinite(v)
        for values in (champion, challenger)
        for v in values.values()
        if v is not None
    ):
        raise ValueError("nonfinite score")
    delta = []
    for key, a in champion.items():
        b = challenger[key]
        if a is not None and b is not None:
            delta.append(b - a)
    n = len(champion)
    avg = mean(delta) if delta else None
    worse = mean(v < 0 for v in delta) if delta else None
    verdict = "RESEARCH_ONLY"
    if len(delta) < minimum or len(delta) != n:
        verdict = "INSUFFICIENT_MATCHED_COVERAGE"
    elif avg is not None and avg <= 0:
        verdict = "REJECT"
    return TwinVerdict(n, len(delta), n - len(delta), avg, worse, verdict)
