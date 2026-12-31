"""Private fragility atlas and conservative research allocation advisory.

Only a verified institutional journal snapshot supplies history. Greedy ordering
is a diagnostic heuristic, not an optimal allocation or causal estimate.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from typing import Any

from . import institutional_learning_rules as lr
from . import institutional_research_portfolio as rp
from .execution_meta_labels import _fields
from .institutional_asset_journal import Registry
from .institutional_benchmark import SCALE, _json_fraction, validate_plan
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

MAX_PROPOSALS = 32
INPUT = "scorpion.research-allocation-input.v1"
REPORT = "scorpion.research-allocation-advisory.v1"


def _group_gains(plan: dict[str, Any], result: dict[str, Any]) -> list[Fraction] | None:
    """Recompute group-level losses including frozen neutral forecasts."""
    lr.recheck(result, plan)
    cases, _ = validate_plan(plan["benchmark_plan"])
    evidence = result["evidence"]
    outcomes = {o["case"]: o["value"] for o in evidence["outcomes"]}
    if len(outcomes) != len(cases):
        return None
    forecasts = {(f["case"], f["model"]): f["probability_ppm"]
                 for f in evidence["forecasts"]}
    baseline = plan["benchmark_plan"]["baseline"]
    candidate = plan["candidate"]
    gains: dict[str, list[int]] = defaultdict(list)
    for case in cases:
        y = outcomes[case.identity]*SCALE
        base = forecasts.get((case.identity, baseline))
        cand = forecasts.get((case.identity, candidate))
        b = SCALE//2 if base is None else base
        c = SCALE//2 if cand is None else cand
        gains[case.leakage_group].append((b-y)**2-(c-y)**2)
    return [Fraction(sum(values), len(values)*SCALE**2)
            for _, values in sorted(gains.items())]


def _history(registry: Registry, proposed: dict[str, Any], maximum: int) -> tuple[
    dict[str, Any], Fraction | None
]:
    claim, _ = lr.validate_learning_plan(proposed)
    entries = [(pin, plan) for pin, plan in registry.learning_plans.items()
               if lr.validate_learning_plan(plan)[0] == claim]
    entries.sort(key=lambda item: item[1]["benchmark_plan"]["declared_freeze_ns"])
    flags: set[str] = set()
    if len(entries) < rp.MIN_REPLICATIONS:
        flags.add("INSUFFICIENT_COHORTS")
    counts: Counter[str] = Counter()
    groups: set[str] = set()
    cohort_gains: list[Fraction] = []
    group_gains: list[Fraction] = []
    costs: list[int] = []
    total_cost = 0
    for pin, plan in entries:
        if rp.scope(plan) != rp.scope(proposed):
            flags.add("SCOPE_DRIFT")
        cases, _ = validate_plan(plan["benchmark_plan"])
        current = {c.leakage_group for c in cases}
        if current & groups:
            flags.add("GROUP_REUSE")
        groups.update(current)
        result = registry.learning_results.get(pin)
        charge = registry.portfolio.settlements.get(pin)
        if pin not in registry.portfolio.reservations:
            flags.add("UNBUDGETED_HISTORY")
        if charge is None:
            flags.add("UNSETTLED_HISTORY")
        else:
            cost = charge["receipt"]["cost_microusd"]
            total_cost += cost
            costs.append(cost)
            if cost <= 0:
                flags.add("ZERO_DECLARED_COST")
        disposition = "UNRESOLVED" if result is None else result["disposition"]
        counts[disposition] += 1
        if disposition != "THRESHOLD_MET_REVIEW_ONLY":
            flags.add("NONPASSING_HISTORY")
        if result is None:
            continue
        deltas = _group_gains(plan, result)
        if deltas is None:
            flags.add("MISSING_LABELS")
            continue
        cohort_gains.append(sum(deltas, Fraction())/len(deltas))
        group_gains.extend(deltas)
        if result["disposition"] == "COVERAGE_SHORTFALL":
            flags.add("COVERAGE_SHORTFALL")
    complete = bool(entries) and len(cohort_gains) == len(entries)
    min_cohort = min(cohort_gains) if complete else None
    min_group = min(group_gains) if complete else None
    if min_cohort is not None and min_cohort <= 0:
        flags.add("NONPOSITIVE_WORST_COHORT")
    if min_group is not None and min_group <= 0:
        flags.add("NONPOSITIVE_WORST_GROUP")
    # A proposed round must also preserve declared fresh group isolation,
    # which the historical registry otherwise enforces only by time interval.
    proposed_cases, _ = validate_plan(proposed["benchmark_plan"])
    if groups & {c.leakage_group for c in proposed_cases}:
        flags.add("PROPOSED_GROUP_REUSE")
    upper_cost = max([maximum, *costs])
    score = (min_cohort*10**6/upper_cost
             if not flags and min_cohort is not None else None)
    summary = {
        "claim_sha256": claim, "cohorts": len(entries),
        "dispositions": dict(sorted(counts.items())),
        "declared_settled_cost_microusd": total_cost,
        "all_labels_present": complete, "declared_distinct_groups": len(groups),
        "equal_cohort_mean_gain": _json_fraction(
            sum(cohort_gains, Fraction())/len(cohort_gains) if complete else None),
        "worst_cohort_gain": _json_fraction(min_cohort),
        "worst_group_gain": _json_fraction(min_group),
        "negative_groups": sum(x < 0 for x in group_gains) if complete else None,
        "nonpositive_groups": sum(x <= 0 for x in group_gains) if complete else None,
        "last_cohort_gain": _json_fraction(cohort_gains[-1] if complete else None),
        "conservative_declared_cost_microusd": upper_cost,
        "worst_cohort_gain_per_declared_usd": _json_fraction(score),
        "flags": sorted(flags),
    }
    return summary, score


def advise(registry: Registry, manifest: dict[str, Any], *,
           head: str, as_of_ns: int) -> dict[str, Any]:
    """Examine predeclared proposed reservations and replay admission in memory.

    Never execute a proposal or mutate the supplied registry. All proposed
    comparisons must share context, baseline, target, recipes, evidence class,
    and rules; model revisions may differ. Different historical cohorts are
    not matched head-to-head trials and the ranking is only a heuristic.
    """
    _fields(manifest, {"schema", "authority", "maximum_advisory_cost_microusd", "proposals"})
    if (manifest["schema"], manifest["authority"]) != (INPUT, "RESEARCH_ONLY"):
        raise ValueError("research allocation scope")
    digest(head)
    integer(as_of_ns, registry.last_clock or 1, MAX_NS)
    policy = registry.portfolio.policy
    if policy is None:
        raise ValueError("research allocation requires portfolio")
    maximum = integer(manifest["maximum_advisory_cost_microusd"], 0, policy["budget_microusd"])
    proposals = manifest["proposals"]
    if not isinstance(proposals, list) or not 1 <= len(proposals) <= MAX_PROPOSALS:
        raise ValueError("research allocation roster")
    if not all(isinstance(p, dict) for p in proposals):
        raise ValueError("research allocation proposal type")
    spent, held = registry.portfolio.totals()
    capacity = min(maximum, max(0, policy["budget_microusd"]-spent-held))
    if as_of_ns >= policy["expires_ns"]:
        capacity = 0
    scope: tuple[Any, ...] | None = None
    seen: set[str] = set()
    candidates: list[tuple[Fraction, str, dict[str, Any], dict[str, Any]]] = []
    rows: list[dict[str, Any]] = []
    for proposal in proposals:
        _fields(proposal, {"schema", "authority", "policy_sha256", "maximum_cost_microusd",
                           "learning_plan", "source_claim_sha256"})
        if (proposal["schema"], proposal["authority"], proposal["policy_sha256"]) != (
                rp.RESERVE, "RESEARCH_ONLY", stable_hash(policy)):
            raise ValueError("research allocation reservation scope")
        plan = proposal["learning_plan"]
        claim, inner = lr.validate_learning_plan(plan)
        if claim in seen or inner["declared_freeze_ns"] != as_of_ns:
            raise ValueError("duplicate claim or proposal freeze mismatch")
        seen.add(claim)
        if inner["data_class"] != policy["data_class"]:
            raise ValueError("research allocation evidence class")
        scoped = rp.scope(plan)
        key = (plan["context_sha256"], scoped[0], *scoped[2:])
        if scope is None:
            scope = key
        if scope != key:
            raise ValueError("research allocation incomparable proposal scope")
        cost = integer(proposal["maximum_cost_microusd"], 1, policy["budget_microusd"])
        history, score = _history(registry, plan, cost)
        row: dict[str, Any] = {"reservation_sha256": stable_hash(proposal), "history": history,
                               "maximum_cost_microusd": cost, "status": "REVIEW_REQUIRED"}
        # Exercise precisely the existing journal admission logic on a copy.
        try:
            deepcopy(registry).consume(proposal)
        except ValueError:
            row["status"] = "ADMISSION_REFUSED"
        else:
            if score is not None:
                row["status"] = "ELIGIBLE_ADVISORY_ONLY"
                candidates.append((score, claim, proposal, row))
        rows.append(row)
    simulated = deepcopy(registry)
    recommended = 0
    recommendations: list[str] = []
    for _, _, proposal, row in sorted(candidates, key=lambda item: (-item[0], item[1])):
        cost = row["maximum_cost_microusd"]
        if recommended+cost > capacity:
            row["status"] = "DEFERRED_ADVISORY_BUDGET"
            continue
        # A failed consume may mutate its scratch registry; never keep it.
        trial = deepcopy(simulated)
        try:
            trial.consume(proposal)
        except ValueError:
            row["status"] = "DEFERRED_COMBINED_ADMISSION"
            continue
        simulated = trial
        recommended += cost
        recommendations.append(row["reservation_sha256"])
        row["status"] = "RECOMMENDED_FOR_OPERATOR_REVIEW"
    output = {
        "schema": REPORT, "authority": "RESEARCH_ONLY", "journal_head": head,
        "as_of_ns": as_of_ns, "input_sha256": stable_hash(manifest),
        "comparison_scope_sha256": stable_hash(scope),
        "declared_advisory_capacity_microusd": capacity,
        "recommended_maximum_cost_microusd": recommended,
        "unallocated_advisory_capacity_microusd": capacity-recommended,
        "ordered_recommendations": recommendations,
        "rows": sorted(rows, key=lambda row: row["reservation_sha256"]),
        "method": "WORST_COHORT_GAIN_OVER_MAX_DECLARED_COST_GREEDY",
        "matched_candidate_comparison_verified": False,
        "statistical_significance_verified": False,
        "resource_usage_verified": False, "optimal_allocation_verified": False,
        "authorizes_orders": False, "authorizes_spending": False,
        "authorizes_training": False, "authorizes_model_promotion": False,
        "certifies_performance": False,
    }
    return {**output, "report_sha256": stable_hash(output)}
