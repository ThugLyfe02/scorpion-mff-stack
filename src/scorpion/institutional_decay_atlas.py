"""Scheduled ensemble surveillance and group-weighted blind-spot attribution.

A durable policy fixes the reference cohorts, future calendar slots and alarm
rules before their outcomes. No post-hoc cohort selection or causal inference.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from typing import Any

from . import institutional_ensemble as ensemble
from .execution_meta_labels import _fields
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

POLICY = "scorpion.ensemble-decay-policy.v1"
INPUT = "scorpion.ensemble-decay-atlas-input.v1"
BUCKETS = ("ACCEPTED", "DISAGREEMENT", "MISSING_MEMBER", "MISSING_BASELINE")
MAX_SLOTS = 16
MAX_REFERENCES = 8


def _frac(row: dict[str, int]) -> Fraction:
    return Fraction(row["numerator"], row["denominator"])


def _mean(rows: list[Fraction]) -> Fraction:
    return sum(rows, Fraction())/len(rows)


def _scope(plans: dict[str, dict[str, Any]], claim: str) -> list[tuple[str, dict[str, Any]]]:
    return sorted(((pin, plan) for pin, plan in plans.items() if ensemble.validate(plan)[0] == claim),
                  key=lambda item: (item[1]["benchmark"]["declared_freeze_ns"], item[0]))


def register(policy: dict[str, Any], plans: dict[str, dict[str, Any]],
             results: dict[str, dict[str, Any]]) -> tuple[str, int, int]:
    _fields(policy, {"schema", "authority", "claim_sha256", "frozen_ns", "reference_pins",
                     "slot_ns", "slot_count", "minimum_groups_per_bucket",
                     "maximum_gain_decline_ppm", "max_reference_age_ns"})
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
        raise ValueError("decay policy scope")
    claim = digest(policy["claim_sha256"])
    freeze = integer(policy["frozen_ns"], 1, MAX_NS)
    slot_ns = integer(policy["slot_ns"], 1, ensemble.MAX_AGE)
    slots = integer(policy["slot_count"], 2, MAX_SLOTS)
    end = integer(freeze+slot_ns*slots, freeze+1, MAX_NS)
    age = integer(policy["max_reference_age_ns"], 1, ensemble.MAX_AGE)
    integer(policy["minimum_groups_per_bucket"], 5, 2048)
    integer(policy["maximum_gain_decline_ppm"], 0, 2*SCALE)
    refs = policy["reference_pins"]
    if not isinstance(refs, list) or not 2 <= len(refs) <= MAX_REFERENCES:
        raise ValueError("decay reference roster")
    if len(set(digest(pin) for pin in refs)) != len(refs):
        raise ValueError("decay duplicate reference")
    # Require latest consecutive registered campaigns, including failures and
    # unresolved ones. Operators cannot hand-pick historical winners.
    history = [(pin, p) for pin, p in _scope(plans, claim)
               if p["benchmark"]["declared_freeze_ns"] <= freeze]
    if refs != [pin for pin, _ in history[-len(refs):]]:
        raise ValueError("decay references must be latest consecutive campaigns")
    for pin in refs:
        result = results.get(pin)
        if (result is None or result["status"] != "ENSEMBLE_THRESHOLDS_MET_REVIEW_ONLY"
                or not 0 <= freeze-result["as_of_ns"] <= age):
            raise ValueError("decay reference incomplete, unqualified or stale")
    return claim, freeze, end


def _profile(plan: dict[str, Any], result: dict[str, Any]) -> dict[str, Any] | None:
    """Every case has weight 1/(number of groups * cases in its group).

    This makes stratum contributions sum exactly to the full benchmark score,
    even when a leakage group contains multiple distinct forecast conditions.
    """
    _, cases, models = ensemble.validate(plan)
    evidence = result["evidence"]
    observed = {r["case"]: r["value"] for r in evidence["outcomes"]}
    predicted = {(r["case"], r["model"]): r["probability_ppm"] for r in evidence["forecasts"]}
    groups = Counter(c.leakage_group for c in cases)
    if len(observed) != len(cases) or len(groups) < 5:
        return None
    weights = {r["model"]: r["weight_ppm"] for r in plan["members"]}
    baseline = plan["benchmark"]["baseline"]
    neutral = Fraction(1, 2)
    mass: dict[str, Fraction] = defaultdict(Fraction)
    gains: dict[str, Fraction] = defaultdict(Fraction)
    base_losses: dict[str, Fraction] = defaultdict(Fraction)
    ensemble_losses: dict[str, Fraction] = defaultdict(Fraction)
    support: dict[str, set[str]] = defaultdict(set)
    failure: dict[str, dict[str, Fraction]] = defaultdict(lambda: defaultdict(Fraction))
    for case in cases:
        ident = case.identity
        y = observed[ident]
        p = {m: predicted.get((ident, m)) for m in models}
        probabilities = {m: neutral if v is None else Fraction(v, SCALE) for m, v in p.items()}
        members = [probabilities[m] for m in weights]
        bucket = ("MISSING_MEMBER" if any(p[m] is None for m in weights)
                  else "DISAGREEMENT" if (max(members)-min(members))*SCALE >
                  plan["max_disagreement_ppm"] else "ACCEPTED")
        combined = (sum((probabilities[m]*w for m, w in weights.items()), Fraction())/SCALE
                    if bucket == "ACCEPTED" else neutral)
        if p[baseline] is None:
            bucket = "MISSING_BASELINE"
        weight = Fraction(1, len(groups)*groups[case.leakage_group])
        base_error = (probabilities[baseline]-y)**2
        combined_error = (combined-y)**2
        mass[bucket] += weight
        gains[bucket] += weight*(base_error-combined_error)
        base_losses[bucket] += weight*base_error
        ensemble_losses[bucket] += weight*combined_error
        support[bucket].add(case.leakage_group)
        for m in weights:
            failure[m][case.leakage_group] += ((probabilities[m]-y)**2-base_error)
    total_base = sum(base_losses.values(), Fraction())
    total_ensemble = sum(ensemble_losses.values(), Fraction())
    expected = _frac(result["equal_group_brier"])
    base_row = next(r for r in result["reference_comparisons"] if r["reference"] == baseline)
    if total_ensemble != expected or total_base-total_ensemble != _frac(
            base_row["metrics"]["equal_group_brier_gain"]):
        raise ValueError("decay profile does not reconcile to ensemble")
    cofailures = []
    members_ids = sorted(weights)
    for i, left in enumerate(members_ids):
        for right in members_ids[i+1:]:
            a = {g for g, loss in failure[left].items() if loss > 0}
            b = {g for g, loss in failure[right].items() if loss > 0}
            cofailures.append({"models": [left, right], "shared_worse_groups": len(a & b),
                               "union_worse_groups": len(a | b),
                               "shared_failure_jaccard": _json_fraction(
                                   Fraction(len(a & b), len(a | b)) if a | b else None)})
    return {"mass": {b: mass[b] for b in BUCKETS}, "gain": {b: gains[b] for b in BUCKETS},
            "support": {b: len(support[b]) for b in BUCKETS},
            "baseline_loss": total_base, "ensemble_loss": total_ensemble,
            "total_gain": total_base-total_ensemble, "cofailures": cofailures}


def _reference(profiles: list[dict[str, Any]]) -> dict[str, Any]:
    return {"mass": {b: _mean([p["mass"][b] for p in profiles]) for b in BUCKETS},
            "gain": {b: _mean([p["gain"][b] for p in profiles]) for b in BUCKETS},
            # Reference support must hold within every occupied cohort.
            "support": {b: min((p["support"][b] for p in profiles if p["mass"][b]), default=0)
                        for b in BUCKETS},
            **{k: _mean([p[k] for p in profiles])
               for k in ("baseline_loss", "ensemble_loss", "total_gain")}}


def _attribution(ref: dict[str, Any], cur: dict[str, Any], minimum: int) -> dict[str, Any]:
    rows = []
    total_mix = Fraction()
    total_within = Fraction()
    decomposable = True
    for b in BUCKETS:
        w0, w1 = ref["mass"][b], cur["mass"][b]
        g0, g1 = ref["gain"][b], cur["gain"][b]
        supported = ((not w0 and not w1) or
                     (w0 and w1 and min(ref["support"][b], cur["support"][b]) >= minimum))
        mix = within = None
        if w0 or w1:
            if supported:
                v0, v1 = g0/w0, g1/w1
                # Symmetric algebraic decomposition, not a causal attribution.
                mix = (w1-w0)*(v0+v1)/2
                within = (v1-v0)*(w0+w1)/2
                total_mix += mix
                total_within += within
            else:
                decomposable = False
        rows.append({"bucket": b, "reference_mass": _json_fraction(w0),
                     "current_mass": _json_fraction(w1),
                     "reference_groups_per_occupied_cohort_min": ref["support"][b],
                     "current_groups": cur["support"][b],
                     "gain_change_contribution": _json_fraction(g1-g0),
                     "mix_change": _json_fraction(mix),
                     "within_bucket_change": _json_fraction(within),
                     "status": ("ABSENT_BOTH" if not w0 and not w1 else
                                "COMMON_SUPPORT" if supported else "SUPPORT_GAP")})
    change = cur["total_gain"]-ref["total_gain"]
    base_change = cur["baseline_loss"]-ref["baseline_loss"]
    ensemble_change = cur["ensemble_loss"]-ref["ensemble_loss"]
    if change != base_change-ensemble_change or (
            decomposable and change != total_mix+total_within):
        raise ValueError("decay attribution reconciliation")
    # Largest adverse contribution first. The ranking is descriptive, not a trade or cost budget.
    opportunities = sorted((r for r in rows if _frac(r["gain_change_contribution"]) < 0),
                           key=lambda r: (_frac(r["gain_change_contribution"]), r["bucket"]))
    return {"buckets": rows, "paired_gain_change": _json_fraction(change),
            "baseline_brier_change": _json_fraction(base_change),
            "ensemble_brier_change": _json_fraction(ensemble_change),
            "mix_change": _json_fraction(total_mix if decomposable else None),
            "within_bucket_change": _json_fraction(total_within if decomposable else None),
            "common_support_complete": decomposable,
            "blind_spot_review_order": [r["bucket"] for r in opportunities],
            "causal_effect_verified": False}


def assess(policy: dict[str, Any], plans: dict[str, dict[str, Any]],
           results: dict[str, dict[str, Any]], *, head: str, as_of_ns: int) -> dict[str, Any]:
    """Evaluate all elapsed slots; later-arriving results cannot repair missed slots."""
    digest(head)
    claim, freeze, end = register(policy, plans, results)
    integer(as_of_ns, freeze, MAX_NS)
    reference_profiles = []
    for pin in policy["reference_pins"]:
        profile = _profile(plans[pin], results[pin])
        if profile is None:
            raise ValueError("decay reference score unavailable")
        reference_profiles.append(profile)
    ref = _reference(reference_profiles)
    ref_gain = ref["total_gain"]
    history = _scope(plans, claim)
    rows = []
    missed = False
    alarm = False
    first_cross = None
    for i in range(policy["slot_count"]):
        start = freeze+i*policy["slot_ns"]
        stop = start+policy["slot_ns"]
        if as_of_ns < stop:
            break
        selected = [(pin, p) for pin, p in history
                    if start < p["benchmark"]["declared_freeze_ns"] <= stop]
        row: dict[str, Any] = {"slot": i+1, "start_exclusive_ns": start, "end_inclusive_ns": stop,
                               "campaign_pins": [pin for pin, _ in selected],
                               "gain": None, "attribution": None, "cofailures": None,
                               "half_reference_gain_or_less": None, "flags": []}
        if len(selected) != 1:
            row["flags"].append("MISSING_OR_AMBIGUOUS_CAMPAIGN")
        else:
            pin, plan = selected[0]
            result = results.get(pin)
            if result is None or result["as_of_ns"] > stop:
                row["flags"].append("NOT_FINALIZED_BY_SLOT_END")
            else:
                profile = _profile(plan, result)
                if profile is None:
                    row["flags"].append("INCOMPLETE_LABELS_OR_GROUPS")
                else:
                    gain = profile["total_gain"]
                    row["result_sha256"] = result["report_sha256"]
                    row["gain"] = _json_fraction(gain)
                    row["attribution"] = _attribution(
                        ref, profile, policy["minimum_groups_per_bucket"])
                    row["cofailures"] = profile["cofailures"]
                    if not row["attribution"]["common_support_complete"]:
                        row["flags"].append("BLIND_SPOT_COMMON_SUPPORT_GAP")
                    if result["status"] != "ENSEMBLE_THRESHOLDS_MET_REVIEW_ONLY":
                        row["flags"].append("ENSEMBLE_THRESHOLD_FAILURE")
                        alarm = True
                    if ref_gain-gain > Fraction(policy["maximum_gain_decline_ppm"], SCALE):
                        row["flags"].append("GAIN_DECLINE")
                        alarm = True
                    if ref_gain > 0:
                        row["half_reference_gain_or_less"] = gain <= ref_gain/2
                        if row["half_reference_gain_or_less"] and first_cross is None:
                            first_cross = i+1
                            alarm = True
        if row["gain"] is None:
            missed = True
        rows.append(row)
    # First observed threshold crossing, not an estimated continuous half-life.
    # A missing earlier observation precludes any complete-prefix statement.
    complete_prefix = first_cross is not None and all(
        row["gain"] is not None for row in rows[:first_cross])
    result = {"schema": "scorpion.ensemble-decay-atlas.v1", "authority": "RESEARCH_ONLY",
              "policy_sha256": stable_hash(policy), "claim_sha256": claim, "journal_head": head,
              "as_of_ns": as_of_ns, "reference_pins": policy["reference_pins"],
              "reference_gain": _json_fraction(ref_gain), "slots_elapsed": len(rows),
              "slots_planned": policy["slot_count"], "monitor_end_ns": end, "rows": rows,
              "first_observed_half_gain_slot": first_cross,
              "half_gain_prefix_complete": complete_prefix, "continuous_half_life_estimated": False,
              "status": ("DEGRADATION_REVIEW_REQUIRED" if alarm else "INCOMPLETE_MONITOR"
                         if missed or len(rows) != policy["slot_count"] or ref_gain <= 0
                         else "BLIND_SPOT_REVIEW_REQUIRED" if any(r["flags"] for r in rows)
                         else "NO_THRESHOLD_BREACH_OBSERVED"),
              "source_authenticity_verified": False, "statistical_significance_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "authorizes_spending": False}
    return {**result, "report_sha256": stable_hash(result)}
