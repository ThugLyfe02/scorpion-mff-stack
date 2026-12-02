"""Evidence repair arithmetic and original-source integration, never real accounts."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from dataclasses import replace
from decimal import Decimal, localcontext

import pytest
from test_paper_evidence_automation import campaign as campaign
from test_paper_evidence_automation import normalize
from test_paper_research_diagnostics import setup
from test_paper_session_statistics import AS_OF, DAYS, put

from scorpion.paper_diagnostics_cli import register_diagnostics_parser, run_diagnostics
from scorpion.paper_evidence_acquisition import _compile, build_paper_evidence_acquisition_plan
from scorpion.paper_research_diagnostics import (
    _verify_originals,
    build_paper_research_diagnostics,
    load_diagnostic_plan,
)


def test_missing_session_is_first_and_full_denominator_weights_are_exact(tmp_path):
    _, kwargs = setup(tmp_path)
    result = build_paper_evidence_acquisition_plan(**kwargs)
    assert result == build_paper_evidence_acquisition_plan(**kwargs)
    assert result.elapsed_sessions == result.planned_sessions == 4
    action = result.actions[0]
    assert action.action == "RESTORE_ORIGINAL_SESSION_EVIDENCE"
    assert action.session_date == DAYS[-1] and action.rank == 1 and action.stage == 0
    widths = {v.metric: v for v in action.potential}
    assert widths["opportunity_delay_0s"].maximum_conditional_width_reduction == pytest.approx(
        Decimal(500), abs=Decimal("1e-45"), rel=Decimal(0),
    )
    assert widths["opportunity_delay_0s"].maximum_fraction_of_current_width == 1
    assert widths["forecast_brier_gain"].maximum_conditional_width_reduction == Decimal("0.5")
    assert action.guaranteed_width_reduction == 0
    assert result.actions_are_not_additive and result.different_metrics_are_not_summed
    assert not result.authorizes_orders and not result.authorizes_training
    assert not result.authorizes_promotion
    assert {v.elapsed_session_denominator for v in result.metrics} == {4}
    assert len({v.action_id for v in result.actions}) == len(result.actions)


def test_covered_empty_is_not_mistaken_for_missing_or_new_forecasts(tmp_path):
    _, kwargs = setup(tmp_path, full=True)
    result = build_paper_evidence_acquisition_plan(**kwargs)
    assert not any(v.action == "RESTORE_ORIGINAL_SESSION_EVIDENCE" for v in result.actions)
    decay = [v for v in result.metrics if v.metric.startswith("opportunity_delay_")]
    assert all(v.identification_width == 0 for v in decay)
    forecasts = [v for v in result.actions if v.action == "PLAN_PROSPECTIVE_FORECAST_COVERAGE"]
    assert {v.session_date for v in forecasts} == set(DAYS[:2])
    assert all(not v.potential for v in forecasts)
    assert all(v.historical_resolution_scope == "PROSPECTIVE_ONLY_NO_RETROACTIVE_HISTORY"
               for v in forecasts)


def test_missing_quote_gets_conditional_width_without_backfilling_receipt_time(tmp_path):
    ctx, kwargs = setup(tmp_path, full=True)
    bundle = ctx.bundles[0]
    path = bundle.folder / "market.json"
    source = json.loads(path.read_bytes())
    for row in source["quotes"]:
        if row["quote_id"] == "q-5":
            row.update(kind="WITHDRAWAL", bid=None, ask=None)
    bundle.costs["market_artifact_sha256"] = put(path, source)
    ctx.sign(bundle)
    result = build_paper_evidence_acquisition_plan(**kwargs)
    action = next(v for v in result.actions if v.action == "LOCATE_CONTEMPORANEOUS_QUOTE_CAPTURE")
    assert action.session_date == DAYS[0]
    potential = next(v for v in action.potential if v.metric == "opportunity_delay_5s")
    assert potential.maximum_conditional_width_reduction == pytest.approx(
        Decimal(500), abs=Decimal("1e-45"), rel=Decimal(0),
    )
    assert potential.current_identification_width == pytest.approx(
        Decimal(500), abs=Decimal("1e-45"), rel=Decimal(0),
    )
    assert action.historical_resolution_scope == "HISTORICAL_CAPTURE_ONLY_NO_BACKFILLED_RECEIPT_TIMES"
    assert "after-the-fact" in action.reason


def test_missing_targets_and_warmup_have_different_historical_repair_claims(tmp_path):
    _, kwargs = setup(tmp_path, full=True)
    report = build_paper_research_diagnostics(**kwargs)
    plan = load_diagnostic_plan(kwargs["plan_path"], kwargs["expected_plan_sha256"])
    first = report.fill_forecasts[0]
    # Unit arithmetic exercises an actually issued point forecast with no label;
    # the public builder never takes this synthetic report as an input file.
    target_missing = replace(first, probability=Decimal("0.3"), observed_positive_fill=None,
                             brier_improvement=None, status="RECONSTRUCTED_POINT_IN_TIME")
    altered = replace(report, fill_forecasts=(target_missing,)+report.fill_forecasts[1:])
    with localcontext() as ctx:
        ctx.prec = 50
        result = _compile(altered, plan)
    action = next(v for v in result.actions if v.action == "COMPLETE_INDEPENDENT_TARGET_LABELS")
    assert action.potential[0].maximum_conditional_width_reduction == Decimal("0.5")
    assert action.affected_observation_ids == (first.feature_sha256,)
    assert action.historical_resolution_scope == "ONLY_IF_ELIGIBLE_ORIGINALS_ALREADY_EXIST"
    assert all(not v.potential for v in result.actions
               if v.action == "PLAN_PROSPECTIVE_FORECAST_COVERAGE")


def test_source_tampering_creates_integrity_repair_not_optimistic_metrics(tmp_path):
    ctx, kwargs = setup(tmp_path, full=True)
    baseline = build_paper_evidence_acquisition_plan(**kwargs)
    (ctx.bundles[0].folder / "market.json").write_text('{"claimed_profit":1000000}')
    result = build_paper_evidence_acquisition_plan(**kwargs)
    assert result.actions[0].action == "RESTORE_ORIGINAL_SESSION_EVIDENCE"
    assert result.actions[0].session_date == DAYS[0]
    assert result.diagnostic_report_sha256 != baseline.diagnostic_report_sha256
    assert result.report_sha256 != baseline.report_sha256
    assert result.metrics[0].identification_width > baseline.metrics[0].identification_width


def test_raw_provenance_repairs_have_no_invented_numeric_benefit(tmp_path):
    _, kwargs = setup(tmp_path, full=True)
    report = build_paper_evidence_acquisition_plan(**kwargs)
    raw = [v for v in report.actions if v.action == "RECOMPILE_RAW_ORIGINALS"]
    assert len(raw) == 4
    assert all(not v.potential and v.guaranteed_width_reduction == 0 for v in raw)
    assert all(v.stage == 1 for v in raw)


def test_ineligible_horizons_get_prospective_action_without_historical_gain(tmp_path):
    _, kwargs = setup(tmp_path, full=True)
    report = build_paper_research_diagnostics(**kwargs)
    plan = load_diagnostic_plan(kwargs["plan_path"], kwargs["expected_plan_sha256"])
    rows = tuple(replace(v, remaining_move_bps=None, reason="OUTSIDE_SESSION")
                 if v.session_date == DAYS[0] else v for v in report.signal_decay.rows)
    altered = replace(report, signal_decay=replace(report.signal_decay, rows=rows))
    result = _compile(altered, plan)
    action = next(v for v in result.actions if v.action == "PLAN_WITHIN_SESSION_HORIZONS")
    assert action.session_date == DAYS[0] and not action.potential
    assert action.historical_resolution_scope == "PROSPECTIVE_ONLY_NO_RETROACTIVE_PLAN_CHANGE"
    assert not any(v.action == "LOCATE_CONTEMPORANEOUS_QUOTE_CAPTURE" for v in result.actions)


def test_cli_builds_plan_from_original_files_and_does_not_accept_report_json(tmp_path, capsys):
    ctx, kwargs = setup(tmp_path)
    parser = argparse.ArgumentParser()
    register_diagnostics_parser(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args([
        "paper-evidence-acquisition-plan", "--plan", str(kwargs["plan_path"]),
        "--plan-sha256", kwargs["expected_plan_sha256"], "--cohort", str(ctx.cohort),
        "--inputs", str(ctx.inputs), "--trust", str(ctx.trust),
        "--cost-policy", str(ctx.cost_policy), "--as-of", AS_OF.isoformat(),
    ])
    assert run_diagnostics(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["authority"] == "RESEARCH_REVIEW_ONLY"
    assert output["actions"][0]["action"] == "RESTORE_ORIGINAL_SESSION_EVIDENCE"
    assert not output["authorizes_orders"]
    ctx.inputs.write_text(json.dumps(output))
    assert run_diagnostics(args) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_actual_v3_originals_are_recompiled_and_coverage_tampering_refuses(campaign):
    c = campaign
    normalized, kwargs = normalize(c, coverage=True)
    original = {"outcome_draft": c.inputs.outcome_draft,
                "outcome_draft_sha256": c.inputs.outcome_draft_pin,
                "fee_source": kwargs["fee_source"], "quote_source": kwargs["quote_source"],
                "coverage_source": kwargs["coverage_source"]}
    args = (json.loads(normalized.read_bytes()), c.inputs.admission, original,
            kwargs["cost_policy"], kwargs["cost_policy_pin"])
    full, rows, scope = _verify_originals(*args)
    assert full and rows and scope == "SCOPED_RAW_ORIGINALS_AND_DECLARED_COVERAGE_RECOMPILED"
    kwargs["coverage_source"].write_text('{"no_feed_gaps":true}')
    with pytest.raises(ValueError):
        _verify_originals(*args)


def test_legacy_v2_row_reproduction_retains_weaker_proof_scope(campaign):
    c = campaign
    normalized, kwargs = normalize(c)
    data = json.loads(normalized.read_bytes())
    data["schema"] = "scorpion.paper-cost-source.v2"
    data.pop("normalization")
    fee_path, quote_path = c.tmp / "legacy-fees.csv", c.tmp / "legacy-quotes.csv"
    for path, fields, rows in (
        (fee_path, ("venue_order_id", "fees_usd", "rebates_usd"), data["fees"]),
        (quote_path, ("quote_id", "ticker", "event_ts_utc", "received_ts_utc", "kind", "bid", "ask"),
         data["quotes"]),
    ):
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    data["fee_source_sha256"] = hashlib.sha256(fee_path.read_bytes()).hexdigest()
    data["quote_source_sha256"] = hashlib.sha256(quote_path.read_bytes()).hexdigest()
    original = {"outcome_draft": c.inputs.outcome_draft,
                "outcome_draft_sha256": c.inputs.outcome_draft_pin,
                "fee_source": fee_path, "quote_source": quote_path}
    args = (data, c.inputs.admission, original, kwargs["cost_policy"], kwargs["cost_policy_pin"])
    assert _verify_originals(*args) == (
        False, True, "RAW_CSV_ROWS_RECOMPILED_COVERAGE_ATTESTATION_ONLY",
    )
    data["fees"][0]["fees_usd"] = "999"
    with pytest.raises(ValueError, match="CSV rows differ"):
        _verify_originals(*args)
