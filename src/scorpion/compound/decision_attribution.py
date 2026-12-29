"""Prospectively registered decomposition of modeled shadow-decision economics.

A single delayed selective policy can look attractive against an equally slow
benchmark while losing to the earlier source decision. This audit compares all
three using the identical sealed opportunity cohort and fixed execution cells.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from itertools import product
from math import isfinite
from pathlib import Path
from statistics import mean
from typing import Any

from . import predictive_model as model
from . import predictive_trials as trials
from .execution_trials import CHAMPION, _campaign_records, _study
from .ledger import Event, IntegrityError, Lake, Record, digest, utc

SOURCE = "prospective-decision-attribution-v1"
CAP = 50.0
AUTHORITY = {"execution_authority": False, "promotion_authority": False}
METRICS = (
    "fast_value",
    "delayed_value",
    "selective_value",
    "delay_effect",
    "selection_effect",
    "joint_effect",
    "avoided_loss",
    "foregone_gain",
    "retrospective_regret",
)


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.decision-attribution.v1",
        "implementation_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "fast_cell": list(CHAMPION),
        "delayed_cell": list(trials.EXECUTION_CELL),
        "per_policy_cap_bps": CAP,
        "minimum_opportunities": 60,
        "minimum_sessions": 5,
        "minimum_joint_identification": 0.90,
        "unit": "EQUAL_SESSION_WEIGHTED_CAPPED_MODELED_POLICY_VALUE",
        "missingness": "JOINT_FEASIBLE_EXTREMA_NOT_SUM_OF_MARGINAL_BOUNDS",
        "authority": "RESEARCH_ONLY",
    }


def _values(value: float | None) -> tuple[float, ...]:
    if value is None:
        # Include the kink at zero for avoided/foregone/diagnostic regret.
        return (-CAP, 0.0, CAP)
    if not isfinite(value):
        raise IntegrityError("nonfinite execution mark")
    return (max(-CAP, min(CAP, value)),)


def effects(fast: float | None, slow: float | None, issued: bool | None) -> dict[str, list[float]]:
    """Sharp extrema of the explicitly capped, row-wise feasible outcomes."""
    scenarios = []
    for f, s, take in product(
        _values(fast), _values(slow), (False, True) if issued is None else (issued,)
    ):
        policy = s if take else 0.0
        scenarios.append(
            (
                f,
                s,
                policy,
                s - f,
                policy - s,
                policy - f,
                max(-s, 0.0) if not take else 0.0,
                max(s, 0.0) if not take else 0.0,
                max(s, 0.0) - policy,
            )
        )
    return {
        name: [min(x[i] for x in scenarios), max(x[i] for x in scenarios)]
        for i, name in enumerate(METRICS)
    }


def summarize(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    total = sum(b["opportunities"] for b in blocks)
    identified = sum(b["joint_identified"] for b in blocks)
    counts: Counter[str] = Counter()
    previous = ""
    for b in blocks:
        if (
            b["session"] <= previous
            or type(b["opportunities"]) is not int
            or not b["opportunities"] > 0
            or type(b["joint_identified"]) is not int
            or not 0 <= b["joint_identified"] <= b["opportunities"]
            or sum(b["decision_counts"].values()) != b["opportunities"]
            or any(type(v) is not int or v < 0 for v in b["decision_counts"].values())
            or set(b["bounds"]) != set(METRICS)
            or any(
                len(vals) != 2 or not -2 * CAP <= vals[0] <= vals[1] <= 2 * CAP
                for vals in b["bounds"].values()
            )
        ):
            raise IntegrityError("invalid attribution session block")
        previous = b["session"]
        counts.update(b["decision_counts"])
    bounds = {
        k: [mean(b["bounds"][k][i] for b in blocks) for i in (0, 1)] if blocks else None
        for k in METRICS
    }
    joint = bounds["joint_effect"]
    lower_sessions = [b["bounds"]["joint_effect"][0] for b in blocks]
    upper_sessions = [b["bounds"]["joint_effect"][1] for b in blocks]
    loso_lower = (
        (sum(lower_sessions) - max(lower_sessions)) / (len(blocks) - 1) if len(blocks) > 1 else None
    )
    loso_upper = (
        (sum(upper_sessions) - min(upper_sessions)) / (len(blocks) - 1) if len(blocks) > 1 else None
    )
    support = (
        total >= 60
        and len(blocks) >= 5
        and sum(b["joint_identified"] > 0 for b in blocks) >= 5
        and identified / total >= 0.90
    )
    status = (
        "INSUFFICIENT_JOINT_SUPPORT"
        if not support
        else "JOINT_MODELED_BENEFIT"
        if joint is not None and joint[0] > 0 and loso_lower is not None and loso_lower > 0
        else "JOINT_MODELED_DETERIORATION"
        if joint is not None and joint[1] < 0 and loso_upper is not None and loso_upper < 0
        else "JOINT_EFFECT_UNRESOLVED"
    )
    return {
        "opportunities": total,
        "sessions": len(blocks),
        "joint_identified": identified,
        "joint_identification_fraction": identified / total if total else 0.0,
        "decision_counts": dict(sorted(counts.items())),
        "bounds_bps": bounds,
        "leave_one_session_out_joint_bounds_bps": [loso_lower, loso_upper],
        "status": status,
        "interpretation": "MODELED_CAP_NOT_REALIZED_PNL_OR_CAUSAL_LATENCY_ESTIMATE",
    }


def _blocks(rows: list[tuple[str, float | None, float | None, bool | None]]) -> list[dict[str, Any]]:
    daily: dict[str, list[tuple[float | None, float | None, bool | None]]] = defaultdict(list)
    for day, fast, slow, action in rows:
        daily[day].append((fast, slow, action))
    result = []
    for day, values in sorted(daily.items()):
        counts: Counter[str] = Counter()
        bounds = []
        matched = 0
        for fast, slow, action in values:
            bounds.append(effects(fast, slow, action))
            matched += fast is not None and slow is not None and action is not None
            if action is None:
                counts["UNKNOWN_DECISION"] += 1
            elif slow is None:
                counts["FOLLOW_UNKNOWN_MARK" if action else "ABSTAIN_UNKNOWN_MARK"] += 1
            elif action:
                counts["FOLLOW_LOSS" if slow < 0 else "FOLLOW_NONLOSS"] += 1
            else:
                counts[
                    "AVOIDED_LOSS" if slow < 0 else "FOREGONE_GAIN" if slow > 0 else "ABSTAIN_FLAT"
                ] += 1
        result.append(
            {
                "session": day,
                "opportunities": len(values),
                "joint_identified": matched,
                "decision_counts": dict(sorted(counts.items())),
                "bounds": {k: [mean(v[k][i] for v in bounds) for i in (0, 1)] for k in METRICS},
            }
        )
    return result


def _append(
    lake: Lake,
    key: str,
    holdout: str,
    payload: dict[str, Any],
    *,
    now: datetime | None,
    deadline: str | None = None,
    earliest: str,
) -> Record:
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone()
        if row is not None:
            record = Lake._record(row)
            if record.body["payload"] != payload or record.body["subject"] != holdout:
                raise IntegrityError("decision attribution identity conflict")
            return record
        stamp = utc(now or datetime.now(UTC))
        if stamp < earliest or (deadline is not None and stamp >= deadline):
            raise IntegrityError("decision attribution timing violation")
        identity = Lake._insert(
            db,
            Event("RESEARCH", SOURCE, key, holdout, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (identity,)).fetchone()
        db.commit()
        if row is None:
            raise IntegrityError("decision attribution append missing")
        return Lake._record(row)


def _enroll(plan: Record) -> dict[str, Any]:
    p = plan.body["payload"]
    return {
        "recipe": recipe(),
        "holdout": p["holdout"],
        "interval": p["interval"],
        "scope_hash": p["scope_hash"],
        "prediction_plan_id": plan.event_id,
        "prediction_recipe_hash": digest(p["recipe"]),
        **AUTHORITY,
    }


def _measure(
    lake: Lake,
    plan: Record,
    enrollment: Record,
    score_record: Record,
    registration: Record,
    report: Record,
) -> dict[str, Any]:
    # The predictive score was independently reproduced by caller. Reconstruct
    # exact accepted receipt cohort again, and compare both full score and hash.
    _, rows, prefix = trials._assemble(lake, registration, report)
    _, grids = _study(lake, registration, report)
    related = {r.body["source_id"]: r for r in prefix if r.body["source"] == trials.SOURCE}
    predictions: dict[str, float] = {}
    receipts = []
    links = []
    items = []
    for row, (day, cells) in zip(rows, grids, strict=True):
        if day != row.day or row.execution_value != cells.get(trials.EXECUTION_CELL):
            raise IntegrityError("joint opportunity cohort mismatch")
        forecast = related.get("forecast:" + row.case_id) if row.case_id else None
        receipt = related.get("receipt:" + forecast.event_id) if forecast else None
        if forecast and receipt:
            predictions[row.signal_id] = forecast.body["payload"]["probability_up"]
            receipts.append(receipt.event_id)
        action = (
            model.follow(predictions[row.signal_id], row.side)
            if (row.signal_id in predictions and row.side is not None)
            else None
        )
        fast, slow = cells.get(CHAMPION), cells.get(trials.EXECUTION_CELL)
        items.append((day, fast, slow, action))
        links.append([row.signal_id, receipt.event_id if receipt else None, fast, slow, action])
    scored = score_record.body["payload"]
    if (
        digest(receipts) != scored["receipt_ids_hash"]
        or model.evaluate(rows, predictions) != scored["metrics"]
    ):
        raise IntegrityError("prediction receipt set differs from independently verified score")
    blocks = _blocks(items)
    return {
        "enrollment_id": enrollment.event_id,
        "prediction_plan_id": plan.event_id,
        "prediction_result_id": score_record.event_id,
        "prediction_result_digest": score_record.digest,
        "holdout": enrollment.body["payload"]["holdout"],
        "scope_hash": enrollment.body["payload"]["scope_hash"],
        "receipt_ids_hash": scored["receipt_ids_hash"],
        "opportunity_inputs_hash": digest(links),
        "session_blocks": blocks,
        "summary": summarize(blocks),
        "actual_fill_claim": False,
        "statistical_significance_claim": False,
        **AUTHORITY,
    }


def inventory(predictions: list[Record], records: list[Record]) -> dict[str, Any]:
    plans = {r.event_id: r for r in predictions if r.body["source_id"].startswith("plan:")}
    scores = {r.event_id: r for r in predictions if r.body["source_id"].startswith("score:")}
    enrollments: dict[str, Record] = {}
    outcomes: dict[str, Record] = {}
    for r in records:
        p = r.body["payload"]
        rid = p["holdout"]
        plan = plans.get(p["prediction_plan_id"])
        if plan is None or plan.seq >= r.seq or r.body["subject"] != rid:
            raise IntegrityError("unlinked decision attribution")
        if r.body["source_id"] == "enroll:" + rid:
            if (
                rid in enrollments
                or p != _enroll(plan)
                or not plan.ingested <= r.ingested < p["interval"][0]
            ):
                raise IntegrityError("invalid decision attribution enrollment")
            enrollments[rid] = r
        elif r.body["source_id"] == "score:" + rid:
            enrollment = enrollments.get(rid)
            score = scores.get(p["prediction_result_id"])
            blocks = p["session_blocks"]
            if (
                enrollment is None
                or score is None
                or rid in outcomes
                or not enrollment.seq < score.seq < r.seq
                or score.ingested > r.ingested
                or p["enrollment_id"] != enrollment.event_id
                or p["prediction_result_digest"] != score.digest
                or p["scope_hash"] != enrollment.body["payload"]["scope_hash"]
                or score.body["payload"]["plan_id"] != plan.event_id
                or p["receipt_ids_hash"] != score.body["payload"]["receipt_ids_hash"]
                or p["summary"] != summarize(blocks)
                or p["summary"]["opportunities"] != score.body["payload"]["metrics"]["opportunities"]
                or p["actual_fill_claim"] is not False
                or p["statistical_significance_claim"] is not False
                or any(p[k] is not False for k in AUTHORITY)
            ):
                raise IntegrityError("invalid decision attribution result")
            outcomes[rid] = r
        else:
            raise IntegrityError("unexpected attribution event")
    return {
        "recipe": recipe(),
        "enrolled": len(enrollments),
        "scored": len(outcomes),
        "pending": len(enrollments) - len(outcomes),
        "unenrolled_prediction_plans": len(plans) - len(enrollments),
        "campaigns": [{"result_id": r.event_id, **r.body["payload"]} for r in outcomes.values()],
        **AUTHORITY,
    }


def run_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid attribution batch")
    lake.verify()
    records = lake.records(kind="RESEARCH")
    predictions = [r for r in records if r.body["source"] == trials.SOURCE]
    ours = [r for r in records if r.body["source"] == SOURCE]
    inventory(predictions, ours)
    regs, reports = _campaign_records(lake)
    plans = {
        r.body["payload"]["holdout"]: r
        for r in predictions
        if r.body["source_id"].startswith("plan:")
    }
    enrolled = {
        r.body["payload"]["holdout"]: r for r in ours if r.body["source_id"].startswith("enroll:")
    }
    done = {r.body["payload"]["holdout"] for r in ours if r.body["source_id"].startswith("score:")}
    added = settled = 0
    stamp = utc(now or datetime.now(UTC))
    for rid, plan in sorted(plans.items(), key=lambda kv: kv[1].body["payload"]["interval"][0]):
        start = plan.body["payload"]["interval"][0]
        if rid not in enrolled and stamp < start and added < limit:
            enrolled[rid] = _append(
                lake,
                "enroll:" + rid,
                rid,
                _enroll(plan),
                now=now,
                deadline=start,
                earliest=plan.ingested,
            )
            added += 1
        if rid in enrolled and rid in reports and rid not in done and settled < limit:
            verified = trials.score(lake, rid, now=now)
            score = lake.get(verified["result_id"])
            payload = _measure(lake, plan, enrolled[rid], score, regs[rid], reports[rid])
            _append(lake, "score:" + rid, rid, payload, now=now, earliest=score.ingested)
            settled += 1
    records = lake.records(kind="RESEARCH")
    return {
        "new_enrollments": added,
        "new_scores": settled,
        **inventory(
            [r for r in records if r.body["source"] == trials.SOURCE],
            [r for r in records if r.body["source"] == SOURCE],
        ),
    }
