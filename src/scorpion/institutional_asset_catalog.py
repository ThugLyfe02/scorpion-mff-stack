"""Private inventory, claim reuse guidance and execution cohort learning, all pinned.

No commercial release, data license, model promotion or execution authority.
The inventory is derived from the verified archive in a single read transaction.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from typing import Any

from .institutional_asset_journal import _scan
from .institutional_execution_twin import _fraction
from .institutional_filings import MAX_NS
from .institutional_learning_rules import rules_digest, validate_learning_plan
from .market_asset_memory import _connect
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

MIN_COHORTS = 3
MIN_DISCLOSURE_COUNT = 5


def claim_status(path: Path, expected: str, proposed: dict[str, Any], *,
                 as_of_ns: int) -> dict[str, Any]:
    """A read-only planning diagnostic; actual admission enforces the same rules."""
    claim, benchmark = validate_learning_plan(proposed)
    integer(as_of_ns, 1, MAX_NS)
    clock = benchmark["declared_freeze_ns"]
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _, _, registry = _scan(db, expected)
    if as_of_ns < registry.last_clock or clock < as_of_ns:
        raise ValueError("claim query clock regression")
    latest = registry.claim_latest.get(claim)
    result = registry.learning_results.get(latest) if latest else None
    if latest is None:
        action = "UNSEEN_DECLARED_CLAIM"
    elif registry.claim_rules[claim] != rules_digest(proposed):
        action = "RULE_DRIFT_DENIED"
    elif result is None:
        action = "UNRESOLVED_COHORT_DENIED"
    elif clock < result["as_of_ns"]+proposed["cooldown_ns"]:
        action = "COOLDOWN_DENIED"
    else:
        action = "FRESH_EVIDENCE_REVALIDATION_REVIEW"
    report = {"schema": "scorpion.learning-claim-status.v1", "authority": "RESEARCH_ONLY",
              "journal_head": expected, "as_of_ns": as_of_ns, "claim_sha256": claim,
              "action": action, "last_disposition": None if result is None else result["disposition"],
              "last_result_sha256": None if result is None else result["report_sha256"],
              "earliest_revalidation_ns": None if result is None else
              result["as_of_ns"]+proposed["cooldown_ns"],
              "semantic_equivalence_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}


def execution_profile(path: Path, expected: str, *, model_revision: str, account_pin: str,
                      data_class: str, as_of_ns: int) -> dict[str, Any]:
    """Summarize strictly matched revision/account/class; retain incomplete cohorts.

    A signed external paper declaration is not live exchange execution. Equal
    cohort means avoid silently giving larger or more favorable sessions greater
    weight. All registered campaigns at the checkpoint remain in the denominator.
    """
    digest(model_revision)
    digest(account_pin)
    integer(as_of_ns, 1, MAX_NS)
    if data_class not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("execution profile evidence class")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _, _, registry = _scan(db, expected)
    if as_of_ns < registry.last_clock:
        raise ValueError("profile clock regression")
    counts: Counter[str] = Counter()
    distances: list[Fraction] = []
    points: list[Fraction] = []
    tallies: Counter[str] = Counter()
    for pin, entry in registry.execution_plans.items():
        plan = entry["plan"]["payload"]
        if (entry["model_revision_sha256"], entry["account_pin"], plan["data_class"]) != (
                model_revision, account_pin, data_class):
            continue
        counts["registered"] += 1
        tallies["planned_cases"] += len(plan["cases"])
        result = registry.execution_results.get(pin)
        if result is None:
            counts["unresolved"] += 1
            continue
        tallies["observations"] += result["observations"]
        tallies["comparable"] += result["comparable"]
        distance = result["mean_sensitivity_distance"]
        point = result["mean_point_signed_error"]
        if distance is None:
            counts["incomplete"] += 1
        else:
            counts["complete"] += 1
            distances.append(Fraction(distance["numerator"], distance["denominator"]))
            if point is not None:
                points.append(Fraction(point["numerator"], point["denominator"]))
    complete = counts["registered"] >= MIN_COHORTS and counts["complete"] == counts["registered"]
    report = {"schema": "scorpion.execution-learning-profile.v1", "authority": "RESEARCH_ONLY",
              "as_of_ns": as_of_ns, "journal_head": expected, "data_class": data_class,
              "model_revision_sha256": model_revision, "account_pin": account_pin,
              "registered_cohorts": counts["registered"], "complete_cohorts": counts["complete"],
              "unresolved_cohorts": counts["unresolved"], "incomplete_cohorts": counts["incomplete"],
              "planned_cases": tallies["planned_cases"], "observed_cases": tallies["observations"],
              "comparable_cases": tallies["comparable"],
              "equal_cohort_mean_sensitivity_distance":
              _fraction(sum(distances, Fraction())/len(distances)) if complete else None,
              "equal_cohort_mean_point_signed_error": _fraction(sum(points, Fraction())/len(points))
              if complete and len(points) == counts["registered"] else None,
              "status": "COMPLETE_DECLARED_DIAGNOSTIC" if complete else "ABSTAIN_INCOMPLETE",
              "empirical_market_fills_verified": False, "broker_authenticity_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "certifies_performance": False}
    return {**report, "report_sha256": stable_hash(report)}


def catalog(path: Path, expected: str, *, as_of_ns: int) -> dict[str, Any]:
    """Fixed internal diligence coverage by evidence class, no raw records or IDs.

    Suppressed small-cell tables are not a differential privacy guarantee; no
    external client release is permitted by this function.
    """
    integer(as_of_ns, 1, MAX_NS)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        count, size, registry = _scan(db, expected)
    if as_of_ns < registry.last_clock:
        raise ValueError("catalog clock regression")
    counts: dict[str, Counter[str]] = {}
    for pin, plan in registry.learning_plans.items():
        category = plan["benchmark_plan"]["data_class"]
        row = counts.setdefault(category, Counter())
        row["registered"] += 1
        result = registry.learning_results.get(pin)
        row["resolved"] += result is not None
    execution: dict[str, Counter[str]] = {}
    for pin, entry in registry.execution_plans.items():
        category = entry["plan"]["payload"]["data_class"]
        row = execution.setdefault(category, Counter())
        row["registered"] += 1
        row["resolved"] += pin in registry.execution_results
    # Suppress the complete cell if either remainder is small; exact
    # per-category evidence counts remain private, not a commercial claim.
    def coverage(rows: dict[str, Counter[str]]) -> list[dict[str, Any]]:
        output = []
        for category, row in sorted(rows.items()):
            total, known = row["registered"], row["resolved"]
            hidden = total < MIN_DISCLOSURE_COUNT or any(
                0 < n < MIN_DISCLOSURE_COUNT for n in (known, total-known))
            output.append({"data_class": category, "coverage": None if hidden else {
                           "registered": total, "resolved": known, "unresolved": total-known}})
        return output

    report = {"schema": "scorpion.institutional-asset-catalog.v1",
              "authority": "PRIVATE_DILIGENCE_ONLY",
              "as_of_ns": as_of_ns, "journal_head": expected, "archive_entries": count,
              "archive_canonical_bytes": size, "dna_windows": registry.windows,
              "research_coverage": coverage(counts), "execution_coverage": coverage(execution),
              "external_release_authorized": False, "data_redistribution_authorized": False,
              "source_authenticity_verified": False, "certifies_performance": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}


def execution_regime_profile(path: Path, expected: str, *, model_revision: str,
                             account_pin: str, data_class: str,
                             as_of_ns: int) -> dict[str, Any]:
    """Fixed execution-context strata, not inferred market volatility regimes.

    Separate mode, instrument, side and configured delay bucket. Use all signed
    planned cases, including missing/rejected cases. No custom filters or
    post-hoc bucket choices. Incomplete account-level reconciliation blocks
    every stratum in the associated campaign.
    """
    digest(model_revision)
    digest(account_pin)
    integer(as_of_ns, 1, MAX_NS)
    if data_class not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("execution profile evidence class")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _, _, registry = _scan(db, expected)
    if as_of_ns < registry.last_clock:
        raise ValueError("profile clock regression")
    strata: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for pin, entry in registry.execution_plans.items():
        plan = entry["plan"]["payload"]
        if (entry["model_revision_sha256"], entry["account_pin"], plan["data_class"]) != (
                model_revision, account_pin, data_class):
            continue
        result = registry.execution_results.get(pin)
        observed = {} if result is None else {r["case"]: r for r in result["rows"]}
        campaign: dict[tuple[str, str, str, str], list[Fraction | None]] = {}
        for planned in plan["cases"]:
            scenario = planned["scenario"]
            delay = scenario["delay_ns"]
            bucket = ("SUB_MILLISECOND" if delay < 10**6 else
                      "MILLISECOND_TO_100MS" if delay < 10**8 else "100MS_OR_MORE")
            key = (scenario["instrument"], planned["mode"], scenario["side"], bucket)
            row = observed.get(scenario["identity"])
            distance = None if row is None else row["distance_from_sensitivity_fraction"]
            error = None if distance is None else Fraction(
                distance["numerator"], distance["denominator"])
            campaign.setdefault(key, []).append(error)
        for key, errors in campaign.items():
            numeric = [e for e in errors if e is not None]
            complete = (result is not None and len(numeric) == len(errors)
                        and "DECLARED_ACCOUNT_NOT_FLAT" not in result["blockers"])
            strata.setdefault(key, []).append({
                "planned_cases": len(errors), "comparable_cases": len(numeric),
                "complete": complete, "mean": sum(numeric, Fraction())/len(numeric)
                if complete else None})
    rows = []
    for key, campaigns in sorted(strata.items()):
        complete_count = sum(c["complete"] for c in campaigns)
        # Each cohort must contribute comparable evidence; no single-session
        # sample can dominate the reported mean. Low-count strata abstain.
        ready = (len(campaigns) >= MIN_COHORTS and complete_count == len(campaigns)
                 and sum(c["planned_cases"] for c in campaigns) >= MIN_DISCLOSURE_COUNT)
        means = [c["mean"] for c in campaigns if c["mean"] is not None]
        rows.append({"instrument": key[0], "mode": key[1], "side": key[2],
                     "configured_delay_bucket": key[3], "cohorts": len(campaigns),
                     "complete_cohorts": complete_count,
                     "planned_cases": sum(c["planned_cases"] for c in campaigns),
                     "comparable_cases": sum(c["comparable_cases"] for c in campaigns),
                     "equal_cohort_mean_distance":
                     _fraction(sum(means, Fraction())/len(means)) if ready else None,
                     "status": "COMPLETE_DECLARED_DIAGNOSTIC" if ready else "ABSTAIN_INCOMPLETE"})
    report = {"schema": "scorpion.execution-regime-profile.v1", "authority": "RESEARCH_ONLY",
              "journal_head": expected, "as_of_ns": as_of_ns, "data_class": data_class,
              "model_revision_sha256": model_revision, "account_pin": account_pin,
              "strata": rows, "market_regime_verified": False, "empirical_fills_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_redistribution": False, "authorizes_model_promotion": False,
              "certifies_performance": False}
    return {**report, "report_sha256": stable_hash(report)}
