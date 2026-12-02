"""Signed synthetic sources and leakage/adverse-evidence regression tests."""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from test_paper_session_statistics import (
    AS_OF,
    DAYS,
    REGISTERED,
    build_bundle,
    make_cohort,
    put,
)

from scorpion.config import FORWARD_RULES_SHA256
from scorpion.paper_cost_draft import _quote_index
from scorpion.paper_diagnostics_cli import register_diagnostics_parser, run_diagnostics
from scorpion.paper_research_diagnostics import (
    DelayPoint,
    DiagnosticPlan,
    FillCase,
    QuoteBook,
    _mid,
    attribute_horizon,
    build_paper_research_diagnostics,
    chronological_fill_forecasts,
    identify_half_life,
    load_diagnostic_plan,
)
from scorpion.paper_session_statistics import load_verified_paper_cohort
from scorpion.session_calendar import session_hours
from scorpion.session_service import Journal, read_verified_paper_records


def plan_payload(cohort_pin: str) -> dict:
    return {
        "schema": "scorpion.paper-diagnostics-plan.v1", "authority": "RESEARCH_ONLY",
        "cohort_sha256": cohort_pin, "registered_ts_utc": REGISTERED.isoformat(),
        "delay_seconds": [0, 5, 30], "markout_seconds": [1, 5, 30],
        "horizon_seconds": 90, "max_quote_age_ms": 2000,
        "benchmark_ticker": "SPY", "benchmark_beta": "0.5", "embargo_hours": 24,
        "minimum_history_sessions": 5, "baseline_fill_probability": "0.25",
        "clip_bps": "1000",
    }


def quote(ticker: str, moment: datetime, mid: str, identity: str) -> dict:
    return {
        "quote_id": identity, "ticker": ticker, "kind": "QUOTE",
        "event_ts_utc": moment.isoformat(), "received_ts_utc": moment.isoformat(),
        "bid": str(Decimal(mid)-Decimal("0.005")),
        "ask": str(Decimal(mid)+Decimal("0.005")),
    }


def add_quotes(ctx) -> None:
    for bundle in ctx.bundles:
        day = date.fromisoformat(bundle.row["session_date"])
        hours = session_hours(day)
        assert hours is not None
        rows = [quote("SPY", hours[0], "100", "benchmark-open"),
                quote("SPY", hours[1], "100.5", "benchmark-close")]
        if bundle.outcome["orders"]:
            ticker = bundle.outcome["orders"][0]["ticker"]
            start = datetime(day.year, day.month, day.day, 15, 0, 1, tzinfo=UTC)
            for seconds, mid in [(0, "10.045"), (1, "10.05"), (2, "10.08"),
                                 (5, "10.20"), (6, "10.25"), (30, "10.3"),
                                 (31, "10.35"), (90, "10.5")]:
                rows.append(quote(ticker, start+timedelta(seconds=seconds), mid, f"q-{seconds}"))
        payload = {
            "schema": "scorpion.paper-cost-source.v1", "authority": "RESEARCH_ONLY",
            "account_ref": ctx.account, "market_source_id": "fixture-market",
            "journal_sha256": bundle.outcome["journal_sha256"],
            "outcome_export_sha256": hashlib.sha256(
                json.dumps(bundle.outcome, sort_keys=True).encode(),
            ).hexdigest(),
            "observed_through_ts_utc": bundle.outcome["observed_through_ts_utc"],
            "collected_ts_utc": bundle.outcome["reviewed_ts_utc"], "quotes": rows,
        }
        bundle.costs["market_artifact_sha256"] = put(bundle.folder / "market.json", payload)
        ctx.sign(bundle)


def setup(tmp_path: Path, *, full: bool = False, rules: str | None = None):
    ctx = make_cohort(tmp_path) if rules is None else make_cohort(tmp_path, rules=rules)
    if full:
        ctx.bundles.append(build_bundle(ctx, DAYS[-1], mode="empty"))
        ctx.index()
    add_quotes(ctx)
    plan = tmp_path / "diagnostics.json"
    pin = put(plan, plan_payload(ctx.pin))
    kwargs = dict(plan_path=plan, expected_plan_sha256=pin, cohort_path=ctx.cohort,
                  inputs_path=ctx.inputs, trust_path=ctx.trust,
                  cost_policy_path=ctx.cost_policy, as_of=AS_OF)
    return ctx, kwargs


def test_original_signed_sources_full_roster_and_exact_attribution(tmp_path):
    ctx, kwargs = setup(tmp_path, full=True)
    report = build_paper_research_diagnostics(**kwargs)
    assert report.planned_sessions == report.elapsed_sessions == 4
    assert report.signal_decay.half_life_seconds == (5, 30)
    assert report.signal_decay.status == "GRID_BRACKET_ONLY"
    assert report.attribution[0].marked_pnl_usd == Decimal("4.95")
    assert report.attribution[1].marked_pnl_usd == Decimal("3.70")
    assert all(row.conservation_residual_usd == 0 for row in report.attribution)
    assert all(row.other_costs_usd is None for row in report.attribution)
    assert all(row.probability is None for row in report.fill_forecasts)
    assert all(row.benchmark_return_bps == Decimal("50") for row in report.benchmark_sessions)
    assert "economic_sessions_unresolved" in report.blockers
    assert report.no_chase[1].comparable_routes == 1
    assert report.research_yield.candidate_entries == 3
    assert report.research_yield.scored_forecasts == 0
    assert not report.authorizes_orders and not report.authorizes_training
    assert not report.authorizes_promotion
    assert report == build_paper_research_diagnostics(**kwargs)
    assert tuple(v.coverage_available_ts_utc for v in report.source_verification) == tuple(
        max(datetime.fromisoformat(v.outcome["reviewed_ts_utc"]),
            datetime.fromisoformat(v.costs["reviewed_ts_utc"])) for v in ctx.bundles
    )


def test_missing_session_preserves_support_and_withholds_half_life(tmp_path):
    _, kwargs = setup(tmp_path)
    result = build_paper_research_diagnostics(**kwargs)
    assert result.session_status[-1][1] == "MISSING_SESSION"
    assert result.signal_decay.half_life_seconds is None
    assert all(point.missing_or_invalid_sessions == 1 for point in result.signal_decay.curve)
    assert "full_session_denominator_unverified" in result.blockers
    assert result.research_yield.equal_session_brier_improvement_bounds[0] < 0
    assert result.research_yield.equal_session_brier_improvement_bounds[1] > 0


def test_attribution_target_is_cost_horizon_when_diagnostic_horizon_differs(tmp_path):
    ctx, kwargs = setup(tmp_path)
    payload = plan_payload(ctx.pin)
    payload["horizon_seconds"] = 60
    kwargs["expected_plan_sha256"] = put(kwargs["plan_path"], payload)
    report = build_paper_research_diagnostics(**kwargs)
    expected = datetime.fromisoformat(ctx.bundles[0].costs["marks"][0]["target_ts_utc"])
    assert report.attribution[0].horizon_ts_utc == expected
    assert expected == datetime(2026, 11, 23, 15, 1, 31, tzinfo=UTC)
    assert report.attribution[0].marked_pnl_usd == Decimal("4.95")
    assert report.attribution[0].other_costs_usd is None


def test_v3_schema_alone_does_not_claim_raw_recompilation(tmp_path):
    ctx, kwargs = setup(tmp_path)
    for bundle in ctx.bundles:
        path = bundle.folder / "market.json"
        payload = json.loads(path.read_text())
        payload["schema"] = "scorpion.paper-cost-source.v3"
        payload["normalization"] = {"fee_format": "scorpion.order-fees.csv.v1",
                                    "quote_format": "scorpion.databento-receipt-journal.v1"}
        bundle.costs["market_artifact_sha256"] = put(path, payload)
        ctx.sign(bundle)
    report = build_paper_research_diagnostics(**kwargs)
    assert all(v.source_schema == "scorpion.paper-cost-source.v3"
               for v in report.source_verification)
    assert not any(v.raw_semantics_recompiled for v in report.source_verification)
    assert "raw_source_semantics_not_recompiled" in report.blockers


def test_raw_index_requires_independent_pin_and_exact_session_roster(tmp_path):
    _, kwargs = setup(tmp_path)
    raw = tmp_path / "raw-index.json"
    payload = {"schema": "scorpion.paper-diagnostic-raw-inputs.v1", "sessions": []}
    pin = put(raw, payload)
    with pytest.raises(ValueError, match="required together"):
        build_paper_research_diagnostics(**kwargs, raw_inputs_path=raw)
    with pytest.raises(ValueError, match="pin mismatch"):
        build_paper_research_diagnostics(**kwargs, raw_inputs_path=raw,
                                         expected_raw_inputs_sha256="0"*64)
    result = build_paper_research_diagnostics(**kwargs, raw_inputs_path=raw,
                                             expected_raw_inputs_sha256=pin)
    assert result.raw_inputs_sha256 == pin
    assert not any(v.raw_semantics_recompiled for v in result.source_verification)


def test_signed_empty_cash_session_gets_fixed_benchmark_adjustment(tmp_path):
    ctx, kwargs = setup(tmp_path, rules=FORWARD_RULES_SHA256)
    bundle = ctx.bundles[2]
    _, records = read_verified_paper_records(Path(bundle.row["journal"]))
    path = bundle.folder / "empty-capture.jsonl"
    journal = Journal(path)
    for original in records:
        row = {k: v for k, v in original.items() if k != "seq"}
        if row["kind"] == "session_start":
            row.update(market_capture_enabled=True, market_dataset="XNAS.ITCH", market_schema="mbp-1")
        journal.submit(row)
    journal.close()
    bundle.row["journal"] = str(path)
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    bundle.outcome["journal_sha256"] = bundle.costs["journal_sha256"] = pin
    ctx.index()
    add_quotes(ctx)
    day = DAYS[2]
    hours = session_hours(day)
    assert hours is not None
    artifact = bundle.folder / "account-archive.json"
    source_pin = put(artifact, {"synthetic_account_archive": day.isoformat()})
    export = bundle.folder / "economic.json"
    payload = {
        "schema": "scorpion.paper-round-trip.v1", "authority": "PAPER_ONLY",
        "source_id": "fixture-venue", "account_ref": ctx.account,
        "trust_sha256": ctx.trust_hash, "journal_sha256": bundle.outcome["journal_sha256"],
        "outcome_export_sha256": bundle.costs["outcome_export_sha256"],
        "source_artifact_sha256": source_pin, "session_date": day.isoformat(),
        "opening_ts_utc": hours[0].isoformat(), "closing_ts_utc": hours[1].isoformat(),
        "observed_through_ts_utc": bundle.outcome["observed_through_ts_utc"],
        "collected_ts_utc": bundle.outcome["collected_ts_utc"],
        "reviewed_ts_utc": bundle.outcome["reviewed_ts_utc"],
        "complete_account_activity": True, "no_nontrade_cash_movements": True,
        "opening_cash_usd": "1000", "closing_cash_usd": "1000",
        "opening_positions": [], "closing_positions": [],
        "suppressed_chase_feature_ids": [], "exit_orders": [], "fees": [],
    }
    put(export, payload)
    raw = export.read_bytes()
    collector, reviewer = bundle.folder / "economic-c.sig", bundle.folder / "economic-r.sig"
    collector.write_text(ctx.collector.sign(b"scorpion.paper-round-trip.v1:collector\0"+raw).hex())
    reviewer.write_text(ctx.reviewer.sign(b"scorpion.paper-round-trip.v1:reviewer\0"+raw).hex())
    index = tmp_path / "economic-inputs.json"
    put(index, {"schema": "scorpion.paper-economic-inputs.v1", "sessions": [{
        "session_date": day.isoformat(), "export": str(export), "artifact": str(artifact),
        "collector_signature": str(collector), "reviewer_signature": str(reviewer),
    }]})
    report = build_paper_research_diagnostics(**kwargs, economic_inputs_path=index)
    row = report.benchmark_sessions[2]
    assert row.status == "FIXED_BETA_ADJUSTED_CASH_RETURN"
    assert row.net_account_return_bounds_bps == (0, 0)
    assert row.adjusted_return_bounds_bps == (Decimal(-25), Decimal(-25))
    # Removing only benchmark marks cannot erase independently known cash.
    market = bundle.folder / "market.json"
    source = json.loads(market.read_bytes())
    source["quotes"] = []
    bundle.costs["market_artifact_sha256"] = put(market, source)
    ctx.sign(bundle)
    report = build_paper_research_diagnostics(**kwargs, economic_inputs_path=index)
    row = report.benchmark_sessions[2]
    assert row.net_account_return_bounds_bps == (0, 0)
    assert row.adjusted_return_bounds_bps == (Decimal(-500), Decimal(500))
    payload = plan_payload(ctx.pin)
    payload["benchmark_beta"] = "0"
    kwargs["expected_plan_sha256"] = put(kwargs["plan_path"], payload)
    report = build_paper_research_diagnostics(**kwargs, economic_inputs_path=index)
    assert report.benchmark_sessions[2].adjusted_return_bounds_bps == (0, 0)
    assert report.benchmark_sessions[2].status == "FIXED_ZERO_BETA_CASH_RETURN"
    assert "benchmark_marks_unavailable" not in report.blockers


def test_tampered_raw_market_artifact_cannot_enter_quote_path(tmp_path):
    ctx, kwargs = setup(tmp_path)
    (ctx.bundles[0].folder / "market.json").write_text('{"tampered":true}')
    result = build_paper_research_diagnostics(**kwargs)
    assert result.session_status[0][1] == "INVALID_SESSION"
    assert all(row.session_date != DAYS[0] for row in result.signal_decay.rows)
    assert "missing_or_invalid_session_evidence" in result.blockers


def test_later_receipt_and_withdrawal_are_not_causal_marks(tmp_path):
    ctx, kwargs = setup(tmp_path)
    bundle = ctx.bundles[0]
    path = bundle.folder / "market.json"
    payload = json.loads(path.read_text())
    for row in payload["quotes"]:
        if row["quote_id"] == "q-90":
            received = datetime.fromisoformat(row["received_ts_utc"])+timedelta(seconds=1)
            row["received_ts_utc"] = received.isoformat()
        if row["quote_id"] == "q-5":
            row.update(kind="WITHDRAWAL", bid=None, ask=None)
    bundle.costs["market_artifact_sha256"] = put(path, payload)
    ctx.sign(bundle)
    result = build_paper_research_diagnostics(**kwargs)
    relevant = [v for v in result.signal_decay.rows if v.session_date == DAYS[0]]
    assert all(v.remaining_move_bps is None for v in relevant)
    assert next(v for v in relevant if v.delay_seconds == 5).delayed_midpoint is None


def test_observation_cutoff_cannot_be_extended_by_fresh_last_quote():
    moment = datetime(2026, 11, 23, 15, tzinfo=UTC)
    index = _quote_index([quote("AAA", moment, "10", "a")], through=moment)
    book = QuoteBook(index, moment)
    assert _mid(book, "AAA", moment, 2000) == 10
    assert _mid(book, "AAA", moment+timedelta(seconds=1), 2000) is None


def test_adverse_selection_and_negative_markout_are_retained(tmp_path):
    ctx, kwargs = setup(tmp_path)
    bundle = ctx.bundles[0]
    path = bundle.folder / "market.json"
    payload = json.loads(path.read_text())
    for row in payload["quotes"]:
        if row["quote_id"] == "q-2":
            row.update(bid="9.49", ask="9.51")
    bundle.costs["market_artifact_sha256"] = put(path, payload)
    ctx.sign(bundle)
    result = build_paper_research_diagnostics(**kwargs)
    row = next(v for v in result.fill_markouts if v.session_date == DAYS[0]
               and v.horizon_seconds == 1)
    assert row.marked_pnl_usd == Decimal("-4.8")
    assert row.post_fill_midpoint_move_usd == Decimal("-5.50")
    assert row.adverse_selection_cost_usd == Decimal("5.50")


def test_attribution_detects_nonconservation_even_for_valid_numeric_objects(tmp_path):
    ctx, _ = setup(tmp_path)
    cohort = load_verified_paper_cohort(
        cohort_path=ctx.cohort, expected_cohort_sha256=ctx.pin, inputs_path=ctx.inputs,
        trust_path=ctx.trust, cost_policy_path=ctx.cost_policy, as_of=AS_OF,
    )
    route = cohort.costs[0][1].routes[0]
    with pytest.raises(ValueError, match="conservation"):
        attribute_horizon(DAYS[0], replace(route, within_leg_slippage_usd=Decimal("99")))


def forecast_fixture():
    sessions = tuple(date(2026, 11, d) for d in range(2, 24)
                     if session_hours(date(2026, 11, d)) is not None)
    cases = tuple(FillCase(
        day, hashlib.sha256(str(day).encode()).hexdigest(), "INITIAL",
        datetime(day.year, day.month, day.day, 15, tzinfo=UTC),
        datetime(day.year, day.month, day.day, 22, tzinfo=UTC),
        i != len(sessions)-1,
    ) for i, day in enumerate(sessions))
    plan = DiagnosticPlan(
        "a"*64, "b"*64, REGISTERED, (0, 5), (1,), 90, 2000, "SPY", Decimal("0.5"),
        24, 5, Decimal("0.25"), Decimal(1000),
    )
    return sessions, cases, plan


def test_fill_forecasts_exclude_future_target_and_same_session_labels():
    sessions, cases, plan = forecast_fixture()
    kwargs = dict(sessions=sessions, covered_sessions=frozenset(sessions), plan=plan,
                  coverage_available={v.session_date: v.available for v in cases})
    result = chronological_fill_forecasts(cases, **kwargs)
    altered = chronological_fill_forecasts(cases[:-1]+(replace(cases[-1], positive_fill=True),),
                                          **kwargs)
    assert result[-1].probability == altered[-1].probability
    assert result[-1].history_sessions >= 5
    assert result[-1].brier_improvement < 0
    assert result[0].status == "INSUFFICIENT_PRIOR_SESSIONS"
    assert result[0].probability is None


def test_late_rejected_and_missing_history_cannot_become_zero_fill():
    sessions, cases, plan = forecast_fixture()
    kwargs = dict(sessions=sessions, covered_sessions=frozenset(sessions), plan=plan,
                  coverage_available={v.session_date: v.available for v in cases})
    late = cases[:1]+(replace(cases[1], available=cases[-1].decision),)+cases[2:]
    result = chronological_fill_forecasts(late, **kwargs)[-1]
    assert result.probability is None and result.history_unknown_sessions == 1
    unknown = cases[:1]+(replace(cases[1], positive_fill=None),)+cases[2:]
    assert chronological_fill_forecasts(unknown, **kwargs)[-1].probability is None
    kwargs["covered_sessions"] = frozenset(sessions[1:])
    assert chronological_fill_forecasts(cases, **kwargs)[-1].probability is None


def test_late_reviewed_empty_session_cannot_leak_into_historical_forecast():
    sessions, cases, plan = forecast_fixture()
    empty_day = sessions[1]
    nonempty_cases = tuple(v for v in cases if v.session_date != empty_day)
    available = {v.session_date: v.available for v in cases}
    kwargs = dict(sessions=sessions, covered_sessions=frozenset(sessions), plan=plan,
                  coverage_available=available)
    baseline = chronological_fill_forecasts(nonempty_cases, **kwargs)[-1]
    assert baseline.probability is not None and baseline.history_unknown_sessions == 0
    available[empty_day] = cases[-1].decision
    late = chronological_fill_forecasts(nonempty_cases, **kwargs)[-1]
    assert late.probability is None and late.history_unknown_sessions == 1
    assert late.status == "ABSTAIN_UNRESOLVED_HISTORY"
    assert late.probability_interval[0] < late.probability_interval[1]
    del available[empty_day]
    missing = chronological_fill_forecasts(nonempty_cases, **kwargs)[-1]
    assert missing.probability_interval == late.probability_interval


def test_late_reviewed_coverage_with_known_labels_also_remains_unknown():
    sessions, cases, plan = forecast_fixture()
    available = {v.session_date: v.available for v in cases}
    available[sessions[0]] = cases[-1].decision
    result = chronological_fill_forecasts(
        cases, sessions=sessions, covered_sessions=frozenset(sessions), plan=plan,
        coverage_available=available,
    )[-1]
    assert result.history_unknown_sessions == 1 and result.probability is None
    with pytest.raises(ValueError, match="coverage identity or chronology"):
        chronological_fill_forecasts(
            cases, sessions=sessions, covered_sessions=frozenset(sessions), plan=plan,
            coverage_available={sessions[0]: datetime(2026, 11, 2, 22)},
        )


def test_duplicate_feature_and_half_life_ambiguity_rejected():
    sessions, cases, plan = forecast_fixture()
    with pytest.raises(ValueError, match="duplicate"):
        chronological_fill_forecasts(cases+(cases[0],), sessions=sessions,
                                     covered_sessions=frozenset(sessions), plan=plan,
                                     coverage_available={v.session_date: v.available for v in cases})
    points = (DelayPoint(0, 10, 0, (Decimal(10), Decimal(10))),
              DelayPoint(5, 9, 1, (Decimal(4), Decimal(8))),
              DelayPoint(30, 10, 0, (Decimal(1), Decimal(1))))
    assert identify_half_life(points) == (None, "CROSSING_OBSCURED_BY_MISSINGNESS")


@pytest.mark.parametrize("field,value", [
    ("benchmark_beta", "NaN"), ("benchmark_beta", "Infinity"),
    ("delay_seconds", [0, 5, 5]), ("embargo_hours", 0),
    ("minimum_history_sessions", 1), ("max_quote_age_ms", 3001),
])
def test_plan_invalid_numbers_and_weakening_are_refused(tmp_path, field, value):
    path = tmp_path / "plan.json"
    payload = plan_payload("a"*64)
    payload[field] = value
    pin = put(path, payload)
    with pytest.raises(ValueError):
        load_diagnostic_plan(path, pin)


def test_posthoc_plan_registration_refuses_and_cli_diagnostic_nonzero(tmp_path, capsys):
    ctx, kwargs = setup(tmp_path)
    parser = argparse.ArgumentParser()
    register_diagnostics_parser(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args([
        "paper-research-diagnostics", "--plan", str(kwargs["plan_path"]),
        "--plan-sha256", kwargs["expected_plan_sha256"], "--cohort", str(ctx.cohort),
        "--inputs", str(ctx.inputs), "--trust", str(ctx.trust),
        "--cost-policy", str(ctx.cost_policy), "--as-of", AS_OF.isoformat(),
    ])
    assert run_diagnostics(args) == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["authority"] == "RESEARCH_ONLY" and not parsed["authorizes_orders"]
    payload = plan_payload(ctx.pin)
    payload["registered_ts_utc"] = AS_OF.isoformat()
    kwargs["expected_plan_sha256"] = put(kwargs["plan_path"], payload)
    with pytest.raises(ValueError, match="frozen before"):
        build_paper_research_diagnostics(**kwargs)


@pytest.mark.parametrize("future", [False, True])
def test_diagnostic_cutoff_must_be_aware_and_not_future(tmp_path, future):
    _, kwargs = setup(tmp_path)
    kwargs["as_of"] = datetime.now(UTC)+timedelta(days=1) if future else AS_OF.replace(tzinfo=None)
    with pytest.raises(ValueError, match="cutoff must be aware and not in the future"):
        build_paper_research_diagnostics(**kwargs)
