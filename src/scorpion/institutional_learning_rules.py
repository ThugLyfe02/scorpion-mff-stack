"""Predeclared institutional research memory; deterministic, not investment authority."""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .institutional_benchmark import SCALE, Forecast, Outcome, evaluate, validate_plan
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

PLAN = "scorpion.institutional-learning-plan.v1"
RESULT = "scorpion.institutional-learning-result.v1"
MIN_GROUPS = 5
MAX_COOLDOWN = 365*86400*10**9


def validate_learning_plan(plan: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    _fields(plan, {"schema", "authority", "benchmark_plan", "context_sha256", "candidate",
                   "minimum_gain_ppm", "minimum_coverage_ppm", "cooldown_ns"})
    if (plan["schema"], plan["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("learning plan scope")
    benchmark = plan["benchmark_plan"]
    cases, models = validate_plan(benchmark)
    candidate = digest(plan["candidate"])
    context = digest(plan["context_sha256"])
    if set(models) != {candidate, benchmark["baseline"]} or candidate == benchmark["baseline"]:
        raise ValueError("learning model pair")
    if len({c.leakage_group for c in cases}) < MIN_GROUPS:
        raise ValueError("learning plan needs five declared groups")
    integer(plan["minimum_gain_ppm"], 0, SCALE)
    integer(plan["minimum_coverage_ppm"], 1, SCALE)
    integer(plan["cooldown_ns"], 1, MAX_COOLDOWN)
    key = stable_hash(("scorpion.learning-claim.v1", benchmark["baseline"], candidate,
                       benchmark["target_definition_sha256"], context, benchmark["data_class"]))
    return key, benchmark


def rules_digest(plan: dict[str, Any]) -> str:
    return stable_hash(tuple(plan[k] for k in ("minimum_gain_ppm", "minimum_coverage_ppm",
                                                "cooldown_ns")))


def resolve(plan: dict[str, Any], evidence: dict[str, Any], as_of_ns: int) -> dict[str, Any]:
    """Recompute from raw frozen case evidence; incomplete cases never count as a win."""
    key, benchmark = validate_learning_plan(plan)
    _fields(evidence, {"forecasts", "outcomes"})
    cases, models = validate_plan(benchmark)
    if (not isinstance(evidence["forecasts"], list) or not isinstance(evidence["outcomes"], list)
            or len(evidence["forecasts"]) > len(cases)*len(models)
            or len(evidence["outcomes"]) > len(cases)):
        raise ValueError("learning evidence bound")
    integer(as_of_ns, benchmark["declared_freeze_ns"], MAX_NS)
    report = evaluate(benchmark, tuple(Forecast(**r) for r in evidence["forecasts"]),
                      tuple(Outcome(**r) for r in evidence["outcomes"]), as_of_ns=as_of_ns)
    gain = report["comparisons"][0]["paired_equal_group_brier_improvement"]
    coverage = {m["model"]: m["forecast_count"] for m in report["metrics"]}
    if gain is None:
        disposition = "INCONCLUSIVE"
    elif any(n*SCALE < len(cases)*plan["minimum_coverage_ppm"] for n in coverage.values()):
        disposition = "COVERAGE_SHORTFALL"
    elif Fraction(gain["numerator"], gain["denominator"]) < Fraction(
        plan["minimum_gain_ppm"], SCALE
    ):
        disposition = "GAIN_THRESHOLD_MISSED"
    else:
        disposition = "THRESHOLD_MET_REVIEW_ONLY"
    result = {"schema": RESULT, "authority": "RESEARCH_ONLY", "claim_sha256": key,
              "learning_plan_sha256": stable_hash(plan), "rules_sha256": rules_digest(plan),
              "as_of_ns": as_of_ns, "disposition": disposition, "benchmark": report,
              "evidence": evidence, "statistical_significance_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "certifies_performance": False}
    return {**result, "report_sha256": stable_hash(result)}


def recheck(result: dict[str, Any], plan: dict[str, Any]) -> None:
    """Recompute on every journal scan instead of trusting self-reported classifications."""
    recomputed = resolve(plan, result["evidence"], result["as_of_ns"])
    if canonical_json(recomputed) != canonical_json(result):
        raise ValueError("learning result differs from recomputed evidence")
