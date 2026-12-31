"""Matched descriptive execution fragility and research opportunity cost."""
from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from . import institutional_execution_transfer as transfer
from . import institutional_integrity as integrity
from . import institutional_learning_rules as learning
from . import institutional_research_portfolio as portfolio
from .execution_meta_labels import _fields
from .institutional_benchmark import _json_fraction
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

FRAGILITY = "scorpion.economic-fragility-input.v1"
OPPORTUNITY = "scorpion.research-opportunity-cost-input.v1"


def fragility(registry: Registry, manifest: dict[str, Any], *, head: str,
              as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "account_pin", "model_revision_sha256",
                       "data_class", "spread_cutpoints_ppm", "minimum_cases_per_cell"})
    clock = integer(as_of_ns, registry.last_clock, MAX_NS)
    cuts = manifest["spread_cutpoints_ppm"]
    if not isinstance(cuts, list) or len(cuts) > 16:
        raise ValueError("fragility spread bounds")
    for cut in cuts:
        integer(cut, 1, 1_000_000)
    if cuts != sorted(set(cuts)):
        raise ValueError("fragility cutpoints order")
    minimum = integer(manifest["minimum_cases_per_cell"], 2, 10_000)
    scope = (digest(manifest["account_pin"]), digest(manifest["model_revision_sha256"]),
             manifest["data_class"])
    if scope[2] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("fragility evidence class")
    pins = sorted((pin for pin, p in registry.capital_policies.items()
                   if (p["account_pin"], p["model_revision_sha256"], p["data_class"]) == scope),
                  key=lambda pin: (registry.capital_policies[pin]["cutoff_ns"], pin))
    quarantined = integrity.blocked(registry)
    comparisons = []
    for a, b in zip(pins, pins[1:], strict=False):
        flags = []
        ar, br = registry.capital_results.get(a), registry.capital_results.get(b)
        ap, bp = registry.capital_policies[a], registry.capital_policies[b]
        if (a in quarantined or b in quarantined
                or (ar is not None and ar["report_sha256"] in quarantined)
                or (br is not None and br["report_sha256"] in quarantined)):
            flags.append("QUARANTINED")
        if bp["frozen_ns"] <= ap["cutoff_ns"]:
            flags.append("OVERLAPPING_CAMPAIGNS")
        if any(ap[k] != bp[k] for k in (
                "fee_multiplier_ppm", "filled_impact_ppm", "unfilled_shock_ppm")):
            flags.append("COST_ASSUMPTION_MISMATCH")
        rows = []
        if ar is None or br is None:
            flags.append("UNRESOLVED_CAMPAIGN")
        else:
            if ar["status"] != transfer.CAPITAL_PASS or br["status"] != transfer.CAPITAL_PASS:
                flags.append("CAPITAL_THRESHOLD_MISSED")
            ac, ah, _, am = transfer._cells(ar, registry, cuts)
            bc, bh, _, bm = transfer._cells(br, registry, cuts)
            if am or bm or set(ac) != set(bc):
                flags.append("UNMATCHED_OR_MISSING_CELLS")
            if ah & bh:
                flags.append("SHARED_CAPTURE_HEAD")
            for cell in sorted(set(ac) | set(bc)):
                left, right = ac.get(cell, []), bc.get(cell, [])
                if min(len(left), len(right)) < minimum:
                    flags.append("INSUFFICIENT_CELL_SAMPLES")
                    continue
                x, y = transfer._summary(left), transfer._summary(right)
                rows.append({"cell": list(cell), "prior_cases": len(left),
                             "current_cases": len(right),
                             "mean_cost_change_ppm": _json_fraction(y[0]-x[0]),
                             "worst_cost_change_ppm": _json_fraction(y[1]-x[1]),
                             "fill_change_ppm": _json_fraction(y[2]-x[2]),
                             "deterioration_observed": y[0] > x[0] or y[1] > x[1] or y[2] < x[2]})
        comparisons.append({"prior_policy": a, "current_policy": b, "blockers": sorted(set(flags)),
                            "rows": [] if flags else rows,
                            "status": "ABSTAIN" if flags else "MATCHED_DESCRIPTIVE"})
    result = {"schema": "scorpion.economic-fragility-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": digest(head), "as_of_ns": clock, "campaigns": pins,
              "comparisons": comparisons, "causality_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}


def opportunity(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    clock = integer(as_of_ns, registry.last_clock, MAX_NS)
    baseline = registry.portfolio.report(registry.learning_plans, registry.learning_results,
                                        head=head, as_of_ns=clock)
    quarantined = integrity.blocked(registry)
    quarantined |= {p for p, r in registry.learning_results.items()
                    if r["report_sha256"] in quarantined}
    claims: dict[str, list[str]] = defaultdict(list)
    for pin, plan in registry.learning_plans.items():
        claim, _ = learning.validate_learning_plan(plan)
        claims[claim].append(pin)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    accounted = {r["claim_sha256"]: r for r in baseline["claims"]}
    uncomparable = []
    for claim, pins in sorted(claims.items()):
        row = accounted.get(claim, {"claim_sha256": claim, "cohorts": 0,
                                    "unbudgeted_cohorts": len(pins),
                                    "mean_gain_per_declared_usd": None})
        scopes = set()
        for pin in pins:
            plan = registry.learning_plans[pin]
            scope = portfolio.scope(plan)
            # Candidate omitted intentionally; everything else must match.
            scopes.add(stable_hash((scope[0], *scope[2:], plan["context_sha256"])))
        rate = row["mean_gain_per_declared_usd"]
        valid = len(scopes) == 1 and rate is not None and not (set(pins) & quarantined)
        if len(scopes) == 1:
            groups[next(iter(scopes))].append({**row, "eligible_for_comparison": valid,
                                                "quarantined": bool(set(pins) & quarantined)})
        else:
            uncomparable.append(row)
    cohorts = []
    for scope_pin, rows in sorted(groups.items()):
        eligible = [r for r in rows if r["eligible_for_comparison"]]
        complete = len(eligible) == len(rows) and len(rows) >= 2
        ordered = []
        if complete:
            ranked = sorted(eligible, key=lambda r: (
                -Fraction(r["mean_gain_per_declared_usd"]["numerator"],
                          r["mean_gain_per_declared_usd"]["denominator"]), r["claim_sha256"]))
            best = ranked[0]["mean_gain_per_declared_usd"]
            best_rate = Fraction(best["numerator"], best["denominator"])
            for r in ranked:
                rate = r["mean_gain_per_declared_usd"]
                ordered.append({"claim_sha256": r["claim_sha256"], "gain_rate": rate,
                                "gap_to_best_observed_rate": _json_fraction(
                                    best_rate-Fraction(rate["numerator"], rate["denominator"]))})
        cohorts.append({"scope_sha256": scope_pin, "claims": rows, "comparison": ordered,
                        "status": "DESCRIPTIVE_COST_CONTRAST" if complete else "ABSTAIN"})
    output = {"schema": "scorpion.research-opportunity-cost-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": clock,
              "portfolio_report_sha256": baseline["report_sha256"],
              "unbudgeted_learning_cohorts": baseline["unbudgeted_learning_cohorts"],
              "comparisons": cohorts, "incomparable_claims": uncomparable,
              "resource_invoices_verified": False,
              "counterfactual_returns_verified": False, "authorizes_spending": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**output, "report_sha256": stable_hash(output)}
