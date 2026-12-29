"""Pinned regime stress and failure diagnostics on original frozen benchmark data.

Regime classifications are independently signed declarations available by the
decision clock, not empirical proof of regime or statistical independence.
All scores are exact rational Brier differences; no return or order authority.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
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

POLICY = "scorpion.regime-qualification-policy.v1"
REGIME = "scorpion.regime-classification.v1"
INPUT = "scorpion.regime-qualification-input.v1"
REGISTERED_INPUT = "scorpion.registered-regime-qualification-input.v1"
MAX_REGIMES = 8
REGIMES = {"CALM", "STRESSED", "TRANSITION", "ILLIQUID", "TRENDING", "RANGE_BOUND",
           "EVENT_RISK", "OTHER"}


def signing_bytes(payload: dict[str, Any]) -> bytes:
    return b"scorpion.regime-classification.v1\0"+canonical_json(payload).encode()


def _policy(policy: dict[str, Any], pin: str, benchmark: dict[str, Any]) -> tuple[str, ...]:
    _fields(policy, {"schema", "authority", "benchmark_sha256", "frozen_ns", "candidate",
                     "classifier_key", "classifier_recipe_sha256", "required_regimes",
                     "minimum_groups_per_regime", "minimum_coverage_ppm", "minimum_gain_ppm",
                     "minimum_worst_group_gain_ppm", "minimum_stressed_gain_ppm",
                     "confidence_ppm", "tv_radius_ppm"})
    if (policy["schema"], policy["authority"], stable_hash(policy), policy["benchmark_sha256"]) != (
            POLICY, "RESEARCH_ONLY", digest(pin), stable_hash(benchmark)):
        raise ValueError("regime policy or benchmark pin")
    integer(policy["frozen_ns"], 1, benchmark["declared_freeze_ns"])
    candidate = digest(policy["candidate"])
    if candidate == benchmark["baseline"] or set(benchmark["models"]) != {
            benchmark["baseline"], candidate}:
        raise ValueError("regime model pair")
    _hex(policy["classifier_key"], 32)
    digest(policy["classifier_recipe_sha256"])
    roster = policy["required_regimes"]
    if (not isinstance(roster, list) or not 2 <= len(roster) <= MAX_REGIMES
            or any(not isinstance(r, str) or r not in REGIMES for r in roster)
            or roster != sorted(set(roster))):
        raise ValueError("regime roster")
    integer(policy["minimum_groups_per_regime"], 5, 2048)
    integer(policy["minimum_coverage_ppm"], 1, SCALE)
    integer(policy["minimum_gain_ppm"], 0, SCALE)
    integer(policy["minimum_worst_group_gain_ppm"], -SCALE, SCALE)
    integer(policy["minimum_stressed_gain_ppm"], 0, SCALE)
    integer(policy["confidence_ppm"], SCALE//2+1, SCALE)
    integer(policy["tv_radius_ppm"], 0, SCALE)
    return tuple(roster)


def _classifications(rows: list[dict[str, Any]], policy: dict[str, Any], pin: str,
                     cases: dict[str, Case], used_sources: set[str]) -> dict[str, str]:
    if not isinstance(rows, list) or len(rows) > len(cases):
        raise ValueError("regime classification bound")
    key = Ed25519PublicKey.from_public_bytes(_hex(policy["classifier_key"], 32))
    result: dict[str, str] = {}
    groups: dict[str, str] = {}
    for row in rows:
        _fields(row, {"payload", "signature"})
        p = row["payload"]
        _fields(p, {"schema", "authority", "policy_sha256", "case", "regime",
                    "known_ns", "recipe_sha256", "source_sha256"})
        if (p["schema"], p["authority"], p["policy_sha256"], p["recipe_sha256"]) != (
                REGIME, "RESEARCH_ONLY", pin, policy["classifier_recipe_sha256"]):
            raise ValueError("regime classification scope")
        c = cases.get(p["case"])
        regime = p["regime"]
        if c is None or c.identity in result or regime not in policy["required_regimes"]:
            raise ValueError("foreign or duplicate regime classification")
        integer(p["known_ns"], c.feature_start_ns, c.decision_ns)
        source = digest(p["source_sha256"])
        if source in used_sources:
            raise ValueError("regime evidence source reused")
        try:
            key.verify(_hex(row["signature"], 64), signing_bytes(p))
        except InvalidSignature as exc:
            raise ValueError("regime classifier signature") from exc
        if groups.get(c.leakage_group, regime) != regime:
            raise ValueError("leakage group spans declared regimes")
        used_sources.add(source)
        result[c.identity] = regime
        groups[c.leakage_group] = regime
    return result


def _worst_mix(gains: list[Fraction], radius: Fraction) -> tuple[Fraction, list[Fraction]]:
    """Exact worst expectation in a TV ball about the equal-regime mixture.

    Move at most radius probability mass from largest gains to smallest gains.
    Unlike a min-only diagnostic, this gives a declared distribution shift budget.
    No probability of a future regime is inferred.
    """
    n = len(gains)
    weights = [Fraction(1, n) for _ in gains]
    order = sorted(range(n), key=lambda i: (gains[i], i))
    low, high = 0, n-1
    remaining = radius
    while low < high and remaining and gains[order[low]] < gains[order[high]]:
        receiver, donor = order[low], order[high]
        move = min(remaining, 1-weights[receiver], weights[donor])
        weights[receiver] += move
        weights[donor] -= move
        remaining -= move
        if weights[receiver] == 1:
            low += 1
        if weights[donor] == 0:
            high -= 1
    return sum((g*w for g, w in zip(gains, weights, strict=True)), Fraction()), weights


def _stats(cases: list[Case], predicted: dict[tuple[str, str], Forecast],
           observed: dict[str, Outcome], baseline: str, candidate: str,
           policy: dict[str, Any]) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    groups: dict[str, list[tuple[int, int]]] = defaultdict(list)
    coverage: Counter[str] = Counter()
    confidence = policy["confidence_ppm"]
    for c in cases:
        a = predicted.get((c.identity, baseline))
        b = predicted.get((c.identity, candidate))
        pa = None if a is None else a.probability_ppm
        pb = None if b is None else b.probability_ppm
        coverage["baseline"] += pa is not None
        coverage["candidate"] += pb is not None
        if b is None:
            counts["MISSING_FORECAST"] += 1
        elif pb is None:
            counts["EXPLICIT_ABSTENTION"] += 1
        if c.identity not in observed:
            counts["MISSING_LABEL"] += 1
            continue
        y = observed[c.identity].value
        p0 = SCALE//2 if pa is None else pa
        p1 = SCALE//2 if pb is None else pb
        base_error, cand_error = (p0-y*SCALE)**2, (p1-y*SCALE)**2
        groups[c.leakage_group].append((base_error, cand_error))
        if cand_error > base_error:
            counts["WORSE_THAN_BASELINE"] += 1
        elif cand_error < base_error:
            counts["BETTER_THAN_BASELINE"] += 1
        else:
            counts["TIED_BASELINE"] += 1
        if pb is not None:
            if y == 0 and pb >= confidence:
                counts["HIGH_CONFIDENCE_FALSE_POSITIVE"] += 1
            if y == 1 and pb <= SCALE-confidence:
                counts["HIGH_CONFIDENCE_FALSE_NEGATIVE"] += 1
    n = len(cases)
    declared_groups = len({case.leakage_group for case in cases})
    flags = []
    if counts["MISSING_LABEL"]:
        flags.append("MISSING_LABELS")
    if declared_groups < policy["minimum_groups_per_regime"]:
        flags.append("INSUFFICIENT_GROUPS")
    if not n or any(coverage[m]*SCALE < n*policy["minimum_coverage_ppm"]
                    for m in ("baseline", "candidate")):
        flags.append("COVERAGE_SHORTFALL")
    gain: Fraction | None = None
    worst: Fraction | None = None
    leave_one: Fraction | None = None
    score: Fraction | None = None
    if not counts["MISSING_LABEL"] and declared_groups >= policy["minimum_groups_per_regime"]:
        group_gains = [Fraction(sum(a-b for a, b in v), len(v)*SCALE**2)
                       for v in groups.values()]
        gain = sum(group_gains, Fraction())/len(group_gains)
        worst = min(group_gains)
        # Worst result when one entire declared dependence group is removed.
        leave_one = (sum(group_gains, Fraction())-max(group_gains))/(len(group_gains)-1)
        score = sum((Fraction(sum(b for _, b in v), len(v)*SCALE**2)
                     for v in groups.values()), Fraction())/len(groups)
        if gain < Fraction(policy["minimum_gain_ppm"], SCALE):
            flags.append("MEAN_GAIN_SHORTFALL")
        if worst < Fraction(policy["minimum_worst_group_gain_ppm"], SCALE):
            flags.append("WORST_GROUP_SHORTFALL")
        if leave_one < Fraction(policy["minimum_gain_ppm"], SCALE):
            flags.append("LEAVE_ONE_GROUP_OUT_SHORTFALL")
    return {"cases": n, "declared_groups": declared_groups,
            "baseline_forecasts": coverage["baseline"], "candidate_forecasts": coverage["candidate"],
            "candidate_brier": _json_fraction(score), "paired_gain": _json_fraction(gain),
            "worst_group_gain": _json_fraction(worst), "worst_leave_one_group_out_gain":
            _json_fraction(leave_one), "failure_counts": dict(sorted(counts.items())),
            "flags": flags}


def qualify(policy: dict[str, Any], benchmark: dict[str, Any], evidence: dict[str, Any],
            classifications: list[dict[str, Any]], *, pin: str, as_of_ns: int) -> dict[str, Any]:
    cases, models = validate_plan(benchmark)
    roster = _policy(policy, pin, benchmark)
    integer(as_of_ns, 1, MAX_NS)
    _fields(evidence, {"forecasts", "outcomes"})
    if (not isinstance(evidence["forecasts"], list) or not isinstance(evidence["outcomes"], list)
            or len(evidence["forecasts"]) > len(cases)*len(models)
            or len(evidence["outcomes"]) > len(cases)):
        raise ValueError("regime benchmark evidence bound")
    forecasts = tuple(Forecast(**r) for r in evidence["forecasts"])
    outcomes = tuple(Outcome(**r) for r in evidence["outcomes"])
    checked = evaluate(benchmark, forecasts, outcomes, as_of_ns=as_of_ns)
    assigned = _classifications(classifications, policy, pin, {c.identity: c for c in cases},
                                set(checked["feature_sources"]) | set(checked["outcome_sources"]))
    predicted = {(f.case, f.model): f for f in forecasts}
    observed = {o.case: o for o in outcomes}
    baseline, candidate = benchmark["baseline"], policy["candidate"]
    rows = [{"regime": regime, **_stats([c for c in cases if assigned.get(c.identity) == regime],
                                        predicted, observed, baseline, candidate, policy)}
            for regime in roster]
    unknown = [c for c in cases if c.identity not in assigned]
    unclassified = _stats(unknown, predicted, observed, baseline, candidate, policy)
    flags = []
    if unknown:
        flags.append("MISSING_REGIME_CLASSIFICATION")
    if checked["label_count"] != len(cases):
        flags.append("MISSING_BENCHMARK_LABELS")
    if any(row["flags"] for row in rows):
        flags.append("AT_LEAST_ONE_REGIME_FAILED")
    gains = [row["paired_gain"] for row in rows]
    robust: Fraction | None = None
    nominal: Fraction | None = None
    mix: list[Fraction] = []
    if not unknown and all(g is not None for g in gains):
        values = [Fraction(g["numerator"], g["denominator"]) for g in gains]
        nominal = sum(values, Fraction())/len(values)
        robust, mix = _worst_mix(values, Fraction(policy["tv_radius_ppm"], SCALE))
        if robust < Fraction(policy["minimum_stressed_gain_ppm"], SCALE):
            flags.append("REGIME_MIX_STRESS_SHORTFALL")
    report = {"schema": "scorpion.regime-qualification-report.v1", "authority": "RESEARCH_ONLY",
              "as_of_ns": as_of_ns, "policy_sha256": pin,
              "benchmark_sha256": checked["report_sha256"],
              "classification_sha256": stable_hash(sorted(classifications,
                  key=lambda r: r["payload"]["case"])), "baseline": baseline, "candidate": candidate,
              "data_class": benchmark["data_class"], "registered_cases": len(cases),
              "classified_cases": len(assigned), "regimes": rows, "unclassified": unclassified,
              "equal_regime_gain": _json_fraction(nominal),
              "worst_tv_mix_gain": _json_fraction(robust),
              "worst_mix_weights": [_json_fraction(w) for w in mix], "flags": flags,
              "status": "REGIME_THRESHOLDS_MET_REVIEW_ONLY" if not flags
              else "REGIME_QUALIFICATION_FAILED_OR_INCOMPLETE",
              "regime_truth_verified": False, "source_authenticity_verified": False,
              "statistical_significance_verified": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False,
              "certifies_performance": False}
    return {**report, "report_sha256": stable_hash(report)}


REGISTRATION = "scorpion.regime-qualification-registration.v1"
FINALIZATION = "scorpion.regime-qualification-finalization.v1"
FINALIZE_INPUT = "scorpion.regime-qualification-finalize-input.v1"
HISTORY_INPUT = "scorpion.regime-qualification-history-input.v1"


def rules_digest(policy: dict[str, Any]) -> str:
    return stable_hash({k: v for k, v in policy.items()
                        if k not in ("benchmark_sha256", "frozen_ns")})


def register_policy(registration: dict[str, Any], learning_plan: dict[str, Any]) -> str:
    _fields(registration, {"schema", "authority", "learning_plan_sha256", "policy"})
    if (registration["schema"], registration["authority"], registration["learning_plan_sha256"]) != (
            REGISTRATION, "RESEARCH_ONLY", stable_hash(learning_plan)):
        raise ValueError("regime registration scope")
    policy = registration["policy"]
    benchmark = learning_plan["benchmark_plan"]
    validate_plan(benchmark)
    _policy(policy, stable_hash(policy), benchmark)
    if policy["candidate"] != learning_plan["candidate"]:
        raise ValueError("regime registration candidate")
    return rules_digest(policy)


def finalize(registration: dict[str, Any], learning_plan: dict[str, Any],
             result: dict[str, Any], classifications: list[dict[str, Any]], *,
             as_of_ns: int) -> dict[str, Any]:
    register_policy(registration, learning_plan)
    integer(as_of_ns, result["as_of_ns"], MAX_NS)
    if result["learning_plan_sha256"] != registration["learning_plan_sha256"]:
        raise ValueError("regime finalized learning mismatch")
    derived = qualify(registration["policy"], learning_plan["benchmark_plan"], result["evidence"],
                      classifications, pin=stable_hash(registration["policy"]),
                      as_of_ns=result["as_of_ns"])
    return {"schema": FINALIZATION, "authority": "RESEARCH_ONLY",
            "learning_plan_sha256": registration["learning_plan_sha256"],
            "registration_sha256": stable_hash(registration),
            "learning_result_sha256": result["report_sha256"],
            "as_of_ns": as_of_ns, "classifications": classifications, "qualification": derived}


def history(claim: str, plans: dict[str, dict[str, Any]], results: dict[str, dict[str, Any]],
            *, head: str, as_of_ns: int) -> dict[str, Any]:
    """Aggregate verified journal rows, never select only successful cohorts.

    Caller supplies all learning plans of the requested claim from a replayed
    journal. Missing regime registrations/finalizations block aggregate gains.
    """
    digest(claim)
    digest(head)
    integer(as_of_ns, 1, MAX_NS)
    counts: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    gains: list[Fraction] = []
    rows = []
    for pin in sorted(plans):
        result = results.get(pin)
        if result is None:
            status = "MISSING_REGIME_FINALIZATION"
        else:
            q = result["qualification"]
            status = q["status"]
            for row in q["regimes"]+[q["unclassified"]]:
                failures.update(row["failure_counts"])
            if q["worst_tv_mix_gain"] is not None:
                g = q["worst_tv_mix_gain"]
                gains.append(Fraction(g["numerator"], g["denominator"]))
        counts[status] += 1
        rows.append({"learning_plan_sha256": pin, "status": status,
                     "qualification_sha256": None if result is None
                     else result["qualification"]["report_sha256"]})
    complete = len(plans) >= 3 and len(gains) == len(plans)
    report = {"schema": "scorpion.regime-qualification-history.v1", "authority": "RESEARCH_ONLY",
              "claim_sha256": claim, "journal_head": head, "as_of_ns": as_of_ns,
              "registered_learning_cohorts": len(plans), "dispositions": dict(sorted(counts.items())),
              "failure_counts": dict(sorted(failures.items())), "rows": rows,
              "worst_cohort_stressed_gain": _json_fraction(min(gains) if complete else None),
              "equal_cohort_stressed_gain": _json_fraction(
                  sum(gains, Fraction())/len(gains) if complete else None),
              "status": "ALL_REGISTERED_COHORTS_MET_REVIEW_ONLY" if complete
              and counts["REGIME_THRESHOLDS_MET_REVIEW_ONLY"] == len(plans)
              else "REGIME_HISTORY_INCOMPLETE_OR_FAILED",
              "source_authenticity_verified": False, "certifies_performance": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}
