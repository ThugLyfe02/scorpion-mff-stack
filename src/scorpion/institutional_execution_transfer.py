"""Prospective, liquidity-conditioned execution research transfer.

Uses only locally journal-verified capital evidence. Matching is descriptive;
no deployment identity, causal effect, execution or training authority.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from . import institutional_execution_memory as memory
from .execution_meta_labels import _fields
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

PLAN = "scorpion.execution-transfer-plan.v1"
RESULT = "scorpion.execution-transfer-result.v1"
FINALIZE = "scorpion.execution-transfer-finalize-input.v1"
YIELD_INPUT = "scorpion.execution-intelligence-yield-input.v1"
PASS = "TRANSFER_THRESHOLDS_MET_REVIEW_ONLY"
FAIL = "TRANSFER_ABSTAIN_OR_REVIEW_REQUIRED"
CAPITAL_PASS = "CAPITAL_COST_THRESHOLDS_MET_REVIEW_ONLY"


def _policies(plan: dict[str, Any], registry: Registry) -> tuple[dict[str, Any], dict[str, Any]]:
    source = registry.capital_policies.get(digest(plan["source_policy_sha256"]))
    target = registry.capital_policies.get(digest(plan["target_policy_sha256"]))
    if source is None or target is None or source == target:
        raise ValueError("transfer distinct capital policies required")
    return source, target


def _parents(policy: dict[str, Any], registry: Registry) -> list[str]:
    return [registry.regret_plans[p]["memory_plan_sha256"] for p in policy["regret_plan_pins"]]


def register(plan: dict[str, Any], registry: Registry) -> tuple[int, str]:
    _fields(plan, {"schema", "authority", "source_policy_sha256", "target_policy_sha256",
                   "frozen_ns", "deadline_ns", "spread_cutpoints_ppm", "min_cases_per_cell",
                   "max_mean_degradation_ppm", "max_worst_degradation_ppm",
                   "max_fill_degradation_ppm", "declared_research_units"})
    if (plan["schema"], plan["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("transfer authority")
    source, target = _policies(plan, registry)
    s, t = plan["source_policy_sha256"], plan["target_policy_sha256"]
    if t in registry.transfer_targets or s not in registry.capital_results:
        raise ValueError("transfer source not finalized or target reused")
    if t in registry.capital_results or any(p in registry.execution_entries
                                           for p in _parents(target, registry)):
        raise ValueError("transfer target already observed")
    if source["model_revision_sha256"] == target["model_revision_sha256"]:
        raise ValueError("transfer requires distinct declared revisions")
    for field in ("account_pin", "data_class", "fee_multiplier_ppm", "filled_impact_ppm",
                  "unfilled_shock_ppm"):
        if source[field] != target[field]:
            raise ValueError("transfer incompatible scope or stress model")
    freeze = integer(plan["frozen_ns"], registry.last_clock, MAX_NS)
    integer(plan["deadline_ns"], max(freeze+1, target["cutoff_ns"]+1), MAX_NS)
    if not (registry.capital_results[s]["as_of_ns"] <= freeze
            and target["frozen_ns"] <= freeze):
        raise ValueError("transfer chronological binding")
    for p in _parents(target, registry):
        _, cases = memory.validate_plan(registry.execution_plans[p])
        if freeze >= min(c.decision_ns for c in cases.values()):
            raise ValueError("transfer freeze after decision")
    cuts = plan["spread_cutpoints_ppm"]
    if not isinstance(cuts, list) or not 1 <= len(cuts) <= 5:
        raise ValueError("transfer spread thresholds")
    if cuts != sorted(set(integer(x, 1, 2*SCALE) for x in cuts)):
        raise ValueError("transfer spread thresholds order")
    integer(plan["min_cases_per_cell"], 2, 100)
    integer(plan["max_mean_degradation_ppm"], 0, 10**9)
    integer(plan["max_worst_degradation_ppm"], 0, 10**9)
    integer(plan["max_fill_degradation_ppm"], 0, SCALE)
    integer(plan["declared_research_units"], 1, 10**12)
    return freeze, t


Cell = tuple[str, str, str, int, int]
Sample = tuple[Fraction, Fraction]


def _frac(value: dict[str, int]) -> Fraction:
    return Fraction(value["numerator"], value["denominator"])


def _cells(result: dict[str, Any], registry: Registry,
           cuts: list[int]) -> tuple[dict[Cell, list[Sample]], set[str], set[str], int]:
    groups: dict[Cell, list[Sample]] = defaultdict(list)
    captures: set[str] = set()
    policies: set[str] = set()
    missing = 0
    for cohort in result["rows"]:
        pin = cohort["regret_plan_sha256"]
        parent = registry.execution_plans[registry.regret_plans[pin]["memory_plan_sha256"]]
        registered, cases = memory.validate_plan(parent)
        roster = {r["scenario"]["identity"]: r for r in registered["cases"]}
        capital_rows = {r["case"]: r for r in cohort["cases"]}
        report = registry.regret_results.get(pin)
        evidence = {} if report is None else {r["case"]: r for r in report["evidence"]}
        for ident, case in cases.items():
            row = evidence.get(ident)
            cost = capital_rows.get(ident)
            policies.add(roster[ident]["capture_policy_sha256"])
            if row is not None:
                captures.add(row["capture_head"])
            if row is None or row["decision_touch"] is None or cost is None:
                missing += 1
                continue
            bid, ask = row["decision_touch"]
            spread = Fraction(2*(ask-bid)*SCALE, bid+ask)
            bucket = sum(spread >= cut for cut in cuts)
            # No cross-instrument, side, mode or requested-size pooling.
            cell = (case.instrument, case.side, roster[ident]["mode"], case.quantity, bucket)
            groups[cell].append((_frac(cost["stressed_downside_cost_ppm"]),
                                 _frac(cost["fill_fraction"])*SCALE))
    return groups, captures, policies, missing


def _mean(xs: list[Fraction]) -> Fraction:
    return sum(xs, Fraction())/len(xs)


def _summary(samples: list[Sample]) -> tuple[Fraction, Fraction, Fraction]:
    costs = [c for c, _ in samples]
    return _mean(costs), max(costs), _mean([f for _, f in samples])


def assess(plan: dict[str, Any], registry: Registry, *, as_of_ns: int) -> dict[str, Any]:
    source, _ = _policies(plan, registry)
    integer(as_of_ns, plan["deadline_ns"], MAX_NS)
    s = registry.capital_results[plan["source_policy_sha256"]]
    t = registry.capital_results.get(plan["target_policy_sha256"])
    flags: set[str] = set()
    rows: list[dict[str, Any]] = []
    source_cells, sh, sp, sm = _cells(s, registry, plan["spread_cutpoints_ppm"])
    if s["status"] != CAPITAL_PASS:
        flags.add("SOURCE_CAPITAL_UNQUALIFIED")
    if sm:
        flags.add("SOURCE_MISSING_CASES")
    if t is None or t["as_of_ns"] > plan["deadline_ns"]:
        flags.add("TARGET_MISSING_AT_DEADLINE")
    else:
        target_cells, th, tp, tm = _cells(t, registry, plan["spread_cutpoints_ppm"])
        if t["status"] != CAPITAL_PASS:
            flags.add("TARGET_CAPITAL_UNQUALIFIED")
        if tm:
            flags.add("TARGET_MISSING_CASES")
        if (sh & th) or (sp & tp):
            flags.add("SHARED_CAPTURE_LINEAGE")
        if set(source_cells) != set(target_cells) or not source_cells:
            flags.add("CELL_SUPPORT_MISMATCH")
        floor = plan["min_cases_per_cell"]
        for cell in sorted(set(source_cells) | set(target_cells)):
            a, b = source_cells.get(cell, []), target_cells.get(cell, [])
            cell_flags: list[str] = []
            mean_delta = worst_delta = fill_loss = None
            if min(len(a), len(b)) < floor:
                cell_flags.append("SPARSE_OR_UNMATCHED_CELL")
            else:
                am, aw, af = _summary(a)
                bm, bw, bf = _summary(b)
                mean_delta, worst_delta, fill_loss = bm-am, bw-aw, af-bf
                for name, value, limit in (
                    ("MEAN_COST_DEGRADATION", mean_delta, "max_mean_degradation_ppm"),
                    ("WORST_COST_DEGRADATION", worst_delta, "max_worst_degradation_ppm"),
                    ("FILL_DEGRADATION", fill_loss, "max_fill_degradation_ppm"),
                ):
                    if value > plan[limit]:
                        cell_flags.append(name)
            flags.update(cell_flags)
            rows.append({"instrument": cell[0], "side": cell[1], "mode": cell[2],
                         "requested_quantity": cell[3], "spread_bucket": cell[4],
                         "source_cases": len(a), "target_cases": len(b),
                         "mean_cost_degradation_ppm": _json_fraction(mean_delta),
                         "worst_cost_degradation_ppm": _json_fraction(worst_delta),
                         "fill_degradation_ppm": _json_fraction(fill_loss),
                         "flags": sorted(cell_flags)})
    # A failure is an archived finding, not a counterfactual causal conclusion.
    report = {"schema": RESULT, "authority": "RESEARCH_ONLY", "plan_sha256": stable_hash(plan),
              "as_of_ns": as_of_ns, "source_report_sha256": s["report_sha256"],
              "target_report_sha256": (t["report_sha256"] if t is not None
                                       and t["as_of_ns"] <= plan["deadline_ns"] else None),
              "data_class": source["data_class"], "cells": rows, "flags": sorted(flags),
              "status": FAIL if flags else PASS, "causal_transfer_verified": False,
              "depth_or_capacity_verified": False, "independent_samples_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}


def yield_report(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    """Account for every attempted transfer, stratified by declared data class."""
    digest(head)
    integer(as_of_ns, registry.last_clock, MAX_NS)
    rows = []
    for data_class in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        counts: Counter[str] = Counter()
        barriers: Counter[str] = Counter()
        units = 0
        for pin, plan in registry.transfer_plans.items():
            source, _ = _policies(plan, registry)
            if source["data_class"] != data_class:
                continue
            units += plan["declared_research_units"]
            result = registry.transfer_results.get(pin)
            if result is None:
                counts["OVERDUE" if as_of_ns >= plan["deadline_ns"] else "OPEN"] += 1
            else:
                counts[result["status"]] += 1
                barriers.update(result["flags"])
        finalized = counts[PASS]+counts[FAIL]
        attempts = sum(counts.values())
        rows.append({"data_class": data_class, "attempts": attempts,
                     "dispositions": dict(sorted(counts.items())), "declared_units": units,
                     "resolved_per_1000_declared_units": _json_fraction(
                         Fraction(finalized*1000, units) if units else None),
                     "threshold_pass_per_1000_declared_units": _json_fraction(
                         Fraction(counts[PASS]*1000, units) if units else None),
                     "all_attempt_pass_fraction": _json_fraction(
                         Fraction(counts[PASS], attempts) if attempts else None),
                     "negative_findings": dict(sorted(barriers.items()))})
    output = {"schema": "scorpion.execution-intelligence-yield.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": as_of_ns, "rows": rows,
              "actual_resource_usage_verified": False, "monetary_roi_verified": False,
              "authorizes_spending": False, "authorizes_orders": False,
              "authorizes_model_promotion": False}
    return {**output, "report_sha256": stable_hash(output)}
