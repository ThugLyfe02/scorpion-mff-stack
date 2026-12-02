"""Research-only, preregistered paper opportunity, markout and fill calibration.

Observed market paths are not hypothetical fills. Equal-session summaries
avoid treating correlated intraday fills as independent statistical trials.
"""
from __future__ import annotations

import hashlib
import math
import statistics
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

from .causal_features import load_paper_intent_features
from .config import MARKET_TZ
from .execution_meta_labels import (
    PaperOutcomeAdmission,
    _bounded_bytes,
    _count,
    _fields,
    _parse_order,
    _stamp,
    _text,
    _unique_json,
)
from .paper_cost_draft import QuoteEvent, _quote_index, _select_mark
from .paper_session_statistics import _day, _input_rows, _read_signature, load_verified_paper_cohort
from .paper_source_normalization import normalize_quote_csv, pinned_bytes
from .provenance import canonical_json, stable_hash
from .session_calendar import session_hours

QuoteIndex = dict[str, tuple[list[datetime], list[QuoteEvent]]]


@dataclass(frozen=True, slots=True)
class CloseoutPlan:
    digest: str
    cohort_pin: str
    registered: datetime
    benchmark: str
    horizon: int
    delays: tuple[int, ...]
    markout: int
    minimum_prior_sessions: int
    max_mark_age_ms: int


def load_plan(path: Path, pin: str) -> CloseoutPlan:
    raw = _bounded_bytes(path, 65536)
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("closeout plan pin mismatch")
    data = _unique_json(raw)
    _fields(data, {
        "schema", "authority", "cohort_sha256", "registered_ts_utc", "benchmark",
        "horizon_seconds", "delay_seconds", "markout_seconds", "minimum_prior_sessions",
        "max_mark_age_ms",
    })
    if data["schema"] != "scorpion.paper-closeout-plan.v1" or data["authority"] != "RESEARCH_ONLY":
        raise ValueError("closeout plan authority")
    horizon = _count(data["horizon_seconds"])
    raw_delays = data["delay_seconds"]
    if not isinstance(raw_delays, list) or not 2 <= len(raw_delays) <= 16:
        raise ValueError("closeout delay grid bound")
    delays = tuple(raw_delays)
    markout = _count(data["markout_seconds"])
    prior, age = _count(data["minimum_prior_sessions"]), _count(data["max_mark_age_ms"])
    if (
        not all(type(v) is int and 0 <= v < horizon for v in delays)
        or delays[0] != 0 or tuple(sorted(set(delays))) != delays
        or horizon > 3600 or markout > 3600 or not 5 <= prior <= 100 or age > 3000
    ):
        raise ValueError("closeout plan bounds")
    return CloseoutPlan(
        pin, _text(data["cohort_sha256"]), _stamp(data["registered_ts_utc"]),
        _text(data["benchmark"]), horizon, delays, markout, prior, age,
    )


def _mid(index: QuoteIndex, ticker: str, target: datetime, age: int) -> Decimal | None:
    mark = _select_mark(
        index, ticker=ticker, initial=target-timedelta(milliseconds=age),
        target=target, max_age_ms=age,
    )
    if mark is None or mark.bid is None or mark.ask is None:
        return None
    return (mark.bid+mark.ask)/2


def delayed_opportunity(
    index: QuoteIndex, *, ticker: str, benchmark: str, arrival: datetime,
    horizon: int, delays: tuple[int, ...], age: int,
) -> tuple[float | None, ...]:
    """Equal-notional fixed-beta=1 relative market move; no fill/P&L assumption."""
    end = arrival+timedelta(seconds=horizon)
    hours = session_hours(arrival.astimezone(MARKET_TZ).date())
    # Compare in UTC, while exchange calendar is market-local.
    if hours is None or not hours[0] <= arrival < end < hours[1]:
        return (None,)*len(delays)
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        last, base_last = _mid(index, ticker, end, age), _mid(index, benchmark, end, age)
        results: list[float | None] = []
        for delay in delays:
            start = arrival+timedelta(seconds=delay)
            first, base_first = _mid(index, ticker, start, age), _mid(index, benchmark, start, age)
            if None in (last, base_last, first, base_first):
                results.append(None)
            elif last is not None and base_last is not None and first and base_first:
                results.append(float(10_000*(last/first-base_last/base_first)))
            else:
                results.append(None)
        return tuple(results)


@dataclass(frozen=True, slots=True)
class FillSample:
    session: date
    identity: str
    role: str
    spread_bucket: str
    available_at: datetime | None
    target: bool | None


@dataclass(frozen=True, slots=True)
class FillForecast:
    session: date
    identity: str
    role: str
    prior_sessions: int
    group_sessions: int
    baseline_probability: float | None
    challenger_probability: float | None
    observed_target: bool | None


def walk_forward_fill(
    samples: tuple[FillSample, ...], *, minimum_prior_sessions: int,
) -> tuple[FillForecast, ...]:
    """Fixed-role baseline vs shrinkage by spread; only embargoed prior labels.

    Each prior session has equal mass regardless of order count. Missing and
    rejected outcomes are not negative fill labels. Forecasts are retrospective
    walk-forward diagnostics conditional on the observed candidate roster.
    """
    if not 5 <= minimum_prior_sessions <= 100 or len(samples) > 200_000:
        raise ValueError("fill research sample bound")
    if len({row.identity for row in samples}) != len(samples):
        raise ValueError("fill research duplicate identity")
    by_day: dict[date, list[FillSample]] = {}
    for row in samples:
        if row.role not in ("INITIAL", "CHASE") or row.spread_bucket not in ("TIGHT", "WIDE"):
            raise ValueError("fill research invalid feature bucket")
        if row.target is not None and (
            type(row.target) is not bool or row.available_at is None
            or row.available_at.tzinfo is None or row.available_at.utcoffset() is None
        ):
            raise ValueError("fill research target availability")
        by_day.setdefault(row.session, []).append(row)
    history: list[FillSample] = []
    result: list[FillForecast] = []
    for day, rows in sorted(by_day.items()):
        hours = session_hours(day)
        if hours is None:
            raise ValueError("fill research non-session date")
        embargo = hours[0]-timedelta(hours=24)
        eligible = [r for r in history if r.target is not None
                    and r.available_at is not None and r.available_at <= embargo]
        buckets: dict[tuple[str, str], dict[date, list[float]]] = {}
        for item in eligible:
            for bucket_key in ("ALL", item.spread_bucket):
                buckets.setdefault((item.role, bucket_key), {}).setdefault(item.session, []).append(
                    float(bool(item.target)),
                )
        for row in sorted(rows, key=lambda x: x.identity):
            prior = [statistics.fmean(v) for v in buckets.get((row.role, "ALL"), {}).values()]
            group = [
                statistics.fmean(v) for v in buckets.get(
                    (row.role, row.spread_bucket), {},
                ).values()
            ]
            baseline = challenger = None
            if len(prior) >= minimum_prior_sessions:
                baseline = (1+math.fsum(prior))/(2+len(prior))
                challenger = (5*baseline+math.fsum(group))/(5+len(group))
            result.append(FillForecast(
                day, row.identity, row.role, len(prior), len(group), baseline, challenger,
                row.target,
            ))
        history.extend(rows)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Opportunity:
    session: date
    call_id: str
    benchmark_relative_bps: tuple[float | None, ...]
    initially_dispatched: bool


@dataclass(frozen=True, slots=True)
class Markout:
    session: date
    fill_id: str
    call_id: str
    quantity: int
    fill_to_mid_bps: float | None
    mid_to_mid_bps: float | None


@dataclass(frozen=True, slots=True)
class CostDecomposition:
    session: date
    call_id: str
    timing_usd: Decimal
    within_leg_usd: Decimal
    fees_usd: Decimal
    opportunity_usd: Decimal
    implementation_shortfall_usd: Decimal


@dataclass(frozen=True, slots=True)
class ResearchCloseout:
    plan_sha256: str
    cohort_report_sha256: str
    sessions: tuple[tuple[date, str], ...]
    delay_seconds: tuple[int, ...]
    paired_routes: int
    paired_sessions: int
    paired_relative_bps: tuple[float | None, ...]
    first_half_retention_crossing_seconds: int | None
    opportunities: tuple[Opportunity, ...]
    markouts: tuple[Markout, ...]
    decompositions: tuple[CostDecomposition, ...]
    fill_forecasts: tuple[FillForecast, ...]
    evaluated_fill_sessions: int
    evaluated_fill_targets: int
    baseline_session_brier: float | None
    challenger_session_brier: float | None
    paired_brier_gain: float | None
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    estimand: str = "FIXED_BENCHMARK_PATH_DIAGNOSTICS_NOT_CAUSAL_ALPHA_OR_PROFIT"
    authorizes_training: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def paired_decay(
    opportunities: tuple[Opportunity, ...], delays: tuple[int, ...],
) -> tuple[int, int, tuple[float | None, ...], int | None]:
    by_day: dict[date, list[tuple[float, ...]]] = {}
    for row in opportunities:
        if len(row.benchmark_relative_bps) != len(delays):
            raise ValueError("opportunity delay shape")
        values = tuple(v for v in row.benchmark_relative_bps if v is not None)
        if len(values) == len(delays):
            by_day.setdefault(row.session, []).append(values)
    if not by_day:
        return 0, 0, (None,)*len(delays), None
    means = tuple(statistics.fmean(
        statistics.fmean(v[i] for v in rows) for rows in by_day.values()
    ) for i in range(len(delays)))
    crossing = next((d for d, value in zip(delays[1:], means[1:], strict=True)
                     if means[0] > 0 and value <= means[0]/2), None)
    return sum(map(len, by_day.values())), len(by_day), means, crossing


def _fill_scores(
    forecasts: tuple[FillForecast, ...],
) -> tuple[int, int, float | None, float | None, float | None]:
    paired: dict[date, list[tuple[float, float]]] = {}
    for row in forecasts:
        p, q, y = row.baseline_probability, row.challenger_probability, row.observed_target
        if p is not None and q is not None and y is not None:
            paired.setdefault(row.session, []).append(((p-int(y))**2, (q-int(y))**2))
    if not paired:
        return 0, 0, None, None, None
    baseline, challenger = (
        statistics.fmean(statistics.fmean(pair[i] for pair in rows) for rows in paired.values())
        for i in (0, 1)
    )
    return len(paired), sum(map(len, paired.values())), baseline, challenger, baseline-challenger


def evaluate_closeout(
    *, plan_path: Path, plan_pin: str, cohort_path: Path, inputs_path: Path,
    trust_path: Path, cost_policy_path: Path, quote_inputs: Path, as_of: datetime,
) -> ResearchCloseout:
    plan = load_plan(plan_path, plan_pin)
    if as_of.tzinfo is None or as_of.utcoffset() is None or as_of > datetime.now(UTC):
        raise ValueError("closeout invalid cutoff")
    cohort = load_verified_paper_cohort(
        cohort_path=cohort_path, expected_cohort_sha256=plan.cohort_pin,
        inputs_path=inputs_path, trust_path=trust_path, cost_policy_path=cost_policy_path,
        as_of=as_of,
    )
    hours = session_hours(cohort.policy.sessions[0])
    if hours is None or plan.registered >= hours[0] or as_of < plan.registered:
        raise ValueError("closeout plan not prospective")
    days = tuple(row.session_date for row in cohort.report.sessions)
    inputs = _input_rows(inputs_path, days)
    idx = _unique_json(_bounded_bytes(quote_inputs, 1024*1024))
    _fields(idx, {"schema", "sessions"})
    if (
        idx["schema"] != "scorpion.paper-closeout-quotes.v1"
        or not isinstance(idx["sessions"], list) or len(idx["sessions"]) > 252
    ):
        raise ValueError("closeout quote index scope")
    paths: dict[date, Path] = {}
    for row in idx["sessions"]:
        if not isinstance(row, dict):
            raise ValueError("closeout quote input shape")
        _fields(row, {"session_date", "quote_csv"})
        day = _day(row["session_date"])
        if day not in days or day in paths:
            raise ValueError("closeout quote input roster")
        paths[day] = quote_inputs.parent/_text(row["quote_csv"])
    costs = dict(cohort.costs)
    session_rows: list[tuple[date, str]] = []
    opportunities: list[Opportunity] = []
    markouts: list[Markout] = []
    samples: list[FillSample] = []
    decomp: list[CostDecomposition] = []
    for stat in cohort.report.sessions:
        day = stat.session_date
        cost = costs.get(day)
        if cost is None or stat.status not in (
            "COVERED_COMPLETE", "COVERED_CENSORED", "COVERED_EMPTY",
        ):
            session_rows.append((day, "SESSION_EVIDENCE_UNQUALIFIED"))
            continue
        source = inputs[day]
        admission = PaperOutcomeAdmission(
            source["journal"], trust_path, cohort.policy.trust_sha256, source["outcome_export"],
            source["source_artifact"], _read_signature(source["collector_signature"]),
            _read_signature(source["reviewer_signature"]), as_of,
        )
        outcome = admission.verify()
        evidence = load_paper_intent_features(source["journal"])
        if (
            outcome.report_sha256 != cost.outcome_report_sha256
            or evidence.journal_sha256 != cost.journal_sha256
        ):
            raise ValueError("closeout signed evidence changed")
        labels = {row.feature_sha256: row for row in outcome.labels}
        for feature in evidence.rows:
            label = labels[feature.feature_sha256]
            quantity = label.observed_fill_target
            samples.append(FillSample(
                day, feature.feature_sha256, feature.role,
                "TIGHT" if Decimal(str(feature.features["spread_bps"])) <= 25 else "WIDE",
                label.available_ts_utc, quantity > 0 if quantity is not None else None,
            ))
        for route in cost.routes:
            if route.complete:
                t, w, f, o, total = (
                    route.timing_cost_usd, route.within_leg_slippage_usd, route.net_fees_usd,
                    route.opportunity_cost_usd, route.net_shortfall_usd,
                )
                if t is None or w is None or f is None or o is None or total is None:
                    raise ValueError("closeout cost decomposition missing component")
                with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
                    if t+w+f+o != total:
                        raise ValueError("closeout cost conservation")
                decomp.append(CostDecomposition(day, route.call_id, t, w, f, o, total))
        index: QuoteIndex = {}
        session_state = "QUOTES_MISSING_OR_LEGACY"
        if day in paths:
            raw_source = pinned_bytes(source["market_artifact"], cost.market_artifact_sha256)
            data = _unique_json(raw_source)
            if data.get("schema") == "scorpion.paper-cost-source.v2":
                quote_pin = _text(data.get("quote_source_sha256"))
                normalized = normalize_quote_csv(pinned_bytes(paths[day], quote_pin))
                if canonical_json(normalized) != canonical_json(data.get("quotes")):
                    raise ValueError("closeout quote normalization conflict")
                through = _stamp(data.get("observed_through_ts_utc"))
                index = _quote_index(normalized, through=through)
                session_state = "QUOTE_SOURCE_REPRODUCED"
        session_rows.append((day, session_state))
        for feature in evidence.rows:
            if feature.role == "INITIAL":
                label = labels[feature.feature_sha256]
                opportunities.append(Opportunity(
                    day, feature.call_id, delayed_opportunity(
                        index, ticker=feature.ticker, benchmark=plan.benchmark,
                        arrival=_stamp(feature.features["received_ts_utc"]),
                        horizon=plan.horizon, delays=plan.delays, age=plan.max_mark_age_ms,
                    ), label.venue_order_id is not None,
                ))
        raw_export = _bounded_bytes(source["outcome_export"])
        if hashlib.sha256(raw_export).hexdigest() != outcome.export_sha256:
            raise ValueError("closeout order export changed")
        raw_orders = _unique_json(raw_export)["orders"]
        if not isinstance(raw_orders, list):
            raise ValueError("closeout order roster")
        for raw_order in raw_orders:
            order = _parse_order(raw_order)
            order_label = labels.get(order.feature_hash)
            if order_label is None or order_label.observed_fill_target is None:
                continue
            for fill_id, qty, price, when in order.fills:
                target = when+timedelta(seconds=plan.markout)
                session = session_hours(day)
                last = (
                    _mid(index, order.ticker, target, plan.max_mark_age_ms)
                    if session is not None and session[0] <= when < target < session[1] else None
                )
                first = _mid(index, order.ticker, when, plan.max_mark_age_ms)
                with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
                    markouts.append(Markout(
                        day, fill_id, order.call_id, qty,
                        float(10_000*(last/price-1)) if last is not None else None,
                        float(10_000*(last/first-1)) if last is not None and first else None,
                    ))
    forecasts = walk_forward_fill(tuple(samples), minimum_prior_sessions=plan.minimum_prior_sessions)
    paired, paired_days, means, crossing = paired_decay(tuple(opportunities), plan.delays)
    scored_days, scored, baseline, challenger, gain = _fill_scores(forecasts)
    fields = (
        plan.digest, cohort.report.report_sha256, tuple(session_rows), plan.delays, paired,
        paired_days, means, crossing, tuple(opportunities), tuple(markouts), tuple(decomp),
        forecasts, scored_days, scored, baseline, challenger, gain,
    )
    return ResearchCloseout(*fields, stable_hash(("paper-research-closeout-v1", fields)))
