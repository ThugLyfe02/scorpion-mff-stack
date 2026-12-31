"""Longitudinal research observatory for comparable *sealed* campaigns.

Identification ranges bound the effect of unscored opportunities on paired
Brier-loss differences. They are not confidence intervals, returns or causal
effects. Do not estimate alpha-decay when acquisition coverage deteriorates.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from .ledger import IntegrityError, digest

VERSION = "scorpion.research-observatory.v1"
COVERAGE_DROP = 0.10
EDGE_DROP = 0.02


def _fraction(value: Any) -> float:
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 1:
        raise IntegrityError("invalid evidence fraction")
    return float(value)


def _count(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise IntegrityError("invalid opportunity denominator")
    return value


def _effect(value: Any) -> float:
    if type(value) not in (float, int) or not math.isfinite(value) or not -0.75 <= value <= 0.25:
        raise IntegrityError("invalid paired Brier improvement")
    return float(value)


def measurement(registration: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """Verify exact policy linkage and reconstruct the bounded missing-data range."""
    if (
        report["interval"] != registration["interval"]
        or report["policy_hash"] != digest(registration["policy"])
        or report["code_hash"] != registration["policy"]["code_hash"]
        or report["requirements_hash"] != digest(registration["requirements"])
        or report["requirements"] != registration["requirements"]
        or report["verifier_hash"] != registration["verifier_hash"]
        or report["window_selection"] != "PROSPECTIVELY_REGISTERED_FIXED_DEADLINE"
        or report["settlement_cutoff"] != registration["settlement_cutoff"]
        or report["execution_authority"] is not False
        or report["promotion_authority"] is not False
    ):
        raise IntegrityError("observatory report not linked to exact registered policy")
    n, scored, missing = map(
        _count, (report["eligible_signals"], report["scored"], report["missing"])
    )
    coverage = _fraction(report["coverage"])
    if scored + missing != n or not math.isclose(coverage, scored / n if n else 0):
        raise IntegrityError("incoherent observed opportunity denominator")
    paired = _effect(report["paired_improvement"]) if scored else None
    if not scored and report["paired_improvement"] is not None:
        raise IntegrityError("empty campaign claims a measured edge")
    if n:
        observed = (paired or 0.0) * scored
        low = (observed - 0.75 * missing) / n
        high = (observed + 0.25 * missing) / n
        if not math.isclose(
            low,
            _effect(report["worst_case_missing_adjusted_improvement"]),
            rel_tol=1e-9,
            abs_tol=1e-12,
        ):
            raise IntegrityError("missingness lower bound does not reproduce")
        bounds = [low, high]
    else:
        if report["worst_case_missing_adjusted_improvement"] is not None:
            raise IntegrityError("empty campaign claims missing-adjusted improvement")
        bounds = None
    economics = report["execution_evidence"]
    grids = _count(economics["verified_grids"])
    if (
        _count(economics["opportunities"]) != n
        or grids > n
        or economics["actual_fill_claim"] is not False
    ):
        raise IntegrityError("invalid execution observation denominator")
    cross = [
        r
        for r in economics["paired_latency"]
        if (r["style"], r["fast_ms"], r["slow_ms"]) == ("CROSS", 100, 250)
    ]
    if (
        len(cross) != 1
        or _count(cross[0]["opportunities"]) != n
        or _count(cross[0]["supported"]) > grids
    ):
        raise IntegrityError("invalid fixed latency comparator")
    cross_coverage = _fraction(cross[0]["coverage"])
    if not math.isclose(cross_coverage, cross[0]["supported"] / n if n else 0):
        raise IntegrityError("incoherent paired execution coverage")
    gates = report["gates"]
    gates_required = (
        "minimum_signals",
        "minimum_sessions",
        "minimum_coverage",
        "no_recorded_feed_interruptions",
        "registered_observation_liveness",
    )
    if any(type(gates.get(k)) is not bool for k in gates_required):
        raise IntegrityError("invalid acquisition gate")
    if gates["registered_observation_liveness"] != report["observation_coverage"]["complete"]:
        raise IntegrityError("incoherent liveness report")
    return {
        "eligible_signals": n,
        "scored": scored,
        "coverage": coverage,
        "missing_adjusted_identification_range": bounds,
        "paired_improvement": paired,
        "cross_100_250_coverage": cross_coverage,
        "acquisition_gates_met": all(gates[k] for k in gates_required),
    }


def compare_campaigns(
    campaigns: list[tuple[str, str, dict[str, Any], dict[str, Any]]],
) -> dict[str, Any]:
    """Only compare exact model, code, source scope and requirements.

    Different calendars/regimes remain possible confounders. All transitions
    including insufficient or unfavorable data survive in the published report.
    """
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rid, evidence_id, reg, report in campaigns:
        group = digest(
            {
                "policy": reg["policy"],
                "requirements": reg["requirements"],
                "runtime_policy_hash": reg["runtime_policy_hash"],
                "subscription_hash": reg["subscription_hash"],
                "verifier_hash": reg["verifier_hash"],
                "max_pulse_gap": reg["max_pulse_gap_seconds"],
                "processing_grace": reg["processing_grace_seconds"],
            }
        )
        groups[group].append(
            {
                "registration_id": rid,
                "evidence_id": evidence_id,
                "interval": reg["interval"],
                **measurement(reg, report),
            }
        )
    cohorts = []
    for group, items in sorted(groups.items()):
        items.sort(key=lambda item: item["interval"][0])
        transitions = []
        for before, after in zip(items[:-1], items[1:], strict=True):
            if before["interval"][1] > after["interval"][0]:
                raise IntegrityError("overlapping comparable registered campaigns")
            coverage_delta = after["coverage"] - before["coverage"]
            execution_delta = after["cross_100_250_coverage"] - before["cross_100_250_coverage"]
            b, a = (
                before["missing_adjusted_identification_range"],
                after["missing_adjusted_identification_range"],
            )
            gap = b[0] - a[1] if b is not None and a is not None else None
            if (
                not after["acquisition_gates_met"]
                or coverage_delta <= -COVERAGE_DROP
                or execution_delta <= -COVERAGE_DROP
            ):
                status = "ACQUISITION_OR_EXECUTION_COVERAGE_REVIEW"
            elif not before["acquisition_gates_met"] or gap is None:
                status = "INSUFFICIENT_COMPARABLE_EVIDENCE"
            elif gap >= EDGE_DROP:
                status = "COMPARATOR_DETERIORATION_REVIEW"
            elif a[0] > b[1] + EDGE_DROP:
                status = "COMPARATOR_IMPROVEMENT_REVIEW"
            else:
                status = "NO_IDENTIFIED_RANGE_SEPARATION"
            transitions.append(
                {
                    "from_evidence_id": before["evidence_id"],
                    "to_evidence_id": after["evidence_id"],
                    "score_coverage_change": coverage_delta,
                    "fixed_execution_pair_coverage_change": execution_delta,
                    "prior_lower_minus_current_upper": gap,
                    "status": status,
                    "automatic_promotion": False,
                }
            )
        cohorts.append({"cohort_hash": group, "campaigns": items, "transitions": transitions})
    return {
        "schema": VERSION,
        "monitor_policy_hash": digest(
            {
                "version": VERSION,
                "coverage_drop": COVERAGE_DROP,
                "edge_drop": EDGE_DROP,
                "fixed_execution_pair": ["CROSS", 100, 250],
            }
        ),
        "cohorts": cohorts,
        "scope": "DESCRIPTIVE_MISSINGNESS_BOUNDS_NOT_CONFIDENCE_INTERVALS_OR_PNL",
        "calendar_and_regime_confounding_possible": True,
        "execution_authority": False,
        "promotion_authority": False,
    }
