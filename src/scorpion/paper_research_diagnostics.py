"""Original-evidence paper diagnostics on a prospectively fixed session roster.

These are descriptive, reconstructed time-split diagnostics, not promotion
decisions. Unknown observations retain their denominator and bounded support.
"""
from __future__ import annotations

import hashlib
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

from .causal_features import load_paper_intent_features
from .counterfactual import PaperNoChaseReport, compare_paper_no_chase
from .execution_attribution import PaperExecutionCostReport, PaperRouteCost
from .execution_meta_labels import (
    PaperOutcomeAdmission,
    PaperOutcomeLabel,
    _bounded_bytes,
    _count,
    _fields,
    _hex,
    _parse_order,
    _stamp,
    _text,
    _unique_json,
)
from .paper_cost_draft import QuoteEvent, _quote_index, _select_mark
from .paper_economic_surveillance import economic_intervals
from .paper_session_statistics import (
    VerifiedPaperCohort,
    _day,
    _input_rows,
    _read_signature,
    load_verified_paper_cohort,
)
from .provenance import stable_hash
from .session_calendar import session_hours

Interval = tuple[Decimal, Decimal]
QuoteIndex = dict[str, tuple[list[datetime], list[QuoteEvent]]]
ZERO = Decimal(0)
ONE = Decimal(1)
BPS = Decimal(10_000)


@dataclass(frozen=True, slots=True)
class QuoteBook:
    index: QuoteIndex
    through: datetime
    source_schema: str = "UNAVAILABLE"


def _decimal(value: object, low: Decimal, high: Decimal) -> Decimal:
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("diagnostic decimal must be bounded text")
    result = Decimal(value)
    if not result.is_finite() or not low <= result <= high:
        raise ValueError("diagnostic decimal outside support")
    return result


def _grid(value: object, *, zero: bool) -> tuple[int, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= 16:
        raise ValueError("diagnostic horizon grid bound")
    result = tuple(0 if type(v) is int and v == 0 else _count(v) for v in value)
    if result != tuple(sorted(set(result))) or result[0] < int(not zero):
        raise ValueError("diagnostic horizon grid order")
    if result[-1] > 3600 or (zero and result[0] != 0):
        raise ValueError("diagnostic horizon grid scope")
    return result


@dataclass(frozen=True, slots=True)
class DiagnosticPlan:
    digest: str
    cohort_sha256: str
    registered: datetime
    delays: tuple[int, ...]
    markouts: tuple[int, ...]
    horizon_seconds: int
    max_quote_age_ms: int
    benchmark_ticker: str
    benchmark_beta: Decimal
    embargo_hours: int
    minimum_history_sessions: int
    baseline_fill_probability: Decimal
    clip_bps: Decimal


def load_diagnostic_plan(path: Path, pin: str) -> DiagnosticPlan:
    raw = _bounded_bytes(path, 65536)
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("diagnostic plan pin mismatch")
    data = _unique_json(raw)
    _fields(data, {
        "schema", "authority", "cohort_sha256", "registered_ts_utc", "delay_seconds",
        "markout_seconds", "horizon_seconds", "max_quote_age_ms", "benchmark_ticker",
        "benchmark_beta", "embargo_hours", "minimum_history_sessions",
        "baseline_fill_probability", "clip_bps",
    })
    if data["schema"] != "scorpion.paper-diagnostics-plan.v1" or (
        data["authority"] != "RESEARCH_ONLY"
    ):
        raise ValueError("diagnostic plan authority or schema")
    delays, marks = _grid(data["delay_seconds"], zero=True), _grid(
        data["markout_seconds"], zero=False,
    )
    horizon, age = _count(data["horizon_seconds"]), _count(data["max_quote_age_ms"])
    embargo = _count(data["embargo_hours"])
    minimum = _count(data["minimum_history_sessions"])
    ticker = _text(data["benchmark_ticker"])
    if (
        not delays[-1] < horizon <= 3600 or not 1 <= age <= 3000
        or not 24 <= embargo <= 720 or not 5 <= minimum <= 252
        or not ticker.isascii() or not ticker.isupper() or len(ticker) > 10
    ):
        raise ValueError("diagnostic plan scope bounds")
    return DiagnosticPlan(
        pin, _hex(data["cohort_sha256"], 32).hex(), _stamp(data["registered_ts_utc"]),
        delays, marks, horizon, age, ticker, _decimal(data["benchmark_beta"], -ONE*5, ONE*5),
        embargo, minimum, _decimal(data["baseline_fill_probability"], ZERO, ONE),
        _decimal(data["clip_bps"], ONE, Decimal(100_000)),
    )


def _mean(values: list[Decimal]) -> Decimal:
    return sum(values, ZERO) / len(values)


def _interval_mean(values: list[Interval], support: Decimal) -> Interval:
    if not values:
        return -support, support
    return _mean([v[0] for v in values]), _mean([v[1] for v in values])


def _clip(value: Decimal, support: Decimal) -> Decimal:
    return max(-support, min(support, value))


def _mid(book: QuoteBook, ticker: str, moment: datetime, age: int) -> Decimal | None:
    if moment > book.through:
        return None
    row = _select_mark(
        book.index, ticker=ticker, initial=moment-timedelta(milliseconds=age),
        target=moment, max_age_ms=age,
    )
    if row is None or row.bid is None or row.ask is None:
        return None
    return (row.bid+row.ask)/2


@dataclass(frozen=True, slots=True)
class DelayRow:
    session_date: date
    call_id: str
    delay_seconds: int
    delayed_midpoint: Decimal | None
    terminal_midpoint: Decimal | None
    remaining_move_bps: Decimal | None
    reason: str


@dataclass(frozen=True, slots=True)
class DelayPoint:
    delay_seconds: int
    observed_routes: int
    missing_or_invalid_sessions: int
    session_mean_bounds_bps: Interval


@dataclass(frozen=True, slots=True)
class SignalDecay:
    rows: tuple[DelayRow, ...]
    curve: tuple[DelayPoint, ...]
    half_life_seconds: tuple[int, int] | None
    status: str
    estimand: str = "CLIPPED_EQUAL_SESSION_REMAINING_GROSS_MIDPOINT_MOVE"
    caveat: str = "FIXED_GRID_DESCRIPTIVE_CROSSING_NOT_CAUSAL_SIGNAL_HALF_LIFE"


def identify_half_life(curve: tuple[DelayPoint, ...]) -> tuple[tuple[int, int] | None, str]:
    """Locate only a grid bracket supported by every missing-data completion.

    This is a crossing of a measured opportunity curve, not an exponential
    decay fit, a fill claim, or a confidence interval.
    """
    if not curve or curve[0].delay_seconds != 0:
        raise ValueError("half-life requires zero-delay reference")
    base_lo, base_hi = curve[0].session_mean_bounds_bps
    if base_lo <= 0:
        return None, "NO_IDENTIFIED_POSITIVE_REFERENCE"
    prior = curve[0]
    for point in curve[1:]:
        if point.session_mean_bounds_bps[1] <= base_lo/2:
            if prior.session_mean_bounds_bps[0] > base_hi/2:
                return (prior.delay_seconds, point.delay_seconds), "GRID_BRACKET_ONLY"
            return None, "CROSSING_OBSCURED_BY_MISSINGNESS"
        if point.session_mean_bounds_bps[0] <= base_hi/2:
            return None, "CROSSING_OBSCURED_BY_MISSINGNESS"
        prior = point
    return None, "NO_CROSSING_IN_PREREGISTERED_GRID"


@dataclass(frozen=True, slots=True)
class FillCase:
    session_date: date
    feature_sha256: str
    role: str
    decision: datetime
    available: datetime | None
    positive_fill: bool | None


@dataclass(frozen=True, slots=True)
class FillForecast:
    session_date: date
    feature_sha256: str
    role: str
    decision: datetime
    history_sessions: int
    history_unknown_sessions: int
    probability_interval: Interval
    probability: Decimal | None
    baseline_probability: Decimal
    observed_positive_fill: bool | None
    brier_improvement: Decimal | None
    status: str
    estimand: str = "POSITIVE_FILL_WITHIN_TRUST_HORIZON_ON_OBSERVED_ENTRY_POLICY"


def chronological_fill_forecasts(
    cases: tuple[FillCase, ...], *, sessions: tuple[date, ...],
    covered_sessions: frozenset[date], plan: DiagnosticPlan,
    coverage_available: dict[date, datetime],
) -> tuple[FillForecast, ...]:
    """Reconstruct forecasts using only labels available before the embargo.

    A fixed Beta(1,1) shrinkage of equal-session rates is a score estimate;
    its completion interval is identification support, not posterior coverage.
    Rejected, censored, missing and late labels are never zero fills.
    """
    if len(cases) > 10_000 or len({v.feature_sha256 for v in cases}) != len(cases):
        raise ValueError("fill forecast duplicate or oversized roster")
    if any(day not in sessions or stamp.tzinfo is None or stamp.utcoffset() is None
           for day, stamp in coverage_available.items()):
        raise ValueError("fill forecast coverage identity or chronology")
    by_day: dict[tuple[date, str], list[FillCase]] = defaultdict(list)
    for item in cases:
        if (
            item.session_date not in sessions or item.role not in ("INITIAL", "CHASE")
            or item.decision.tzinfo is None
            or (item.positive_fill is not None and type(item.positive_fill) is not bool)
            or (item.available is not None and (
                item.available.tzinfo is None or item.available < item.decision
            ))
        ):
            raise ValueError("fill forecast identity or chronology")
        by_day[item.session_date, item.role].append(item)
    availability: dict[tuple[date, str], tuple[list[datetime], list[int]]] = {}
    for key, values in by_day.items():
        known = sorted((v.available, int(v.positive_fill)) for v in values
                       if v.available is not None and v.positive_fill is not None)
        clocks, prefix = [], [0]
        for moment, filled in known:
            clocks.append(moment)
            prefix.append(prefix[-1]+filled)
        availability[key] = clocks, prefix
    result: list[FillForecast] = []
    for item in sorted(cases, key=lambda v: (v.decision, v.feature_sha256)):
        cutoff = item.decision-timedelta(hours=plan.embargo_hours)
        rates: list[Interval] = []
        for day in sessions:
            hours = session_hours(day)
            if day >= item.session_date or hours is None or hours[1] > cutoff:
                continue
            coverage_time = coverage_available.get(day)
            if day not in covered_sessions or coverage_time is None or coverage_time > cutoff:
                rates.append((ZERO, ONE))
                continue
            earlier = by_day.get((day, item.role), [])
            if not earlier:  # An independently covered day with no such candidate.
                continue
            clocks, prefix = availability[day, item.role]
            count = bisect_right(clocks, cutoff)
            successes, missing = prefix[count], len(earlier)-count
            rates.append((Decimal(successes)/len(earlier),
                          Decimal(successes+missing)/len(earlier)))
        lo = (ONE+sum((v[0] for v in rates), ZERO))/(len(rates)+2)
        hi = (ONE+sum((v[1] for v in rates), ZERO))/(len(rates)+2)
        probability = lo if len(rates) >= plan.minimum_history_sessions and lo == hi else None
        status = ("RECONSTRUCTED_POINT_IN_TIME" if probability is not None else
                  "INSUFFICIENT_PRIOR_SESSIONS" if len(rates) < plan.minimum_history_sessions
                  else "ABSTAIN_UNRESOLVED_HISTORY")
        gain = None
        if probability is not None and item.positive_fill is not None:
            target = Decimal(int(item.positive_fill))
            gain = ((plan.baseline_fill_probability-target)**2 - (probability-target)**2)
        result.append(FillForecast(
            item.session_date, item.feature_sha256, item.role, item.decision, len(rates),
            sum(a != b for a, b in rates), (lo, hi), probability,
            plan.baseline_fill_probability, item.positive_fill, gain, status,
        ))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class FillMarkout:
    session_date: date
    call_id: str
    fill_id: str
    horizon_seconds: int
    quantity: int
    fill_ts_utc: datetime
    fill_price: Decimal
    at_fill_midpoint: Decimal | None
    horizon_midpoint: Decimal | None
    marked_pnl_usd: Decimal | None
    post_fill_midpoint_move_usd: Decimal | None
    adverse_selection_cost_usd: Decimal | None
    status: str


@dataclass(frozen=True, slots=True)
class HorizonAttribution:
    session_date: date
    call_id: str
    horizon_ts_utc: datetime
    signal_reference_usd: Decimal | None
    timing_usd: Decimal | None
    execution_usd: Decimal | None
    net_fees_usd: Decimal | None
    unfilled_opportunity_usd: Decimal | None
    marked_pnl_usd: Decimal | None
    conservation_residual_usd: Decimal | None
    status: str
    other_costs_usd: Decimal | None = None
    estimand: str = "ENTRY_HORIZON_MARKED_PNL_NOT_REALIZED_ROUND_TRIP"


def attribute_horizon(day: date, route: PaperRouteCost) -> HorizonAttribution:
    """Conserve exact dollars over the original parent quantity, including misses."""
    h = route.horizon_midpoint
    q, n = route.filled_quantity, route.filled_notional_usd
    timing, slip = route.timing_cost_usd, route.within_leg_slippage_usd
    fees, missed = route.net_fees_usd, route.opportunity_cost_usd
    if not route.complete or any(v is None for v in (h, q, n, timing, slip, fees, missed)):
        return HorizonAttribution(
            day, route.call_id, route.horizon_ts_utc, *(None,)*7, "UNRESOLVED_ROUTE",
        )
    assert h is not None and q is not None and n is not None
    assert timing is not None and slip is not None and fees is not None and missed is not None
    signal = route.target_quantity*(h-route.decision_midpoint)
    marked = q*h-n-fees
    residual = marked-(signal-timing-slip-fees-missed)
    if residual != 0:
        raise ValueError("horizon attribution conservation failure")
    return HorizonAttribution(
        day, route.call_id, route.horizon_ts_utc, signal, -timing, -slip, -fees, -missed,
        marked, residual, "EXACT_ENTRY_HORIZON_IDENTITY",
    )


@dataclass(frozen=True, slots=True)
class BenchmarkSession:
    session_date: date
    net_account_return_bounds_bps: Interval
    benchmark_return_bps: Decimal | None
    beta: Decimal
    adjusted_return_bounds_bps: Interval
    status: str
    estimand: str = "CLIPPED_CASH_RETURN_MINUS_FIXED_BETA_CLIPPED_OPEN_CLOSE_BENCHMARK_RETURN"


@dataclass(frozen=True, slots=True)
class ResearchYield:
    elapsed_sessions: int
    covered_sessions: int
    candidate_entries: int
    point_forecasts: int
    scored_forecasts: int
    observed_mean_brier_improvement: Decimal | None
    equal_session_brier_improvement_bounds: Interval
    forecast_coverage: Decimal | None
    status: str
    estimand: str = "RECONSTRUCTED_TIME_SPLIT_BRIER_GAIN_VS_FROZEN_BASELINE"
    certifies_causal_research_value: bool = False


@dataclass(frozen=True, slots=True)
class SourceVerification:
    session_date: date
    normalized_source_sha256: str
    source_schema: str
    raw_semantics_recompiled: bool
    status: str
    raw_fee_quote_rows_recompiled: bool = False
    verification_scope: str = "SIGNED_NORMALIZED_CONTENT_ONLY"
    coverage_available_ts_utc: datetime | None = None


@dataclass(frozen=True, slots=True)
class PaperResearchDiagnostics:
    plan_sha256: str
    cohort_sha256: str
    cohort_report_sha256: str
    inputs_sha256: str
    economic_inputs_sha256: str | None
    raw_inputs_sha256: str | None
    as_of_ts_utc: datetime
    planned_sessions: int
    elapsed_sessions: int
    session_status: tuple[tuple[date, str], ...]
    source_verification: tuple[SourceVerification, ...]
    signal_decay: SignalDecay
    fill_forecasts: tuple[FillForecast, ...]
    fill_markouts: tuple[FillMarkout, ...]
    attribution: tuple[HorizonAttribution, ...]
    no_chase: tuple[PaperNoChaseReport, ...]
    benchmark_sessions: tuple[BenchmarkSession, ...]
    research_yield: ResearchYield
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    statistical_claim: str = "DESCRIPTIVE_FIXED_PLAN_NO_NEW_SIGNIFICANCE_TEST_OR_EDGE_CLAIM"
    authorizes_training: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def _read_quotes(path: Path, cost: PaperExecutionCostReport, as_of: datetime) -> QuoteBook:
    raw = _bounded_bytes(path, 32*1024*1024)
    if hashlib.sha256(raw).hexdigest() != cost.market_artifact_sha256:
        raise ValueError("diagnostic market artifact changed")
    data = _unique_json(raw)
    if (
        data.get("schema") not in (
            "scorpion.paper-cost-source.v1", "scorpion.paper-cost-source.v2",
            "scorpion.paper-cost-source.v3",
        )
        or data.get("authority") != "RESEARCH_ONLY"
        or data.get("market_source_id") != cost.market_source_id
        or data.get("account_ref") != cost.account_ref
        or data.get("journal_sha256") != cost.journal_sha256
        or data.get("outcome_export_sha256") != cost.outcome_export_sha256
    ):
        raise ValueError("diagnostic causal quote source required")
    through = _stamp(data.get("observed_through_ts_utc"))
    collected = _stamp(data.get("collected_ts_utc"))
    if not through <= collected <= as_of:
        raise ValueError("diagnostic quote source chronology")
    return QuoteBook(_quote_index(data.get("quotes"), through=through), through,
                     _text(data["schema"]))


def _raw_inputs(
    path: Path | None, pin: str | None, sessions: tuple[date, ...],
) -> dict[date, dict[str, Path | str]]:
    if (path is None) != (pin is None):
        raise ValueError("diagnostic raw index and independent pin required together")
    if path is None:
        return {}
    raw = _bounded_bytes(path, 1024*1024)
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("diagnostic raw index pin mismatch")
    data = _unique_json(raw)
    _fields(data, {"schema", "sessions"})
    values = data["sessions"]
    if data["schema"] != "scorpion.paper-diagnostic-raw-inputs.v1" or (
        not isinstance(values, list) or len(values) > 252
    ):
        raise ValueError("diagnostic raw index schema or bound")
    result: dict[date, dict[str, Path | str]] = {}
    for value in values:
        if not isinstance(value, dict):
            raise ValueError("diagnostic raw input row")
        fields = {"session_date", "outcome_draft", "outcome_draft_sha256",
                  "fee_source", "quote_source"}
        if "coverage_source" in value:
            fields.add("coverage_source")
        _fields(value, fields)
        day = _day(value["session_date"])
        if day in result or day not in sessions:
            raise ValueError("diagnostic raw input roster conflict")
        result[day] = {
            "outcome_draft": path.parent/_text(value["outcome_draft"]),
            "outcome_draft_sha256": _hex(value["outcome_draft_sha256"], 32).hex(),
            "fee_source": path.parent/_text(value["fee_source"]),
            "quote_source": path.parent/_text(value["quote_source"]),
        }
        if "coverage_source" in value:
            result[day]["coverage_source"] = path.parent/_text(value["coverage_source"])
    return result


def _verify_originals(
    data: dict[str, object], admission: PaperOutcomeAdmission,
    original: dict[str, Path | str], cost_policy: Path, cost_policy_pin: str,
) -> tuple[bool, bool, str]:
    if data.get("schema") == "scorpion.paper-cost-source.v3":
        from .paper_raw_evidence import verify_cost_source_material

        verify_cost_source_material(
            data, admission, outcome_draft=Path(original["outcome_draft"]),
            outcome_draft_pin=str(original["outcome_draft_sha256"]),
            cost_policy=cost_policy, cost_policy_pin=cost_policy_pin,
            fee_source=Path(original["fee_source"]), quote_source=Path(original["quote_source"]),
            coverage_source=(Path(original["coverage_source"])
                             if "coverage_source" in original else None),
        )
        return True, True, "SCOPED_RAW_ORIGINALS_AND_DECLARED_COVERAGE_RECOMPILED"
    if data.get("schema") != "scorpion.paper-cost-source.v2":
        raise ValueError("diagnostic raw recompilation requires supported v2/v3 originals")
    if "coverage_source" in original:
        raise ValueError("v2 coverage originals lack an independent pin; full proof requires v3")
    from .paper_evidence_collector import verify_reviewed_outcomes
    from .paper_source_normalization import (
        normalize_fee_csv,
        normalize_quote_csv,
        pinned_bytes,
    )
    from .provenance import canonical_json

    outcome = verify_reviewed_outcomes(
        admission, draft_path=Path(original["outcome_draft"]),
        draft_pin=str(original["outcome_draft_sha256"]),
    )
    fees = normalize_fee_csv(pinned_bytes(
        Path(original["fee_source"]), _hex(data.get("fee_source_sha256"), 32).hex(),
    ))
    quotes = normalize_quote_csv(pinned_bytes(
        Path(original["quote_source"]), _hex(data.get("quote_source_sha256"), 32).hex(),
    ))
    if (
        canonical_json(fees) != canonical_json(data.get("fees"))
        or canonical_json(quotes) != canonical_json(data.get("quotes"))
        or {v["venue_order_id"] for v in fees} != {
            v.venue_order_id for v in outcome.labels if v.venue_order_id is not None
        }
    ):
        raise ValueError("diagnostic normalized CSV rows differ from signed source")
    # v2 contains no original-coverage pin or scoped fee-file schema. Row
    # reproduction is useful, but cannot silently acquire the v3 proof scope.
    return False, True, "RAW_CSV_ROWS_RECOMPILED_COVERAGE_ATTESTATION_ONLY"


def _delay_rows(
    day: date, cost: PaperExecutionCostReport, index: QuoteBook, plan: DiagnosticPlan,
) -> list[DelayRow]:
    result: list[DelayRow] = []
    hours = session_hours(day)
    assert hours is not None
    for route in cost.routes:
        start = route.initial_ts_utc
        if start is None:
            raise ValueError("diagnostic route lacks initial timestamp")
        target = start+timedelta(seconds=plan.horizon_seconds)
        final = _mid(index, route.ticker, target, plan.max_quote_age_ms)
        for delay in plan.delays:
            point = start+timedelta(seconds=delay)
            mid = _mid(index, route.ticker, point, plan.max_quote_age_ms)
            reason = "OBSERVED_GROSS_QUOTE_PATH"
            value = None
            if not hours[0] <= start < target < hours[1]:
                reason = "OUTSIDE_SESSION"
            elif mid is None or final is None:
                reason = "MISSING_STALE_OR_INVALIDATED_MARK"
            else:
                value = (final-mid)/route.decision_midpoint*BPS
            result.append(DelayRow(day, route.call_id, delay, mid, final, value, reason))
    return result


def _decay(
    rows: list[DelayRow], cohort: VerifiedPaperCohort, plan: DiagnosticPlan,
) -> SignalDecay:
    curve: list[DelayPoint] = []
    by_day_delay: dict[tuple[date, int], list[Decimal | None]] = defaultdict(list)
    for row in rows:
        by_day_delay[row.session_date, row.delay_seconds].append(row.remaining_move_bps)
    for delay in plan.delays:
        daily: list[Interval] = []
        observed = unknown = 0
        for day in cohort.report.sessions:
            if day.status not in ("COVERED_COMPLETE", "COVERED_CENSORED", "COVERED_EMPTY"):
                daily.append((-plan.clip_bps, plan.clip_bps))
                unknown += 1
                continue
            values = by_day_delay.get((day.session_date, delay), [])
            if day.status == "COVERED_EMPTY":
                daily.append((ZERO, ZERO))
            elif not values or len(values) != day.expected_routes:
                daily.append((-plan.clip_bps, plan.clip_bps))
                unknown += 1
            else:
                observed += sum(v is not None for v in values)
                intervals = [(-plan.clip_bps, plan.clip_bps) if v is None else
                             (_clip(v, plan.clip_bps), _clip(v, plan.clip_bps)) for v in values]
                daily.append(_interval_mean(intervals, plan.clip_bps))
        curve.append(DelayPoint(delay, observed, unknown, _interval_mean(daily, plan.clip_bps)))
    bracket, status = identify_half_life(tuple(curve))
    return SignalDecay(tuple(rows), tuple(curve), bracket, status)


def _markouts(
    day: date, cost: PaperExecutionCostReport, outcome_raw: bytes,
    labels: tuple[PaperOutcomeLabel, ...], index: QuoteBook, plan: DiagnosticPlan,
) -> list[FillMarkout]:
    data = _unique_json(outcome_raw)
    values = data["orders"]
    if not isinstance(values, list):
        raise ValueError("diagnostic order roster")
    by_feature = {v.feature_sha256: v for v in labels}
    result: list[FillMarkout] = []
    hours = session_hours(day)
    assert hours is not None
    for value in values:
        order = _parse_order(value)
        label = by_feature.get(order.feature_hash)
        if label is None or label.observed_fill_target is None:
            continue
        for fid, qty, price, filled in order.fills:
            before = _mid(index, order.ticker, filled, plan.max_quote_age_ms)
            for horizon in plan.markouts:
                target = filled+timedelta(seconds=horizon)
                after = _mid(index, order.ticker, target, plan.max_quote_age_ms)
                if not hours[0] <= filled < target < hours[1]:
                    after = None
                marked = qty*(after-price) if after is not None else None
                move = qty*(after-before) if after is not None and before is not None else None
                result.append(FillMarkout(
                    day, label.call_id, fid, horizon, qty, filled, price, before, after,
                    marked, move, -move if move is not None else None,
                    "OBSERVED_FILL_MARKOUT" if move is not None else "UNRESOLVED_CAUSAL_MARK",
                ))
    return result


def _yield_report(
    cohort: VerifiedPaperCohort, forecasts: tuple[FillForecast, ...],
) -> ResearchYield:
    daily: list[Interval] = []
    complete = 0
    for day in cohort.report.sessions:
        if day.status not in ("COVERED_COMPLETE", "COVERED_CENSORED", "COVERED_EMPTY"):
            daily.append((-ONE, ONE))
            continue
        complete += 1
        candidates = [v for v in forecasts if v.session_date == day.session_date]
        if day.status == "COVERED_EMPTY":
            daily.append((ZERO, ZERO))
        elif not candidates:
            daily.append((-ONE, ONE))
        else:
            daily.append(_interval_mean([
                (-ONE, ONE) if v.brier_improvement is None else
                (v.brier_improvement, v.brier_improvement) for v in candidates
            ], ONE))
    scored = [v.brier_improvement for v in forecasts if v.brier_improvement is not None]
    bounds = _interval_mean(daily, ONE)
    return ResearchYield(
        len(cohort.report.sessions), complete, len(forecasts),
        sum(v.probability is not None for v in forecasts), len(scored),
        _mean(scored) if scored else None, bounds,
        Decimal(len(scored))/len(forecasts) if forecasts else None,
        "DESCRIPTIVE_POSITIVE_GAIN" if bounds[0] > 0 else
        "DESCRIPTIVE_ADVERSE_GAIN" if bounds[1] < 0 else "UNRESOLVED_OR_NO_IDENTIFIED_GAIN",
    )


def build_paper_research_diagnostics(
    *, plan_path: Path, expected_plan_sha256: str, cohort_path: Path,
    inputs_path: Path, trust_path: Path, cost_policy_path: Path, as_of: datetime,
    economic_inputs_path: Path | None = None,
    raw_inputs_path: Path | None = None, expected_raw_inputs_sha256: str | None = None,
) -> PaperResearchDiagnostics:
    """Rebuild original signed evidence; never trust caller-supplied numeric reports."""
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        return _build(
            plan_path, expected_plan_sha256, cohort_path, inputs_path, trust_path,
            cost_policy_path, as_of, economic_inputs_path,
            raw_inputs_path, expected_raw_inputs_sha256,
        )


def _build(
    plan_path: Path, plan_pin: str, cohort_path: Path, inputs_path: Path,
    trust_path: Path, cost_policy_path: Path, as_of: datetime,
    economic_path: Path | None,
    raw_path: Path | None, raw_pin: str | None,
) -> PaperResearchDiagnostics:
    if as_of.tzinfo is None or as_of.utcoffset() is None or as_of > datetime.now(UTC):
        raise ValueError("diagnostic cutoff must be aware and not in the future")
    plan = load_diagnostic_plan(plan_path, plan_pin)
    inputs_pin = hashlib.sha256(_bounded_bytes(inputs_path, 1024*1024)).hexdigest()
    economic_pin = (hashlib.sha256(_bounded_bytes(economic_path, 1024*1024)).hexdigest()
                    if economic_path is not None else None)
    cohort = load_verified_paper_cohort(
        cohort_path=cohort_path, expected_cohort_sha256=plan.cohort_sha256,
        inputs_path=inputs_path, trust_path=trust_path, cost_policy_path=cost_policy_path,
        as_of=as_of,
    )
    first = session_hours(cohort.policy.sessions[0])
    if first is None or not cohort.policy.registered_ts_utc <= plan.registered < first[0]:
        raise ValueError("diagnostic plan must be frozen before cohort opens")
    if plan.registered > as_of:
        raise ValueError("diagnostic cutoff precedes plan")
    elapsed = tuple(v.session_date for v in cohort.report.sessions)
    originals = _raw_inputs(raw_path, raw_pin, elapsed)
    inputs = _input_rows(inputs_path, elapsed)
    costs = dict(cohort.costs)
    benchmark_prices: dict[date, tuple[Decimal | None, Decimal | None]] = {}
    delays: list[DelayRow] = []
    marks: list[FillMarkout] = []
    cases: list[FillCase] = []
    attribution: list[HorizonAttribution] = []
    comparisons: list[PaperNoChaseReport] = []
    verification: list[SourceVerification] = []
    coverage_available: dict[date, datetime] = {}
    blockers: set[str] = set()
    for day in elapsed:
        if day not in costs:
            blockers.add("missing_or_invalid_session_evidence")
            continue
        cost, row = costs[day], inputs[day]
        admission = PaperOutcomeAdmission(
            row["journal"], trust_path, cohort.policy.trust_sha256,
            row["outcome_export"], row["source_artifact"],
            _read_signature(row["collector_signature"]),
            _read_signature(row["reviewer_signature"]), as_of,
        )
        outcome = admission.verify()
        raw = _bounded_bytes(row["outcome_export"])
        if (outcome.report_sha256 != cost.outcome_report_sha256
                or hashlib.sha256(raw).hexdigest() != cost.outcome_export_sha256):
            raise ValueError("diagnostic original outcome changed")
        cost_raw = _bounded_bytes(row["cost_export"])
        if hashlib.sha256(cost_raw).hexdigest() != cost.cost_export_sha256:
            raise ValueError("diagnostic cost export changed during rebuild")
        reviewed_cost = _stamp(_unique_json(cost_raw)["reviewed_ts_utc"])
        if outcome.reviewed_ts_utc is None:
            raise ValueError("diagnostic outcome review time unavailable")
        coverage_available[day] = max(reviewed_cost, outcome.reviewed_ts_utc)
        features = load_paper_intent_features(row["journal"])
        if features.journal_sha256 != cost.journal_sha256:
            raise ValueError("diagnostic original journal changed")
        labels = {v.feature_sha256: v for v in outcome.labels}
        for feature in features.rows:
            label = labels[feature.feature_sha256]
            target = label.observed_fill_target
            cases.append(FillCase(
                day, feature.feature_sha256, feature.role,
                _stamp(feature.features["intent_ts_utc"]), label.available_ts_utc,
                target > 0 if target is not None else None,
            ))
        attribution.extend(attribute_horizon(day, route) for route in cost.routes)
        comparisons.append(compare_paper_no_chase(cost))
        try:
            index = _read_quotes(row["market_artifact"], cost, as_of)
        except ValueError:
            blockers.add("missing_or_invalid_receipt_causal_quote_source")
            index = QuoteBook({}, datetime.min.replace(tzinfo=UTC))
        raw_verified = raw_rows_verified = False
        verification_scope = "SIGNED_NORMALIZED_CONTENT_ONLY"
        if day in originals:
            original = originals[day]
            raw_source = _bounded_bytes(row["market_artifact"], 32*1024*1024)
            if hashlib.sha256(raw_source).hexdigest() != cost.market_artifact_sha256:
                raise ValueError("diagnostic raw-source manifest changed")
            raw_verified, raw_rows_verified, verification_scope = _verify_originals(
                _unique_json(raw_source), admission, original,
                cost_policy_path, cohort.policy.cost_policy_sha256,
            )
        if not raw_verified:
            blockers.add("raw_source_semantics_not_recompiled")
        verification.append(SourceVerification(
            day, cost.market_artifact_sha256, index.source_schema, raw_verified,
            "RAW_ORIGINALS_RECOMPILED" if raw_verified else
            "RAW_CSV_ROWS_RECOMPILED" if raw_rows_verified else "SIGNED_CONTENT_ONLY",
            raw_rows_verified, verification_scope, coverage_available[day],
        ))
        hours = session_hours(day)
        assert hours is not None
        benchmark_prices[day] = (
            _mid(index, plan.benchmark_ticker, hours[0], plan.max_quote_age_ms),
            _mid(index, plan.benchmark_ticker, hours[1], plan.max_quote_age_ms),
        )
        delays.extend(_delay_rows(day, cost, index, plan))
        marks.extend(_markouts(day, cost, raw, outcome.labels, index, plan))
        if len(delays)+len(marks) > 200_000 or len(cases) > 10_000:
            raise ValueError("diagnostic output resource bound")
    covered = frozenset(v.session_date for v in cohort.report.sessions
                        if v.status in ("COVERED_COMPLETE", "COVERED_CENSORED", "COVERED_EMPTY"))
    forecasts = chronological_fill_forecasts(
        tuple(cases), sessions=elapsed, covered_sessions=covered, plan=plan,
        coverage_available=coverage_available,
    )
    economic = economic_intervals(
        cohort, cohort_inputs=inputs_path, trust_path=trust_path,
        index_path=economic_path, clip=float(plan.clip_bps),
    )
    benchmarks: list[BenchmarkSession] = []
    for day, interval, identity in economic:
        hours = session_hours(day)
        assert hours is not None
        opening, closing = benchmark_prices.get(day, (None, None))
        observed = (closing/opening-ONE)*BPS if opening is not None and closing is not None else None
        bounds = Decimal(str(interval[0])), Decimal(str(interval[1]))
        if observed is None:
            spread = plan.clip_bps*abs(plan.benchmark_beta)
            adjusted = bounds[0]-spread, bounds[1]+spread
            status = ("UNRESOLVED_BENCHMARK_MARKS" if spread else
                      "FIXED_ZERO_BETA_CASH_RETURN" if bounds[0] == bounds[1] else identity)
            if spread:
                blockers.add("benchmark_marks_unavailable")
        else:
            excess = plan.benchmark_beta*_clip(observed, plan.clip_bps)
            adjusted = bounds[0]-excess, bounds[1]-excess
            status = "FIXED_BETA_ADJUSTED_CASH_RETURN" if bounds[0] == bounds[1] else identity
            if abs(observed) > plan.clip_bps:
                blockers.add("benchmark_return_outside_preregistered_support")
        if bounds[0] != bounds[1]:
            blockers.add("economic_sessions_unresolved")
        benchmarks.append(BenchmarkSession(day, bounds, observed, plan.benchmark_beta,
                                           adjusted, status))
    if any(v.status != "OBSERVED_FILL_MARKOUT" for v in marks):
        blockers.add("fill_markout_coverage_incomplete")
    if any(v.remaining_move_bps is not None and abs(v.remaining_move_bps) > plan.clip_bps
           for v in delays):
        blockers.add("delay_path_outside_preregistered_support")
    if any(v.probability is None for v in forecasts):
        blockers.add("fill_probability_abstentions")
    if any(v.marked_pnl_usd is None for v in attribution):
        blockers.add("horizon_attribution_incomplete")
    if any(v.session_date not in covered for v in cohort.report.sessions):
        blockers.add("full_session_denominator_unverified")
    if hashlib.sha256(_bounded_bytes(inputs_path, 1024*1024)).hexdigest() != inputs_pin:
        raise ValueError("diagnostic input index changed")
    if economic_path is not None and (
        hashlib.sha256(_bounded_bytes(economic_path, 1024*1024)).hexdigest() != economic_pin
    ):
        raise ValueError("diagnostic economic index changed")
    if raw_path is not None and (
        hashlib.sha256(_bounded_bytes(raw_path, 1024*1024)).hexdigest() != raw_pin
    ):
        raise ValueError("diagnostic raw index changed")
    decay = _decay(delays, cohort, plan)
    gain = _yield_report(cohort, forecasts)
    material = (
        plan.digest, cohort.report.report_sha256, inputs_pin, economic_pin, raw_pin,
        tuple(verification), as_of,
        decay, forecasts, tuple(marks), tuple(attribution), tuple(comparisons),
        tuple(benchmarks), gain, tuple(sorted(blockers)),
    )
    return PaperResearchDiagnostics(
        plan.digest, plan.cohort_sha256, cohort.report.report_sha256,
        inputs_pin, economic_pin, raw_pin,
        as_of.astimezone(UTC), len(cohort.policy.sessions), len(elapsed),
        tuple((v.session_date, v.status) for v in cohort.report.sessions), tuple(verification), decay,
        forecasts, tuple(marks), tuple(attribution), tuple(comparisons), tuple(benchmarks),
        gain, tuple(sorted(blockers)), stable_hash(("paper-research-diagnostics-v1", material)),
    )
