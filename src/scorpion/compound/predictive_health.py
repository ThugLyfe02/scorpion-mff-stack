"""Prospectively enrolled, campaign-block predictive deterioration surveillance.

A monitor is independent of the forecasting worker and cannot change its model,
holdout selection or permissions. Evidence is descriptive, not a sequential
significance test: dependent market sessions are deliberately not treated as
independent trials. Complete enrollment and chronological settlement matter.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import predictive_trials as trials
from .execution_trials import _campaign_records, _scope
from .ledger import Event, IntegrityError, Lake, Record, digest, utc

SOURCE = "prospective-predictive-health-v1"
MIN_COVERAGE = 0.90
MIN_SESSIONS = 5
MIN_MATCHED = 60
REPEATED_FAILURES = 2
AUTHORITY = {"execution_authority": False, "promotion_authority": False}


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.predictive-health.v1",
        "code_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "min_coverage": MIN_COVERAGE,
        "min_sessions": MIN_SESSIONS,
        "min_matched": MIN_MATCHED,
        "repeated_failures": REPEATED_FAILURES,
        "unit": "CHRONOLOGICAL_NONOVERLAPPING_REGISTERED_CAMPAIGN",
        "bounds": "MODELLED_SESSION_BALANCED_IDENTIFICATION_NOT_CONFIDENCE_INTERVAL",
        "authority": "ADVISORY_RESEARCH_ONLY",
    }


def _records(lake: Lake) -> tuple[list[Record], list[Record]]:
    records = lake.records(kind="RESEARCH")
    return (
        [r for r in records if r.body["source"] == trials.SOURCE],
        [r for r in records if r.body["source"] == SOURCE],
    )


def _append(
    lake: Lake,
    key: str,
    subject: str,
    payload: dict[str, Any],
    *,
    now: datetime | None,
    deadline: str | None = None,
    earliest: str | None = None,
) -> Record:
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone()
        if row is not None:
            record = Lake._record(row)
            if record.body["payload"] != payload or record.body["subject"] != subject:
                raise IntegrityError("predictive health identity changed")
            return record
        stamp = utc(now or datetime.now(UTC))
        if (deadline is not None and stamp >= deadline) or (
            earliest is not None and stamp < earliest
        ):
            raise IntegrityError("predictive health append outside causal window")
        identity = Lake._insert(
            db,
            Event("RESEARCH", SOURCE, key, subject, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (identity,)).fetchone()
        db.commit()
        if row is None:
            raise IntegrityError("predictive health append missing")
        return Lake._record(row)


def _enrollment(plan: Record) -> dict[str, Any]:
    p = plan.body["payload"]
    return {
        "recipe": recipe(),
        "scope_hash": p["scope_hash"],
        "prediction_recipe_hash": digest(p["recipe"]),
        "prediction_plan_id": plan.event_id,
        "holdout": p["holdout"],
        "interval": p["interval"],
        **AUTHORITY,
    }


def _assessment(
    enrollment: Record,
    plan: Record,
    score: Record,
    earlier: list[Record],
) -> dict[str, Any]:
    p, s = enrollment.body["payload"], score.body["payload"]
    m = s["metrics"]
    if s["plan_id"] != plan.event_id or s["holdout"] != p["holdout"]:
        raise IntegrityError("health score linkage mismatch")
    reasons: set[str] = set()
    adverse: set[str] = set()
    if plan.body["payload"]["discovery"]["model"] is None:
        reasons.add("NO_FROZEN_MODEL")
    if m["direction_coverage"] < MIN_COVERAGE:
        reasons.add("DIRECTION_COVERAGE_DEFICIT")
    if m["execution_coverage"] < MIN_COVERAGE:
        reasons.add("EXECUTION_COVERAGE_DEFICIT")
    if not s["direction_gates"]["observation_liveness"]:
        reasons.add("OBSERVATION_LIVENESS_DEFICIT")
    if (
        m["matched_direction"] < MIN_MATCHED
        or m["matched_direction_sessions"] < MIN_SESSIONS
        or m["matched_execution_sessions"] < MIN_SESSIONS
    ):
        reasons.add("INSUFFICIENT_SESSION_SUPPORT")
    metrics = {
        "RAW_DIRECTION": ("raw_lower", "raw_upper"),
        "NEUTRAL_DIRECTION": ("neutral_lower", "neutral_upper"),
        "MODELED_EXECUTION": ("execution_lower_bps", "execution_upper_bps"),
        "MODELED_POLICY_VALUE": ("policy_value_lower_bps", "policy_value_upper_bps"),
    }
    bounds = {}
    for name, (lower, upper) in metrics.items():
        lo, hi = m[lower], m[upper]
        bounds[name] = [lo, hi]
        if hi is not None and hi < 0:
            adverse.add(name + "_UPPER_BOUND_NEGATIVE")
        elif lo is None or lo <= 0:
            reasons.add(name + "_BENEFIT_UNRESOLVED")
    if s["status"] != "JOINT_DESCRIPTIVE_REPLICATION_MET":
        reasons.add("JOINT_REPLICATION_GATES_NOT_MET")
    if not 0.10 <= m["issued_fraction"] < 1.0:
        reasons.add("DEGENERATE_SELECTIVITY")
    # Negative upper bounds mean even favorable resolutions of missing cells
    # cannot make the *observed capped cohort* positive. Not a future-loss claim.
    previous = earlier[-1] if earlier else None
    same_failure = set(previous.body["payload"]["adverse_reasons"]) & adverse if previous else set()
    streaks = {
        reason: 1
        + (
            previous.body["payload"]["adverse_streaks"].get(reason, 0)
            if previous and reason in same_failure
            else 0
        )
        for reason in sorted(adverse)
    }
    if adverse or any("DEFICIT" in r for r in reasons):
        disposition = "RESEARCH_QUARANTINE_REVIEW"
    elif reasons:
        disposition = "RESEARCH_WATCH"
    else:
        disposition = "DESCRIPTIVE_HEALTHY"
    repeated = sorted(r for r, n in streaks.items() if n >= REPEATED_FAILURES)
    # Registry-independent fingerprints accumulate failure memory without
    # leaking instruments, signals, or raw market data in the evidence room.
    signatures = [
        digest([p["scope_hash"], p["prediction_recipe_hash"], r]) for r in sorted(reasons | adverse)
    ]
    return {
        "enrollment_id": enrollment.event_id,
        "prediction_plan_id": plan.event_id,
        "prediction_result_id": score.event_id,
        "prediction_result_digest": score.digest,
        "holdout": p["holdout"],
        "scope_hash": p["scope_hash"],
        "prediction_recipe_hash": p["prediction_recipe_hash"],
        "interval": p["interval"],
        "model_hash": s["model_hash"],
        "previous_assessment_id": previous.event_id if previous else None,
        "status": disposition,
        "reasons": sorted(reasons),
        "adverse_reasons": sorted(adverse),
        "adverse_streaks": streaks,
        "repeated_failures": repeated,
        "failure_signatures": signatures,
        "recommendation": (
            "INDEPENDENT_ROOT_CAUSE_AND_FRESH_HOLDOUT_REQUIRED"
            if repeated
            else "INVESTIGATE_NO_PROMOTION"
            if disposition != "DESCRIPTIVE_HEALTHY"
            else "CONTINUE_SHADOW_OBSERVATION"
        ),
        "session_bounds": bounds,
        "direction_coverage": m["direction_coverage"],
        "execution_coverage": m["execution_coverage"],
        "sessions": m["sessions"],
        "opportunities": m["opportunities"],
        "issued_fraction": m["issued_fraction"],
        "receipt_ids_hash": s["receipt_ids_hash"],
        "statistical_significance_claim": False,
        "actual_fill_claim": False,
        **AUTHORITY,
    }


def inventory(predictions: list[Record], records: list[Record]) -> dict[str, Any]:
    plans = {r.event_id: r for r in predictions if r.body["source_id"].startswith("plan:")}
    scores = {r.event_id: r for r in predictions if r.body["source_id"].startswith("score:")}
    enrollments: dict[str, Record] = {}
    assessed: set[str] = set()
    per_scope: dict[tuple[str, str], list[Record]] = defaultdict(list)
    failures: Counter[str] = Counter()
    for r in records:
        p = r.body["payload"]
        key = r.body["source_id"]
        plan = plans.get(p["prediction_plan_id"])
        if plan is None or not plan.seq < r.seq or r.body["subject"] != p["holdout"]:
            raise IntegrityError("unlinked predictive health event")
        group = (p["scope_hash"], p["prediction_recipe_hash"])
        if key == "enroll:" + p["holdout"]:
            if (
                p != _enrollment(plan)
                or r.ingested >= p["interval"][0]
                or r.ingested < plan.ingested
                or p["holdout"] in enrollments
            ):
                raise IntegrityError("invalid predictive health enrollment")
            enrollments[p["holdout"]] = r
        elif key == "assess:" + p["holdout"]:
            enrollment = enrollments.get(p["holdout"])
            score = scores.get(p["prediction_result_id"])
            earlier = per_scope[group]
            if (
                enrollment is None
                or score is None
                or not enrollment.seq < score.seq < r.seq
                or r.ingested < score.ingested
                or p["holdout"] in assessed
                or (earlier and earlier[-1].body["payload"]["interval"][1] > p["interval"][0])
                or any(
                    e.body["payload"]["scope_hash"] == group[0]
                    and e.body["payload"]["prediction_recipe_hash"] == group[1]
                    and e.body["payload"]["interval"][0] < p["interval"][0]
                    and rid not in assessed
                    for rid, e in enrollments.items()
                )
                or p != _assessment(enrollment, plan, score, earlier)
            ):
                raise IntegrityError("invalid predictive health assessment")
            assessed.add(p["holdout"])
            earlier.append(r)
            failures.update(p["failure_signatures"])
        else:
            raise IntegrityError("unknown predictive health event")
    return {
        "recipe": recipe(),
        "enrolled": len(enrollments),
        "assessed": len(assessed),
        "pending": len(enrollments) - len(assessed),
        "unmonitored_prediction_plans": len(plans) - len(enrollments),
        "failure_memory": [{"signature": k, "occurrences": v} for k, v in sorted(failures.items())],
        "scopes": [
            {
                "scope_hash": g[0],
                "prediction_recipe_hash": g[1],
                "campaigns": len(v),
                "latest": v[-1].body["payload"],
            }
            for g, v in sorted(per_scope.items())
            if v
        ],
        **AUTHORITY,
    }


def run_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    """Enroll before market observation; independently reproduce settled trials."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid health batch")
    lake.verify()
    stamp = utc(now or datetime.now(UTC))
    predictions, records = _records(lake)
    inventory(predictions, records)
    regs, reports = _campaign_records(lake)
    plans = {
        r.body["payload"]["holdout"]: r
        for r in predictions
        if r.body["source_id"].startswith("plan:")
    }
    enrolled = {
        r.body["payload"]["holdout"]: r for r in records if r.body["source_id"].startswith("enroll:")
    }
    assessed = {
        r.body["payload"]["holdout"]: r for r in records if r.body["source_id"].startswith("assess:")
    }
    added = processed = 0
    order = sorted(plans, key=lambda rid: (plans[rid].body["payload"]["interval"][0], rid))
    for rid in order:
        plan = plans[rid]
        p = plan.body["payload"]
        if rid in enrolled or stamp >= p["interval"][0] or added >= limit:
            continue
        if rid not in regs or p["scope_hash"] != _scope(regs[rid]):
            raise IntegrityError("health registration scope mismatch")
        enrollment = _append(
            lake,
            "enroll:" + rid,
            rid,
            _enrollment(plan),
            now=now,
            deadline=p["interval"][0],
            earliest=plan.ingested,
        )
        enrolled[rid] = enrollment
        added += 1
    blocked: set[tuple[str, str]] = set()
    for rid in order:
        if rid not in enrolled or rid in assessed:
            continue
        p = enrolled[rid].body["payload"]
        group = (p["scope_hash"], p["prediction_recipe_hash"])
        if group in blocked or processed >= limit:
            continue
        if rid not in reports:
            blocked.add(group)
            continue
        score = trials.score(lake, rid, now=now)
        score_record = lake.get(score["result_id"])
        earlier = sorted(
            (
                r
                for r in assessed.values()
                if (r.body["payload"]["scope_hash"], r.body["payload"]["prediction_recipe_hash"])
                == group
            ),
            key=lambda r: r.body["payload"]["interval"][0],
        )
        if earlier and earlier[-1].body["payload"]["interval"][1] > p["interval"][0]:
            raise IntegrityError("overlapping or nonchronological monitored campaigns")
        body = _assessment(enrolled[rid], plans[rid], score_record, earlier)
        new = _append(lake, "assess:" + rid, rid, body, now=now, earliest=score_record.ingested)
        assessed[rid] = new
        processed += 1
    predictions, records = _records(lake)
    return {"new_enrollments": added, "new_assessments": processed, **inventory(predictions, records)}
