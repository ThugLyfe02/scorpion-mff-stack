"""Recompute matched benchmark gains per independently signed declared compute cost.

Research diagnostics only. A signature establishes key control, not independently
verified CPU use, prospective timestamps, statistical independence or investment value.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_benchmark import (
    Forecast,
    Outcome,
    _json_fraction,
    evaluate,
    validate_plan,
)
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

MAX_CAMPAIGNS = 32


def receipt_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.research-resource.v1\0"+canonical_json(receipt).encode()


def measure(cohorts: list[dict[str, Any]], *, baseline: str, candidate: str,
            meter_key: str, target_definition: str, as_of_ns: int) -> dict[str, Any]:
    """Fail closed on source reuse, overlapping study windows or incomplete labels.

    Every cohort is scored again from original frozen-plan-shaped evidence.
    Cost is the incremental research budget declared by the meter for that cohort,
    not assumed to be an audited invoice. Negative improvements remain negative.
    """
    digest(baseline)
    digest(candidate)
    digest(target_definition)
    integer(as_of_ns, 1, MAX_NS)
    key = Ed25519PublicKey.from_public_bytes(_hex(meter_key, 32))
    if baseline == candidate or not 1 <= len(cohorts) <= MAX_CAMPAIGNS:
        raise ValueError("research comparison scope")
    sources: set[str] = set()
    campaigns: set[str] = set()
    seen_cases: set[str] = set()
    groups: set[str] = set()
    rows: list[dict[str, Any]] = []
    previous_end = 0
    data_class = None
    total_cost = total_cpu = total_count = 0
    all_deltas: list[Fraction] = []
    for cohort in cohorts:
        _fields(cohort, {"plan", "forecasts", "outcomes", "as_of_ns", "receipt", "signature"})
        plan = cohort["plan"]
        cases, model_roster = validate_plan(plan)
        cohort_as_of = integer(cohort["as_of_ns"], 1, as_of_ns)
        if (plan["baseline"] != baseline or set(model_roster) != {baseline, candidate}
                or plan["target_definition_sha256"] != target_definition):
            raise ValueError("incomparable benchmark cohort")
        if data_class is None:
            data_class = plan["data_class"]
        if plan["data_class"] != data_class:
            raise ValueError("mixed evidence classes")
        if (plan["campaign"] in campaigns or any(c.identity in seen_cases for c in cases)
                or any(c.leakage_group in groups for c in cases)):
            raise ValueError("campaign, case or leakage group reuse")
        # Stronger than per-instrument windows: no overlapping campaigns.
        if min(c.feature_start_ns for c in cases) <= previous_end+plan["embargo_ns"]:
            raise ValueError("campaign window overlap")
        previous_end = max(c.label_event_ns for c in cases)+plan["embargo_ns"]
        campaigns.add(plan["campaign"])
        seen_cases.update(c.identity for c in cases)
        groups.update(c.leakage_group for c in cases)
        if (not isinstance(cohort["forecasts"], list) or not isinstance(cohort["outcomes"], list)
                or len(cohort["forecasts"]) > 2*len(cases)
                or len(cohort["outcomes"]) > len(cases)):
            raise ValueError("research input roster bounds")
        forecasts = tuple(Forecast(**row) for row in cohort["forecasts"])
        outcomes = tuple(Outcome(**row) for row in cohort["outcomes"])
        report = evaluate(plan, forecasts, outcomes, as_of_ns=cohort_as_of)
        used = set(report["feature_sources"]) | set(report["outcome_sources"])
        if sources & used:
            raise ValueError("cross-campaign source reuse")
        sources.update(used)
        receipt = cohort["receipt"]
        _fields(receipt, {"schema", "benchmark_sha256", "candidate", "started_ns",
                          "finished_ns", "metered_cpu_ns", "incremental_cost_microusd",
                          "metered_at_ns"})
        if (receipt["schema"], receipt["benchmark_sha256"], receipt["candidate"]) != (
                "scorpion.research-resource.v1", report["report_sha256"], candidate):
            raise ValueError("resource receipt scope")
        started = integer(receipt["started_ns"], 1, as_of_ns)
        finished = integer(receipt["finished_ns"], started, cohort_as_of)
        integer(receipt["metered_at_ns"], max(finished, cohort_as_of), as_of_ns)
        cpu = integer(receipt["metered_cpu_ns"], 1, 10**19)
        cost = integer(receipt["incremental_cost_microusd"], 1, 10**15)
        try:
            key.verify(_hex(cohort["signature"], 64), receipt_bytes(receipt))
        except InvalidSignature as exc:
            raise ValueError("research meter signature") from exc
        comparison = report["comparisons"][0]["paired_equal_group_brier_improvement"]
        delta = None if comparison is None else Fraction(
            comparison["numerator"], comparison["denominator"])
        if delta is not None:
            all_deltas.append(delta)
        total_cost += cost
        total_cpu += cpu
        total_count += len(cases)
        coverage = {r["model"]: r["forecast_count"] for r in report["metrics"]}
        rows.append({"benchmark_sha256": report["report_sha256"],
                     "resource_receipt_sha256": stable_hash(receipt),
                     "case_count": len(cases), "label_count": report["label_count"],
                     "baseline_forecasts": coverage[baseline],
                     "candidate_forecasts": coverage[candidate],
                     "paired_brier_gain": _json_fraction(delta), "cpu_ns": cpu,
                     "cost_microusd": cost})
    complete = len(all_deltas) == len(rows)
    gain = sum(all_deltas, Fraction())/len(rows) if complete else None
    report = {"schema": "scorpion.research-velocity.v1", "authority": "RESEARCH_ONLY",
              "baseline": baseline, "candidate": candidate, "data_class": data_class,
              "target_definition_sha256": target_definition, "as_of_ns": as_of_ns,
              "meter_key_sha256": stable_hash(meter_key), "cohort_count": len(rows),
              "case_count": total_count, "rows": rows, "declared_cost_microusd": total_cost,
              "declared_cpu_ns": total_cpu, "equal_cohort_brier_gain": _json_fraction(gain),
              "mean_gain_per_declared_usd": _json_fraction(
                  gain*10**6/total_cost if gain is not None else None),
              "mean_gain_per_declared_cpu_hour": _json_fraction(
                  gain*3600*10**9/total_cpu if gain is not None else None),
              "status": "COMPLETE_DECLARED_RESEARCH" if complete else "ABSTAIN_INCOMPLETE",
              "source_authenticity_verified": False, "resource_usage_verified": False,
              "authorizes_orders": False, "authorizes_model_promotion": False,
              "certifies_performance": False}
    return {**report, "report_sha256": stable_hash(report)}
