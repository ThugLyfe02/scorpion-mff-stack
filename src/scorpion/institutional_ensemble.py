"""Frozen ensemble, disagreement and member-outage research qualification.

No weights are learned here. The benchmark is consumed once, and source
authenticity, prospective timing and economic returns remain unverified.
"""
from __future__ import annotations

from collections import defaultdict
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

PLAN = "scorpion.ensemble-plan.v1"
RESULT = "scorpion.ensemble-result.v1"
FINALIZE_INPUT = "scorpion.ensemble-finalize-input.v1"
HISTORY_INPUT = "scorpion.ensemble-history-input.v1"
MAX_AGE = 365*86400*10**9


def validate(plan: dict[str, Any]) -> tuple[str, tuple[Case, ...], tuple[str, ...]]:
    _fields(plan, {"schema", "authority", "benchmark", "members",
                   "max_disagreement_ppm", "minimum_coverage_ppm",
                   "minimum_gain_ppm", "maximum_group_regret_ppm",
                   "maximum_outage_regret_ppm", "maximum_inversion_regret_ppm",
                   "evidence_max_age_ns"})
    if (plan["schema"], plan["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("ensemble scope")
    benchmark = plan["benchmark"]
    cases, models = validate_plan(benchmark)
    members = plan["members"]
    if not isinstance(members, list) or not 2 <= len(members) <= len(models)-1:
        raise ValueError("ensemble member roster")
    ids = []
    total = 0
    for member in members:
        _fields(member, {"model", "weight_ppm", "parent_audit_plan_sha256"})
        ids.append(digest(member["model"]))
        digest(member["parent_audit_plan_sha256"])
        total += integer(member["weight_ppm"], 1, SCALE)
    if ids != sorted(set(ids)) or set(ids) != set(models)-{benchmark["baseline"]} or total != SCALE:
        raise ValueError("ensemble weights or roster")
    integer(plan["max_disagreement_ppm"], 0, SCALE)
    integer(plan["minimum_coverage_ppm"], 1, SCALE)
    for field in ("minimum_gain_ppm", "maximum_group_regret_ppm",
                  "maximum_outage_regret_ppm", "maximum_inversion_regret_ppm"):
        integer(plan[field], 0, SCALE)
    integer(plan["evidence_max_age_ns"], 1, MAX_AGE)
    # Audit references can be refreshed without changing the underlying claim.
    scope = {k: v for k, v in plan.items() if k not in ("benchmark", "members")}
    scope.update(members=[{k: r[k] for k in ("model", "weight_ppm")} for r in members],
                 baseline=benchmark["baseline"], target=benchmark["target_definition_sha256"],
                 data_class=benchmark["data_class"], embargo_ns=benchmark["embargo_ns"])
    return stable_hash(scope), cases, models


def parent_flags(plan: dict[str, Any], audits: dict[str, dict[str, Any]],
                 results: dict[str, dict[str, Any]], *, as_of_ns: int) -> list[str]:
    """Require latest matching parent audits, without treating labels as proof."""
    benchmark = plan["benchmark"]
    flags = []
    for member in plan["members"]:
        model = member["model"]
        parent = member["parent_audit_plan_sha256"]
        matching = [(p["benchmark"]["declared_freeze_ns"], pin) for pin, p in audits.items()
                    if p["full_model"] == model
                    and all(p["benchmark"][k] == benchmark[k] for k in
                            ("baseline", "data_class", "target_definition_sha256"))
                    and p["benchmark"]["declared_freeze_ns"] <= as_of_ns]
        if not matching or parent != max(matching)[1]:
            flags.append(f"PARENT_NOT_LATEST_{model}")
            continue
        result = results.get(parent)
        if (result is None or result["as_of_ns"] > as_of_ns
                or result["status"] != "AUDIT_THRESHOLDS_MET_REVIEW_ONLY"):
            flags.append(f"PARENT_UNQUALIFIED_{model}")
        elif as_of_ns-result["as_of_ns"] > plan["evidence_max_age_ns"]:
            flags.append(f"PARENT_STALE_{model}")
        # A different unresolved audit for the same scope must not be hidden.
        if any(pin not in results or results[pin]["as_of_ns"] > as_of_ns
               for _, pin in matching):
            flags.append(f"PARENT_UNRESOLVED_{model}")
    return flags


def _mean(values: list[Fraction]) -> Fraction:
    return sum(values, Fraction())/len(values)


def _score(cases: tuple[Case, ...], values: dict[str, Fraction],
           outcomes: dict[str, int]) -> dict[str, Fraction]:
    groups: dict[str, list[Fraction]] = defaultdict(list)
    for case in cases:
        groups[case.leakage_group].append((values[case.identity]-outcomes[case.identity])**2)
    return {group: _mean(rows) for group, rows in groups.items()}


def _metrics(candidate: dict[str, Fraction], reference: dict[str, Fraction]) -> dict[str, Any]:
    gains = [reference[g]-candidate[g] for g in sorted(reference)]
    return {"equal_group_brier_gain": _json_fraction(_mean(gains)),
            "worst_group_gain": _json_fraction(min(gains)),
            "groups_worse": sum(v < 0 for v in gains)}


def resolve(plan: dict[str, Any], evidence: dict[str, Any], as_of_ns: int) -> dict[str, Any]:
    claim, cases, models = validate(plan)
    _fields(evidence, {"forecasts", "outcomes"})
    if (not isinstance(evidence["forecasts"], list) or not isinstance(evidence["outcomes"], list)
            or len(evidence["forecasts"]) > len(cases)*len(models)
            or len(evidence["outcomes"]) > len(cases)):
        raise ValueError("ensemble evidence bounds")
    forecasts = tuple(Forecast(**row) for row in evidence["forecasts"])
    outcomes = tuple(Outcome(**row) for row in evidence["outcomes"])
    checked = evaluate(plan["benchmark"], forecasts, outcomes, as_of_ns=as_of_ns)
    observed = {o.case: o.value for o in outcomes}
    predicted = {(f.case, f.model): f.probability_ppm for f in forecasts}
    weights = {r["model"]: r["weight_ppm"] for r in plan["members"]}
    baseline = plan["benchmark"]["baseline"]
    neutral = Fraction(1, 2)
    complete = len(observed) == len(cases) and len({c.leakage_group for c in cases}) >= 5
    combined: dict[str, Fraction] = {}
    reference: dict[str, dict[str, Fraction]] = {m: {} for m in models}
    neutral_outage: dict[str, Fraction] = {}
    inversions: dict[str, dict[str, Fraction]] = {m: {} for m in weights}
    strata: dict[str, list[Case]] = defaultdict(list)
    coverage = {m: 0 for m in models}
    for case in cases:
        key = case.identity
        values = {m: predicted.get((key, m)) for m in models}
        for m, p in values.items():
            reference[m][key] = neutral if p is None else Fraction(p, SCALE)
            coverage[m] += int(p is not None)
        member_values = [reference[m][key] for m in weights]
        spread = (max(member_values)-min(member_values))*SCALE
        if any(values[m] is None for m in weights):
            bucket = "MISSING_MEMBER"
        elif spread > plan["max_disagreement_ppm"]:
            bucket = "DISAGREEMENT"
        else:
            bucket = "ACCEPTED"
        strata[bucket].append(case)
        combined[key] = (sum((reference[m][key]*w for m, w in weights.items()), Fraction())
                         / SCALE if bucket == "ACCEPTED" else neutral)
        # A hard single-member failure produces an abstention, never silent reweighting.
        neutral_outage[key] = neutral
        # Synthetic wrong-way member: flip its probability, then rerun the
        # exact frozen disagreement/abstention rule. No market simulation.
        for m in weights:
            altered = {k: reference[k][key] for k in weights}
            altered[m] = 1-altered[m]
            stress_spread = (max(altered.values())-min(altered.values()))*SCALE
            inversions[m][key] = (
                sum((altered[k]*w for k, w in weights.items()), Fraction())/SCALE
                if bucket != "MISSING_MEMBER" and stress_spread <= plan["max_disagreement_ppm"]
                else neutral)
    flags = [] if complete else ["INCOMPLETE_LABELS_OR_GROUPS"]
    if any(n*SCALE < len(cases)*plan["minimum_coverage_ppm"] for n in coverage.values()):
        flags.append("MEMBER_OR_BASELINE_COVERAGE_SHORTFALL")
    accepted = len(strata["ACCEPTED"])
    if (accepted*SCALE < len(cases)*plan["minimum_coverage_ppm"]
            or len({c.leakage_group for c in strata["ACCEPTED"]}) < 5):
        flags.append("SELECTIVE_COVERAGE_SHORTFALL")
    scores: dict[str, Fraction] = _score(cases, combined, observed) if complete else {}
    comparisons = []
    for m in models:
        metrics = _metrics(scores, _score(cases, reference[m], observed)) if complete else None
        comparisons.append({"reference": m, "metrics": metrics})
        if metrics is not None:
            gain = Fraction(**metrics["equal_group_brier_gain"])
            worst = Fraction(**metrics["worst_group_gain"])
            threshold = Fraction(plan["minimum_gain_ppm"] if m == baseline else 0, SCALE)
            if gain < threshold:
                flags.append(f"REFERENCE_GAIN_SHORTFALL_{m}")
            if worst < -Fraction(plan["maximum_group_regret_ppm"], SCALE):
                flags.append(f"GROUP_REGRET_{m}")
    buckets = []
    for bucket in ("ACCEPTED", "DISAGREEMENT", "MISSING_MEMBER"):
        rows = tuple(strata[bucket])
        support = len({c.leakage_group for c in rows})
        supported = complete and support >= 5
        buckets.append({"bucket": bucket, "cases": len(rows), "groups": support,
                        "equal_group_brier": _json_fraction(
                            _mean(list(_score(rows, combined, observed).values()))
                            if supported else None),
                        "baseline_comparison": _metrics(_score(rows, combined, observed),
                                                        _score(rows, reference[baseline], observed))
                        if supported else None})
    # A full outage is the same fail-closed behavior for every member.
    # Report the resulting loss relative to normal operation, not hypothetical trades.
    outage_metrics = (_metrics(_score(cases, neutral_outage, observed), scores)
                      if complete else None)
    if outage_metrics is not None and Fraction(**outage_metrics["worst_group_gain"]) < -Fraction(
            plan["maximum_outage_regret_ppm"], SCALE):
        flags.append("MEMBER_OUTAGE_REGRET")
    inversion_rows = []
    for m in weights:
        stress = _metrics(_score(cases, inversions[m], observed), scores) if complete else None
        inversion_rows.append({"member": m, "metrics": stress})
        if stress is not None and Fraction(**stress["worst_group_gain"]) < -Fraction(
                plan["maximum_inversion_regret_ppm"], SCALE):
            flags.append(f"MEMBER_INVERSION_REGRET_{m}")
    result = {"schema": RESULT, "authority": "RESEARCH_ONLY", "claim_sha256": claim,
              "ensemble_plan_sha256": stable_hash(plan), "as_of_ns": as_of_ns,
              "benchmark": checked, "evidence": evidence, "coverage": coverage,
              "accepted_cases": accepted, "disagreement_strata": buckets,
              "equal_group_brier": _json_fraction(_mean(list(scores.values())) if complete else None),
              "reference_comparisons": comparisons,
              "single_member_outage": {"members": sorted(weights), "metrics": outage_metrics,
                                       "synthetic": True, "policy": "NEUTRAL_ABSTENTION"},
              "single_member_inversion": {"synthetic": True, "rows": inversion_rows},
              "parents": plan["members"], "flags": flags,
              "status": ("ENSEMBLE_THRESHOLDS_MET_REVIEW_ONLY" if not flags
                         else "ENSEMBLE_REVIEW_REQUIRED"),
              "source_authenticity_verified": False, "statistical_significance_verified": False,
              "economic_value_verified": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}


def recheck(result: dict[str, Any], plan: dict[str, Any]) -> None:
    replayed = resolve(plan, result["evidence"], result["as_of_ns"])
    if canonical_json(replayed) != canonical_json(result):
        raise ValueError("ensemble result differs from replay")


def history(claim: str, plans: dict[str, dict[str, Any]], results: dict[str, dict[str, Any]],
            audits: dict[str, dict[str, Any]], audit_results: dict[str, dict[str, Any]], *,
            head: str, as_of_ns: int) -> dict[str, Any]:
    digest(claim)
    digest(head)
    integer(as_of_ns, 1, MAX_NS)
    rows = []
    current = []
    ordered = sorted(plans.items(), key=lambda p: (p[1]["benchmark"]["declared_freeze_ns"], p[0]))
    for pin, plan in ordered:
        if validate(plan)[0] != claim or plan["benchmark"]["declared_freeze_ns"] > as_of_ns:
            continue
        result = results.get(pin)
        if result is not None and result["as_of_ns"] > as_of_ns:
            result = None
        state = "UNRESOLVED" if result is None else result["status"]
        flags = parent_flags(plan, audits, audit_results, as_of_ns=as_of_ns)
        if result is None:
            flags.append("UNRESOLVED")
        elif as_of_ns-result["as_of_ns"] > plan["evidence_max_age_ns"]:
            flags.append("ENSEMBLE_EVIDENCE_STALE")
        rows.append({"plan_sha256": pin, "result_sha256": result["report_sha256"] if result else None,
                     "status": state, "current_flags": flags})
        current.append(state == "ENSEMBLE_THRESHOLDS_MET_REVIEW_ONLY" and not flags)
    ready = bool(current) and current[-1] and all(r["status"] != "UNRESOLVED" for r in rows)
    report = {"schema": "scorpion.ensemble-history.v1", "authority": "RESEARCH_ONLY",
              "claim_sha256": claim, "journal_head": head, "as_of_ns": as_of_ns,
              "rows": rows, "status": "FRESH_REVIEW_ONLY" if ready else "REVALIDATION_REQUIRED",
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}
