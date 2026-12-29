"""Matched delay stress laboratory on a single verified capture snapshot.

Changes only configured arrival delay. No order placement, market-impact
simulation, true causal effect, actual fill bounds, or policy optimization.
"""
from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .institutional_benchmark import _json_fraction
from .institutional_capture_research import _read_reviewed, _twin_from_reviewed
from .institutional_execution_twin import Scenario
from .institutional_filings import MAX_NS
from .institutional_flow import NS_SECOND
from .institutional_twin_calibration import CaptureSource
from .market_intelligence_assets import integer
from .provenance import stable_hash

INPUT = "scorpion.execution-delay-stress-input.v1"
MAX_CASES = 32
MAX_DELAYS = 8
MIN_CASES = 5
MAX_REPLAY_EVENT_VISITS = 2_000_000


def _quantities(result: dict[str, Any], mode: str) -> tuple[int, int] | None:
    inner = result["result"]
    if mode == "AGGRESSIVE" and inner["status"] == "DISPLAYED_DEPTH_SCENARIO":
        quantity = inner["aggressive"]["displayed_quantity"]
        return quantity, quantity
    if mode == "PASSIVE" and inner["status"] == "PASSIVE_QUEUE_SENSITIVITY":
        passive = inner["passive"]
        return (passive["no_cancellation_credit_quantity"],
                passive["cancellation_credit_quantity"])
    return None


def stress(source: CaptureSource, plan: dict[str, Any], *, as_of_ns: int) -> dict[str, Any]:
    """Evaluate every frozen roster member and every delay using one verified read.

    Cases are prospectively shaped but the plan has no independent timestamp.
    Fixed mode, side, quantity, limit and waiting duration; no selection of
    favorable fills and no mode switching. Missing evidence suppresses means.
    """
    _fields(plan, {"schema", "authority", "declared_freeze_ns", "baseline_delay_ns",
                   "delays_ns", "mode", "cases"})
    if (plan["schema"], plan["authority"]) != (
            "scorpion.execution-delay-stress-plan.v1", "RESEARCH_ONLY"):
        raise ValueError("delay stress scope")
    clock = integer(as_of_ns, 1, MAX_NS)
    freeze = integer(plan["declared_freeze_ns"], 1, clock)
    baseline = integer(plan["baseline_delay_ns"], 1, 60*NS_SECOND)
    if not isinstance(plan["delays_ns"], list) or not 2 <= len(plan["delays_ns"]) <= MAX_DELAYS:
        raise ValueError("delay stress grid bound")
    delays = [integer(d, 1, 60*NS_SECOND) for d in plan["delays_ns"]]
    if delays != sorted(set(delays)) or baseline not in delays:
        raise ValueError("delay stress grid order")
    mode = plan["mode"]
    if mode not in ("AGGRESSIVE", "PASSIVE"):
        raise ValueError("delay stress mode")
    if not isinstance(plan["cases"], list) or not MIN_CASES <= len(plan["cases"]) <= MAX_CASES:
        raise ValueError("delay stress case bound")
    cases = tuple(Scenario(**row) for row in plan["cases"])
    seen: set[str] = set()
    previous_end = freeze
    for case in cases:
        if (case.identity in seen or case.delay_ns != baseline
                or (case.stream, case.instrument) != (source.policy["stream"],
                                                       source.policy["instrument"])
                or case.decision_ns <= previous_end):
            raise ValueError("delay stress roster or overlapping horizon")
        previous_end = integer(case.decision_ns+max(delays)+case.wait_ns,
                               case.decision_ns+1, clock)
        seen.add(case.identity)
    admission, _, _, events = _read_reviewed(
        source.journal, source.policy, source.policy_pin, source.external_head, clock)
    if len(events)*len(cases)*len(delays) > MAX_REPLAY_EVENT_VISITS:
        raise ValueError("delay stress replay work bound")
    per_delay: dict[int, list[Fraction]] = {d: [] for d in delays}
    adverse: dict[int, list[Fraction]] = {d: [] for d in delays}
    favorable: dict[int, list[Fraction]] = {d: [] for d in delays}
    rows = []
    for case in cases:
        evaluated = {}
        for delay in delays:
            variant = replace(case, delay_ns=delay)
            derivation = _twin_from_reviewed(admission, events, source.policy, source.policy_pin,
                                            source.external_head, variant, clock)
            evaluated[delay] = (_quantities(derivation, mode), derivation["report_sha256"],
                                derivation["result"]["status"])
        original = evaluated[baseline][0]
        variants = []
        for delay in delays:
            quantities, pin, status = evaluated[delay]
            low = high = None
            if original is not None and quantities is not None:
                # Compare like cancellation-credit assumptions. Range is
                # sensitivity across those two assumptions, not a fill bound.
                first = Fraction(quantities[0]-original[0], case.quantity)
                second = Fraction(quantities[1]-original[1], case.quantity)
                low, high = min(first, second), max(first, second)
                adverse[delay].append(low)
                favorable[delay].append(high)
                per_delay[delay].append(Fraction(quantities[0], case.quantity))
            variants.append({"delay_ns": delay, "derivation_sha256": pin,
                             "status": status,
                             "paired_sensitivity_change_low": _json_fraction(low),
                             "paired_sensitivity_change_high": _json_fraction(high)})
        rows.append({"case": case.identity, "variants": variants})
    grid_complete = all(len(adverse[d]) == len(cases) for d in delays)
    aggregates = []
    for delay in delays:
        count = len(adverse[delay])
        aggregates.append({"delay_ns": delay, "paired_cases": count,
                           "mean_low_change": _json_fraction(
                               sum(adverse[delay], Fraction())/count if grid_complete else None),
                           "mean_high_change": _json_fraction(
                               sum(favorable[delay], Fraction())/count if grid_complete else None),
                           "worst_low_change": _json_fraction(
                               min(adverse[delay]) if grid_complete else None),
                           "no_credit_mean_fill_fraction": _json_fraction(
                               sum(per_delay[delay], Fraction())/count if grid_complete else None)})
    result = {"schema": "scorpion.execution-delay-stress-report.v1",
              "authority": "RESEARCH_ONLY", "as_of_ns": clock,
              "plan_sha256": stable_hash(plan), "capture_head": source.external_head,
              "capture_report_sha256": admission["report_sha256"],
              "policy_sha256": source.policy_pin, "data_class": source.policy["data_class"],
              "baseline_delay_ns": baseline, "mode": mode, "cases": len(cases),
              "status": ("COMPLETE_DECLARED_DIAGNOSTIC" if grid_complete
                         else "ABSTAIN_INCOMPLETE_GRID"),
              "grid": aggregates, "rows": rows,
              "market_impact_modeled": False, "causal_effect_verified": False,
              "actual_fills_verified": False, "vendor_authenticity_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "authorizes_redistribution": False,
              "certifies_performance": False}
    return {**result, "report_sha256": stable_hash(result)}
