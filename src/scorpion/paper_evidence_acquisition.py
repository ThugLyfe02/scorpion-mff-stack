"""Rank specific evidence repairs from rebuilt, signed paper observations.

The output measures current identification width, not expected profitability,
information gain, acquisition cost, statistical power or permission to trade.
All upper bounds condition on complete resolution with eligible original data.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

from .paper_research_diagnostics import (
    DiagnosticPlan,
    PaperResearchDiagnostics,
    build_paper_research_diagnostics,
    load_diagnostic_plan,
)
from .provenance import stable_hash
from .session_calendar import session_hours

ZERO = Decimal(0)
ONE = Decimal(1)
_COVERED = frozenset(("COVERED_COMPLETE", "COVERED_CENSORED", "COVERED_EMPTY"))


@dataclass(frozen=True, slots=True)
class MetricUncertainty:
    metric: str
    unit: str
    equal_session_bounds: tuple[Decimal, Decimal]
    identification_width: Decimal
    elapsed_session_denominator: int
    estimand: str


@dataclass(frozen=True, slots=True)
class RepairPotential:
    metric: str
    unit: str
    current_identification_width: Decimal
    maximum_conditional_width_reduction: Decimal
    maximum_fraction_of_current_width: Decimal


@dataclass(frozen=True, slots=True)
class EvidenceAction:
    action_id: str
    rank: int
    session_date: date | None
    action: str
    stage: int
    affected_observation_ids: tuple[str, ...]
    required_evidence: tuple[str, ...]
    potential: tuple[RepairPotential, ...]
    historical_resolution_scope: str
    reason: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    guaranteed_width_reduction: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class PaperEvidenceAcquisitionPlan:
    diagnostic_report_sha256: str
    diagnostic_plan_sha256: str
    cohort_sha256: str
    as_of_ts_utc: datetime
    planned_sessions: int
    elapsed_sessions: int
    metrics: tuple[MetricUncertainty, ...]
    actions: tuple[EvidenceAction, ...]
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    ranking_rule: str = "INTEGRITY_STAGE_THEN_MAX_FRACTION_OF_CURRENT_METRIC_WIDTH"
    reduction_scope: str = "CONDITIONAL_MAXIMUM_IDENTIFICATION_WIDTH_NOT_EXPECTED_VALUE"
    different_metrics_are_not_summed: bool = True
    actions_are_not_additive: bool = True
    respects_original_availability_times: bool = True
    authorizes_training: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


@dataclass(frozen=True, slots=True)
class _Candidate:
    day: date | None
    action: str
    stage: int
    ids: tuple[str, ...]
    evidence: tuple[str, ...]
    reductions: tuple[tuple[str, Decimal], ...]
    scope: str
    reason: str


def _metrics(report: PaperResearchDiagnostics) -> tuple[MetricUncertainty, ...]:
    n = report.elapsed_sessions
    result = [MetricUncertainty(
        f"opportunity_delay_{v.delay_seconds}s", "basis_points",
        v.session_mean_bounds_bps, v.session_mean_bounds_bps[1]-v.session_mean_bounds_bps[0],
        n, report.signal_decay.estimand,
    ) for v in report.signal_decay.curve]
    gain = report.research_yield.equal_session_brier_improvement_bounds
    result.append(MetricUncertainty(
        "forecast_brier_gain", "squared_probability_loss", gain, gain[1]-gain[0], n,
        report.research_yield.estimand,
    ))
    if n:
        lo = sum((v.adjusted_return_bounds_bps[0] for v in report.benchmark_sessions), ZERO)/n
        hi = sum((v.adjusted_return_bounds_bps[1] for v in report.benchmark_sessions), ZERO)/n
        result.append(MetricUncertainty(
            "fixed_beta_cash_return", "basis_points", (lo, hi), hi-lo, n,
            "CLIPPED_EQUAL_SESSION_CASH_RETURN_MINUS_FIXED_BETA_BENCHMARK",
        ))
    return tuple(result)


def _candidates(
    report: PaperResearchDiagnostics, plan: DiagnosticPlan,
) -> tuple[_Candidate, ...]:
    n = report.elapsed_sessions
    if not n:
        return (_Candidate(
            None, "OBSERVE_PREREGISTERED_SESSIONS", 3, (),
            ("Original signed observations from the existing prospective session roster",),
            (), "PROSPECTIVE_ONLY",
            "No session has elapsed; later data cannot be represented as observed now.",
        ),)
    result: list[_Candidate] = []
    delay_rows = defaultdict(list)
    markouts = defaultdict(list)
    forecasts = defaultdict(list)
    for delay_row in report.signal_decay.rows:
        delay_rows[delay_row.session_date].append(delay_row)
    for markout in report.fill_markouts:
        markouts[markout.session_date].append(markout)
    for forecast in report.fill_forecasts:
        forecasts[forecast.session_date].append(forecast)
    sources = {v.session_date: v for v in report.source_verification}
    benchmarks = {v.session_date: v for v in report.benchmark_sessions}
    for day, status in report.session_status:
        benchmark = benchmarks.get(day)
        if status not in _COVERED:
            widths = [(f"opportunity_delay_{d}s", 2*plan.clip_bps/n) for d in plan.delays]
            widths.append(("forecast_brier_gain", Decimal(2)/n))
            if benchmark is not None:
                bounds = benchmark.adjusted_return_bounds_bps
                widths.append(("fixed_beta_cash_return", (bounds[1]-bounds[0])/n))
            result.append(_Candidate(
                day, "RESTORE_ORIGINAL_SESSION_EVIDENCE", 0, (),
                ("Sealed original session journal and immutable source artifacts",
                 "Independent outcome and cost signatures under the pinned trust",
                 "Full-session coverage and exact account closeout"),
                tuple(widths), "ONLY_IF_ELIGIBLE_ORIGINALS_ALREADY_EXIST",
                "The complete session denominator is unresolved. Restoring only selected "
                "profitable routes cannot resolve this session's interval.",
            ))
            continue
        source = sources.get(day)
        if source is not None and not source.raw_semantics_recompiled:
            result.append(_Candidate(
                day, "RECOMPILE_RAW_ORIGINALS", 1, (source.normalized_source_sha256,),
                ("Pinned reviewed outcome draft", "Original scoped fee statement",
                 "Original sealed receipt-clock quote journal",
                 "Original independently pinned coverage declaration when declared"),
                (), "ONLY_IF_ELIGIBLE_ORIGINALS_ALREADY_EXIST",
                "Signed normalized content alone does not demonstrate original-source "
                "recompilation. This integrity repair has no claimed numerical gain.",
            ))
        if benchmark is not None:
            low, high = benchmark.net_account_return_bounds_bps
            if low != high:
                result.append(_Candidate(
                    day, "RECONCILE_COMPLETE_ACCOUNT_CLOSEOUT", 2, (),
                    ("Opening and closing account originals", "Complete account activities",
                     "Explicit entry and exit fees including zero fees",
                     "Exact inventory/cash reconciliation and independent signatures"),
                    (("fixed_beta_cash_return", (high-low)/n),),
                    "ONLY_IF_ELIGIBLE_ORIGINALS_ALREADY_EXIST",
                    "The signed account-level return is unresolved. The upper bound assumes "
                    "every required fee, fill, inventory and cash fact is resolved.",
                ))
        missing_quotes: set[str] = set()
        outside_session: set[str] = set()
        quote_widths: list[tuple[str, Decimal]] = []
        day_delays = delay_rows[day]
        for delay in plan.delays:
            rows = [v for v in day_delays if v.delay_seconds == delay]
            missing = [v for v in rows if v.remaining_move_bps is None
                       and v.reason != "OUTSIDE_SESSION"]
            outside_session.update(f"route:{v.call_id}:delay:{delay}" for v in rows
                                   if v.reason == "OUTSIDE_SESSION")
            missing_quotes.update(f"route:{v.call_id}:delay:{delay}" for v in missing)
            if rows and missing:
                quote_widths.append((
                    f"opportunity_delay_{delay}s", 2*plan.clip_bps*len(missing)/len(rows)/n,
                ))
        hours = session_hours(day)
        assert hours is not None
        for row in markouts[day]:
            if row.marked_pnl_usd is not None and row.post_fill_midpoint_move_usd is not None:
                continue
            identity = f"fill:{row.fill_id}:markout:{row.horizon_seconds}"
            if hours[0] <= row.fill_ts_utc < row.fill_ts_utc+timedelta(
                seconds=row.horizon_seconds,
            ) < hours[1]:
                missing_quotes.add(identity)
            else:
                outside_session.add(identity)
        if benchmark is not None and benchmark.benchmark_return_bps is None and plan.benchmark_beta:
            missing_quotes.add(f"benchmark:{plan.benchmark_ticker}:open_close")
            quote_widths.append((
                "fixed_beta_cash_return", 2*plan.clip_bps*abs(plan.benchmark_beta)/n,
            ))
        if missing_quotes:
            result.append(_Candidate(
                day, "LOCATE_CONTEMPORANEOUS_QUOTE_CAPTURE", 2, tuple(sorted(missing_quotes)),
                ("Previously retained independently timestamped quote receipts",
                 "Feed gap/withdrawal events and original observation cutoff"),
                tuple(quote_widths), "HISTORICAL_CAPTURE_ONLY_NO_BACKFILLED_RECEIPT_TIMES",
                "An after-the-fact price download cannot repair missing contemporaneous "
                "receipt clocks. If no eligible capture exists, retain the uncertainty and "
                "improve capture in a new prospective cohort.",
            ))
        if outside_session:
            result.append(_Candidate(
                day, "PLAN_WITHIN_SESSION_HORIZONS", 3, tuple(sorted(outside_session)),
                ("A new prospectively frozen plan with in-session valuation horizons",),
                (), "PROSPECTIVE_ONLY_NO_RETROACTIVE_PLAN_CHANGE",
                "The existing frozen horizon lies outside the eligible session. Additional "
                "quotes cannot make that old target eligible or change its denominator.",
            ))
        day_forecasts = forecasts[day]
        missing_targets = [v for v in day_forecasts
                           if v.probability is not None and v.observed_positive_fill is None]
        if missing_targets:
            result.append(_Candidate(
                day, "COMPLETE_INDEPENDENT_TARGET_LABELS", 2,
                tuple(sorted(v.feature_sha256 for v in missing_targets)),
                ("Independent order/fill outcomes through the original trust horizon",
                 "Original label availability timestamp and separate reviewer signature"),
                (("forecast_brier_gain", Decimal(2)*len(missing_targets)/len(day_forecasts)/n),),
                "ONLY_IF_ELIGIBLE_ORIGINALS_ALREADY_EXIST",
                "These fixed historical forecasts lack target outcomes. Rejected, censored "
                "or unavailable labels must not become invented zero fills.",
            ))
        abstentions = [v for v in day_forecasts if v.probability is None]
        if abstentions:
            result.append(_Candidate(
                day, "PLAN_PROSPECTIVE_FORECAST_COVERAGE", 3,
                tuple(sorted(v.feature_sha256 for v in abstentions)),
                ("Sufficient earlier sessions under a newly frozen prospective plan",
                 "Label availability before each future decision's existing embargo cutoff"),
                (), "PROSPECTIVE_ONLY_NO_RETROACTIVE_HISTORY",
                "A later label or additional session cannot turn an old abstention into a "
                "forecast that was knowable then. Preserve its historical denominator.",
            ))
    return tuple(result)


def _compile(
    report: PaperResearchDiagnostics, plan: DiagnosticPlan,
) -> PaperEvidenceAcquisitionPlan:
    """Internal arithmetic over a just-rebuilt report, never a report-file loader."""
    metrics = _metrics(report)
    by_metric = {v.metric: v for v in metrics}
    candidates = _candidates(report, plan)
    ranked: list[tuple[_Candidate, tuple[RepairPotential, ...]]] = []
    for candidate in candidates:
        potential: list[RepairPotential] = []
        for metric, width in candidate.reductions:
            original = by_metric[metric]
            # Decimal means can differ by the final unit of precision. Capping
            # at current width also makes the stated upper bound unambiguous.
            reduction = min(max(ZERO, width), original.identification_width)
            if reduction:
                potential.append(RepairPotential(
                    metric, original.unit, original.identification_width, reduction,
                    reduction/original.identification_width,
                ))
        ranked.append((candidate, tuple(sorted(potential, key=lambda v: v.metric))))
    ranked.sort(key=lambda item: (
        item[0].stage,
        -max((v.maximum_fraction_of_current_width for v in item[1]), default=ZERO),
        -len(item[1]), item[0].day or date.min, item[0].action, item[0].ids,
    ))
    actions = tuple(EvidenceAction(
        stable_hash(("paper-evidence-action-v1", report.report_sha256, candidate)),
        rank, candidate.day, candidate.action, candidate.stage, candidate.ids,
        candidate.evidence, potential, candidate.scope, candidate.reason,
    ) for rank, (candidate, potential) in enumerate(ranked, 1))
    return PaperEvidenceAcquisitionPlan(
        report.report_sha256, plan.digest, report.cohort_sha256, report.as_of_ts_utc,
        report.planned_sessions, report.elapsed_sessions, metrics, actions,
        stable_hash(("paper-evidence-acquisition-plan-v1", report.report_sha256, metrics, actions)),
    )


def build_paper_evidence_acquisition_plan(
    *, plan_path: Path, expected_plan_sha256: str, cohort_path: Path,
    inputs_path: Path, trust_path: Path, cost_policy_path: Path, as_of: datetime,
    economic_inputs_path: Path | None = None,
    raw_inputs_path: Path | None = None, expected_raw_inputs_sha256: str | None = None,
) -> PaperEvidenceAcquisitionPlan:
    """Reverify original sources before deriving evidence repair priorities."""
    report = build_paper_research_diagnostics(
        plan_path=plan_path, expected_plan_sha256=expected_plan_sha256,
        cohort_path=cohort_path, inputs_path=inputs_path, trust_path=trust_path,
        cost_policy_path=cost_policy_path, as_of=as_of,
        economic_inputs_path=economic_inputs_path,
        raw_inputs_path=raw_inputs_path, expected_raw_inputs_sha256=expected_raw_inputs_sha256,
    )
    plan = load_diagnostic_plan(plan_path, expected_plan_sha256)
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        return _compile(report, plan)
