"""Frozen-roster degradation diagnostics across non-overlapping benchmark cohorts.

Threshold alarms are deterministic policy diagnostics, not p-values or proof of
alpha. Neutral abstentions stay in the Brier score, and missing labels block.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .institutional_benchmark import (
    SCALE,
    Forecast,
    Outcome,
    _json_fraction,
    evaluate,
    validate_plan,
)
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

MAX_COHORTS = 32


def _frac(value: dict[str, int]) -> Fraction:
    return Fraction(value["numerator"], value["denominator"])


def assess(policy: dict[str, Any], cohorts: list[dict[str, Any]], *,
           pin: str, as_of_ns: int) -> dict[str, Any]:
    """Recompute scores from original evidence, in a frozen chronological roster.

    Historical reference and surveillance cohorts are distinct. No cherry-picked
    cohort selection, no statistical independence assertion, no automatic model
    promotion or execution permission. Incomplete evidence never clears an alarm.
    """
    _fields(policy, {"schema", "authority", "data_class", "baseline", "candidate",
                     "target_definition_sha256", "declared_freeze_ns", "reference_count",
                     "plan_sha256s", "max_brier_increase_ppm", "max_gain_decline_ppm",
                     "minimum_coverage_ppm", "min_consecutive_degraded"})
    if (policy["schema"], policy["authority"], stable_hash(policy)) != (
            "scorpion.alpha-surveillance-policy.v1", "RESEARCH_ONLY", digest(pin)):
        raise ValueError("surveillance policy scope or pin")
    baseline, candidate = digest(policy["baseline"]), digest(policy["candidate"])
    target = digest(policy["target_definition_sha256"])
    data_class = policy["data_class"]
    if baseline == candidate or data_class not in (
            "SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("surveillance model or data class")
    frozen = integer(policy["declared_freeze_ns"], 1, as_of_ns)
    integer(as_of_ns, frozen, MAX_NS)
    roster = policy["plan_sha256s"]
    if (not isinstance(roster, list) or not 4 <= len(roster) <= MAX_COHORTS
            or len(set(digest(p) for p in roster)) != len(roster)):
        raise ValueError("surveillance cohort roster")
    reference_count = integer(policy["reference_count"], 2, len(roster)-2)
    streak_limit = integer(policy["min_consecutive_degraded"], 1, len(roster)-reference_count)
    brier_limit = Fraction(integer(policy["max_brier_increase_ppm"], 0, SCALE), SCALE)
    decline_limit = Fraction(integer(policy["max_gain_decline_ppm"], 0, 2*SCALE), SCALE)
    coverage_limit = Fraction(integer(policy["minimum_coverage_ppm"], 1, SCALE), SCALE)
    if not isinstance(cohorts, list) or len(cohorts) > len(roster):
        raise ValueError("surveillance cohort input bound")
    cases_seen: set[str] = set()
    groups_seen: set[str] = set()
    sources_seen: set[str] = set()
    campaigns_seen: set[str] = set()
    prior_end = frozen
    rows: list[dict[str, Any]] = []
    reference: list[tuple[Fraction, Fraction]] = []
    score_ref: Fraction | None = None
    gain_ref: Fraction | None = None
    streak = 0
    latched = False
    unknown = False
    for index, cohort in enumerate(cohorts):
        _fields(cohort, {"plan", "forecasts", "outcomes", "as_of_ns"})
        plan = cohort["plan"]
        cases, models = validate_plan(plan)
        if (stable_hash(plan) != roster[index] or plan["baseline"] != baseline
                or set(models) != {baseline, candidate}
                or plan["data_class"] != data_class
                or plan["target_definition_sha256"] != target
                or plan["declared_freeze_ns"] < frozen):
            raise ValueError("surveillance plan mismatch")
        if (min(c.feature_start_ns for c in cases) <= prior_end+plan["embargo_ns"]
                or plan["campaign"] in campaigns_seen
                or any(c.identity in cases_seen or c.leakage_group in groups_seen for c in cases)):
            raise ValueError("surveillance reused or overlapping cohort")
        end = max(c.label_event_ns for c in cases)
        cutoff = integer(cohort["as_of_ns"], end, as_of_ns)
        prior_end = max(end+plan["embargo_ns"], cutoff)
        campaigns_seen.add(plan["campaign"])
        cases_seen.update(c.identity for c in cases)
        groups_seen.update(c.leakage_group for c in cases)
        if (not isinstance(cohort["forecasts"], list) or not isinstance(cohort["outcomes"], list)
                or len(cohort["forecasts"]) > 2*len(cases)
                or len(cohort["outcomes"]) > len(cases)):
            raise ValueError("surveillance evidence bounds")
        report = evaluate(plan, tuple(Forecast(**r) for r in cohort["forecasts"]),
                          tuple(Outcome(**r) for r in cohort["outcomes"]), as_of_ns=cutoff)
        sources = set(report["feature_sources"]) | set(report["outcome_sources"])
        if sources & sources_seen:
            raise ValueError("surveillance source reuse")
        sources_seen.update(sources)
        metric = next(m for m in report["metrics"] if m["model"] == candidate)
        score = metric["equal_group_brier"]
        gain = report["comparisons"][0]["paired_equal_group_brier_improvement"]
        coverage = Fraction(metric["forecast_count"], len(cases))
        flags = []
        if score is None or gain is None:
            flags.append("INSUFFICIENT_LABELS_OR_GROUPS")
            unknown = True
        if coverage < coverage_limit:
            flags.append("LOW_FORECAST_COVERAGE")
        if index < reference_count:
            if not flags:
                reference.append((_frac(score), _frac(gain)))
            if index == reference_count-1 and len(reference) == reference_count:
                score_ref = sum((s for s, _ in reference), Fraction())/reference_count
                gain_ref = sum((g for _, g in reference), Fraction())/reference_count
        else:
            if score_ref is None or gain_ref is None:
                flags.append("REFERENCE_NOT_QUALIFIED")
                unknown = True
            elif score is not None and gain is not None:
                if _frac(score)-score_ref > brier_limit:
                    flags.append("BRIER_DEGRADATION")
                if gain_ref-_frac(gain) > decline_limit:
                    flags.append("RELATIVE_GAIN_DEGRADATION")
            if any(f in flags for f in ("LOW_FORECAST_COVERAGE", "BRIER_DEGRADATION",
                                         "RELATIVE_GAIN_DEGRADATION")):
                streak += 1
                latched |= streak >= streak_limit
            elif not flags:
                streak = 0
            else:
                # Unknown is not recovery; break continuity but retain a latched alarm.
                streak = 0
        rows.append({"index": index, "phase": "REFERENCE" if index < reference_count else "MONITOR",
                     "benchmark_sha256": report["report_sha256"],
                     "coverage": _json_fraction(coverage),
                     "candidate_brier": score, "paired_gain": gain, "flags": sorted(flags)})
    status = ("DEGRADATION_REVIEW_REQUIRED" if latched else "ABSTAIN_INCOMPLETE"
              if unknown or score_ref is None or len(cohorts) != len(roster)
              else "WATCH_REVIEW_REQUIRED" if any(r["flags"] for r in rows[reference_count:])
              else "NO_THRESHOLD_BREACH_OBSERVED")
    result = {"schema": "scorpion.alpha-surveillance.v1", "authority": "RESEARCH_ONLY",
              "policy_sha256": pin, "as_of_ns": as_of_ns, "data_class": data_class,
              "reference_brier": _json_fraction(score_ref),
              "reference_gain": _json_fraction(gain_ref),
              "cohorts_expected": len(roster), "cohorts_evaluated": len(rows), "rows": rows,
              "status": status, "alarm_latched": latched, "source_authenticity_verified": False,
              "statistical_significance_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False, "certifies_performance": False}
    return {**result, "report_sha256": stable_hash(result)}
