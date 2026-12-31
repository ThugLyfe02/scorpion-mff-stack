"""Matched model-ablation, calibration, and cofailure diagnostics.

The variants and feature-removal declarations are pinned before evaluation;
the implementation does not inspect model weights or prove causal effects.
Every score is descriptive and research-only. No dynamic model execution.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .institutional_benchmark import (
    SCALE,
    Case,
    Forecast,
    Outcome,
    _json_fraction,
    evaluate,
    validate_plan,
)
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

PLAN = "scorpion.model-audit-plan.v1"
RESULT = "scorpion.model-audit-result.v1"
FINALIZE_INPUT = "scorpion.model-audit-finalize-input.v1"
HISTORY_INPUT = "scorpion.model-audit-history-input.v1"
OPPORTUNITY_INPUT = "scorpion.model-audit-opportunity-input.v1"
MIN_GROUPS = 5
MAX_TASKS = 32


def validate(plan: dict[str, Any]) -> tuple[str, tuple[Case, ...], tuple[str, ...]]:
    _fields(plan, {"schema", "authority", "benchmark", "full_model", "ablations",
                   "minimum_coverage_ppm", "minimum_gain_ppm", "confidence_thresholds_ppm",
                   "maximum_confident_error_ppm", "maximum_calibration_gap_ppm"})
    if (plan["schema"], plan["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("model audit plan scope")
    benchmark = plan["benchmark"]
    cases, models = validate_plan(benchmark)
    full = digest(plan["full_model"])
    if full == benchmark["baseline"] or full not in models:
        raise ValueError("model audit reference")
    ablations = plan["ablations"]
    if not isinstance(ablations, list) or not 1 <= len(ablations) <= len(models)-2:
        raise ValueError("model audit ablation roster")
    variants: set[str] = set()
    components: set[str] = set()
    for row in ablations:
        _fields(row, {"model", "removed_component_sha256", "declared_build_sha256"})
        variant = digest(row["model"])
        component = digest(row["removed_component_sha256"])
        digest(row["declared_build_sha256"])
        if (variant in variants or component in components or variant not in models
                or variant in (full, benchmark["baseline"])):
            raise ValueError("model audit duplicate or foreign variant")
        variants.add(variant)
        components.add(component)
    if ablations != sorted(ablations, key=lambda r: r["model"]):
        raise ValueError("model audit variant order")
    integer(plan["minimum_coverage_ppm"], 1, SCALE)
    integer(plan["minimum_gain_ppm"], 0, SCALE)
    integer(plan["maximum_confident_error_ppm"], 0, SCALE)
    integer(plan["maximum_calibration_gap_ppm"], 0, SCALE)
    thresholds = plan["confidence_thresholds_ppm"]
    if not isinstance(thresholds, list) or not 1 <= len(thresholds) <= 5:
        raise ValueError("confidence threshold roster")
    for threshold in thresholds:
        integer(threshold, SCALE//2+1, SCALE)
    if thresholds != sorted(set(thresholds)):
        raise ValueError("confidence threshold order")
    # All thresholds and identities stay fixed across repeat campaigns.
    scope = {k: v for k, v in plan.items() if k != "benchmark"}
    scope.update(baseline=benchmark["baseline"], models=list(models),
                 target=benchmark["target_definition_sha256"], data_class=benchmark["data_class"],
                 embargo_ns=benchmark["embargo_ns"])
    return stable_hash(scope), cases, models


def _mean(values: list[Fraction]) -> Fraction:
    return sum(values, Fraction())/len(values)


def _error(probability: int, outcome: int) -> int:
    return (probability-outcome*SCALE)**2


def _prob(predicted: dict[tuple[str, str], int | None], case: str, model: str) -> int:
    p = predicted.get((case, model))
    return SCALE//2 if p is None else p


def _groups(cases: tuple[Case, ...], observed: dict[str, int],
            predicted: dict[tuple[str, str], int | None], left: str,
            right: str) -> dict[str, Fraction]:
    data: dict[str, list[int]] = defaultdict(list)
    for c in cases:
        if c.identity in observed:
            y = observed[c.identity]
            data[c.leakage_group].append(
                _error(_prob(predicted, c.identity, left), y)
                - _error(_prob(predicted, c.identity, right), y))
    return {g: Fraction(sum(values), len(values)*SCALE**2) for g, values in data.items()}


def _calibration(cases: tuple[Case, ...], observed: dict[str, int],
                 predicted: dict[tuple[str, str], int | None], model: str,
                 plan: dict[str, Any]) -> dict[str, Any]:
    bins: dict[int, list[tuple[int, int, str]]] = defaultdict(list)
    present = 0
    complete = len(observed) == len(cases)
    accepted: dict[int, list[tuple[bool, str]]] = defaultdict(list)
    for c in cases:
        p = predicted.get((c.identity, model))
        if p is None:
            continue
        present += 1
        if c.identity not in observed:
            continue
        y = observed[c.identity]
        bins[min(4, p*5//SCALE)].append((p, y, c.leakage_group))
        for t in plan["confidence_thresholds_ppm"]:
            if max(p, SCALE-p) >= t:
                accepted[t].append(((p > SCALE//2) != bool(y), c.leakage_group))
    rows = []
    gaps: list[Fraction] = []
    for index in range(5):
        values = bins[index]
        groups = len({g for _, _, g in values})
        gap: Fraction | None = None
        if complete and groups >= MIN_GROUPS:
            gap = abs(Fraction(sum(p-y*SCALE for p, y, _ in values), len(values)*SCALE))
            gaps.append(gap)
        rows.append({"bin": index, "observed_cases": len(values), "groups": groups,
                     "absolute_calibration_gap": _json_fraction(gap)})
    selective = []
    flags = []
    if not complete:
        flags.append("MISSING_LABELS")
    if present*SCALE < len(cases)*plan["minimum_coverage_ppm"]:
        flags.append("COVERAGE_SHORTFALL")
    # Unsupported occupied probability bins cannot be quietly dropped.
    if any(row["observed_cases"] and row["absolute_calibration_gap"] is None for row in rows):
        flags.append("INSUFFICIENT_CALIBRATION_SUPPORT")
    worst_gap = max(gaps) if gaps and complete and all(
        not row["observed_cases"] or row["absolute_calibration_gap"] is not None for row in rows
    ) else None
    if worst_gap is None:
        flags.append("CALIBRATION_NOT_ESTABLISHED")
    elif worst_gap > Fraction(plan["maximum_calibration_gap_ppm"], SCALE):
        flags.append("CALIBRATION_GAP")
    for t in plan["confidence_thresholds_ppm"]:
        values2 = accepted[t]
        distinct = len({g for _, g in values2})
        rate = Fraction(sum(error for error, _ in values2), len(values2)) if (
            complete and distinct >= MIN_GROUPS) else None
        selective.append({"threshold_ppm": t, "accepted_observed": len(values2),
                          "accepted_groups": distinct, "coverage_of_all_cases": _json_fraction(
                              Fraction(len(values2), len(cases)) if complete else None),
                          "conditional_error_rate": _json_fraction(rate)})
        if rate is None:
            flags.append(f"CONFIDENCE_SUPPORT_{t}")
        elif rate > Fraction(plan["maximum_confident_error_ppm"], SCALE):
            flags.append(f"CONFIDENT_ERROR_{t}")
    return {"model": model, "forecast_count": present, "missing_or_abstained": len(cases)-present,
            "calibration_bins": rows, "worst_supported_gap": _json_fraction(worst_gap),
            "confidence_curve": selective, "flags": flags}


def resolve(plan: dict[str, Any], evidence: dict[str, Any], as_of_ns: int) -> dict[str, Any]:
    claim, cases, models = validate(plan)
    _fields(evidence, {"forecasts", "outcomes"})
    if (not isinstance(evidence["forecasts"], list) or not isinstance(evidence["outcomes"], list)
            or len(evidence["forecasts"]) > len(cases)*len(models)
            or len(evidence["outcomes"]) > len(cases)):
        raise ValueError("model audit evidence bounds")
    forecasts = tuple(Forecast(**r) for r in evidence["forecasts"])
    outcomes = tuple(Outcome(**r) for r in evidence["outcomes"])
    checked = evaluate(plan["benchmark"], forecasts, outcomes, as_of_ns=as_of_ns)
    predicted = {(f.case, f.model): f.probability_ppm for f in forecasts}
    observed = {o.case: o.value for o in outcomes}
    baseline = plan["benchmark"]["baseline"]
    full = plan["full_model"]
    complete = len(observed) == len(cases) and len({c.leakage_group for c in cases}) >= MIN_GROUPS
    calibration = [_calibration(cases, observed, predicted, model, plan) for model in models]
    flags = [] if complete else ["INCOMPLETE_LABELS_OR_GROUPS"]
    full_calibration = next(row for row in calibration if row["model"] == full)
    if full_calibration["flags"]:
        flags.append("FULL_MODEL_RELIABILITY_REVIEW")
    baseline_calibration = next(row for row in calibration if row["model"] == baseline)
    if baseline_calibration["forecast_count"]*SCALE < len(cases)*plan["minimum_coverage_ppm"]:
        flags.append("BASELINE_COVERAGE_SHORTFALL")
    baseline_gains = {model: _groups(cases, observed, predicted, baseline, model)
                      for model in models if model != baseline}
    gain = _mean(list(baseline_gains[full].values())) if complete else None
    if gain is not None and gain < Fraction(plan["minimum_gain_ppm"], SCALE):
        flags.append("FULL_MODEL_GAIN_SHORTFALL")
    ablations = []
    for declared in plan["ablations"]:
        variant = declared["model"]
        values = list(_groups(cases, observed, predicted, variant, full).values())
        # Positive means full model had lower loss than the declared ablation.
        delta = _mean(values) if complete else None
        paired = sum(predicted.get((c.identity, full)) is not None
                     and predicted.get((c.identity, variant)) is not None for c in cases)
        supported = complete and paired*SCALE >= len(cases)*plan["minimum_coverage_ppm"]
        ablations.append({**declared, "paired_forecast_count": paired,
                          "full_minus_ablated_brier_gain": _json_fraction(delta),
                          "worst_group_gain": _json_fraction(min(values) if complete else None),
                          "groups_favoring_ablated": sum(x < 0 for x in values) if complete else None,
                          "status": "DESCRIPTIVE_COMPARISON" if supported
                          else "INCOMPLETE_COMPARISON",
                          "isolated_feature_removal_verified": False,
                          "causal_effect_verified": False})
        if not supported:
            flags.append("ABLATION_COVERAGE_SHORTFALL")
    topology = []
    contenders = [m for m in models if m != baseline]
    for i, a in enumerate(contenders):
        for b in contenders[i+1:]:
            ga, gb = baseline_gains[a], baseline_gains[b]
            failures_a = {g for g, value in ga.items() if value < 0}
            failures_b = {g for g, value in gb.items() if value < 0}
            union = failures_a | failures_b
            shared = failures_a & failures_b
            topology.append({"models": [a, b], "groups": len(ga),
                             "shared_underperformance_groups": len(shared) if complete else None,
                             "shared_failure_jaccard": _json_fraction(
                                 Fraction(len(shared), len(union)) if complete and union else None),
                             "diversification_verified": False})
    result = {"schema": RESULT, "authority": "RESEARCH_ONLY", "audit_plan_sha256": stable_hash(plan),
              "claim_sha256": claim, "as_of_ns": as_of_ns, "benchmark": checked, "evidence": evidence,
              "full_model_gain": _json_fraction(gain), "reliability": calibration,
              "ablation_comparisons": ablations, "failure_topology": topology, "flags": flags,
              "status": "AUDIT_THRESHOLDS_MET_REVIEW_ONLY" if not flags else "AUDIT_REVIEW_REQUIRED",
              "source_authenticity_verified": False, "statistical_significance_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "certifies_performance": False}
    return {**result, "report_sha256": stable_hash(result)}


def recheck(result: dict[str, Any], plan: dict[str, Any]) -> None:
    recomputed = resolve(plan, result["evidence"], result["as_of_ns"])
    if canonical_json(recomputed) != canonical_json(result):
        raise ValueError("model audit result differs from replay")


def history(claim: str, plans: dict[str, dict[str, Any]], results: dict[str, dict[str, Any]], *,
            head: str, as_of_ns: int) -> dict[str, Any]:
    """Every registered campaign remains visible; two fresh passes after a failure
    may justify re-examination of the exact locked claim, not resurrection.
    """
    digest(claim)
    digest(head)
    integer(as_of_ns, 1, MAX_NS)
    rows = []
    counts: Counter[str] = Counter()
    failed = False
    consecutive = 0
    last_qualification_clock = 0
    for pin, plan in sorted(plans.items(), key=lambda p: (
            p[1]["benchmark"]["declared_freeze_ns"], p[0])):
        if validate(plan)[0] != claim:
            continue
        result = results.get(pin)
        status = "UNRESOLVED" if result is None else result["status"]
        counts[status] += 1
        if result is not None and status == "AUDIT_REVIEW_REQUIRED":
            failed, consecutive = True, 0
            last_qualification_clock = max(last_qualification_clock, result["as_of_ns"])
        elif result is not None and failed and status == "AUDIT_THRESHOLDS_MET_REVIEW_ONLY":
            if plan["benchmark"]["declared_freeze_ns"] > last_qualification_clock:
                consecutive += 1
            else:
                consecutive = 0
            last_qualification_clock = max(last_qualification_clock, result["as_of_ns"])
        elif status == "UNRESOLVED":
            consecutive = 0
        rows.append({"audit_plan_sha256": pin, "status": status,
                     "result_sha256": None if result is None else result["report_sha256"]})
    # An unresolved historical campaign cannot be concealed by later passes.
    eligible = failed and consecutive >= 2 and counts["UNRESOLVED"] == 0
    report = {"schema": "scorpion.model-audit-history.v1", "authority": "RESEARCH_ONLY",
              "claim_sha256": claim, "journal_head": head, "as_of_ns": as_of_ns,
              "registered": len(rows), "dispositions": dict(sorted(counts.items())), "rows": rows,
              "fresh_consecutive_passes_after_failure": consecutive,
              "status": "REEXAMINATION_REVIEW_ONLY" if eligible else "NO_REEXAMINATION_QUALIFICATION",
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "certifies_performance": False}
    return {**report, "report_sha256": stable_hash(report)}


def opportunities(results: dict[str, dict[str, Any]], tasks: list[dict[str, Any]], *,
                  head: str, as_of_ns: int, budget: int) -> dict[str, Any]:
    """Rank declared follow-up costs against measurable unresolved diagnostics.

    Count distinct flags on a finalized audit, not expected financial payoff.
    At most one task per claim is selected, with deterministic greedy packing.
    No authority to spend or to resolve the original campaign retroactively.
    """
    digest(head)
    integer(as_of_ns, 1, MAX_NS)
    integer(budget, 1, 10**15)
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= MAX_TASKS:
        raise ValueError("model audit task roster")
    rows = []
    seen: set[str] = set()
    for task in tasks:
        _fields(task, {"audit_plan_sha256", "declared_cost_microusd"})
        pin = digest(task["audit_plan_sha256"])
        if pin in seen or pin not in results:
            raise ValueError("duplicate or unfinalized audit task")
        seen.add(pin)
        result = results[pin]
        cost = integer(task["declared_cost_microusd"], 1, 10**15)
        flags = sorted(set(result["flags"]))
        if result["as_of_ns"] > as_of_ns:
            raise ValueError("future audit task")
        rows.append((Fraction(len(flags)*10**6, cost), pin, result["claim_sha256"], cost, flags))
    ranked = sorted(rows, key=lambda r: (-r[0], r[1]))
    selected: set[str] = set()
    remaining = budget
    output = []
    for score, pin, claim, cost, flags in ranked:
        state = "NO_UNRESOLVED_FLAG"
        if flags:
            if claim in selected:
                state = "DEFERRED_DUPLICATE_CLAIM"
            elif cost > remaining:
                state = "DEFERRED_DECLARED_BUDGET"
            else:
                selected.add(claim)
                remaining -= cost
                state = "REVIEW_FOLLOWUP_ONLY"
        output.append({"audit_plan_sha256": pin, "claim_sha256": claim,
                       "diagnostic_flags": flags, "declared_cost_microusd": cost,
                       "flags_per_declared_usd": _json_fraction(score), "status": state})
    report = {"schema": "scorpion.model-audit-opportunity-advisory.v1",
              "authority": "RESEARCH_ONLY", "journal_head": head, "as_of_ns": as_of_ns,
              "declared_budget_microusd": budget, "advisory_cost_microusd": budget-remaining,
              "rows": output, "expected_research_value_verified": False,
              "authorizes_spending": False, "authorizes_orders": False,
              "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}
