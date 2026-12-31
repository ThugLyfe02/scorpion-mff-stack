"""Frozen forecast reliability and evidence-yield diagnostics.

No fitting on holdout, no promotion and no assertion that direction equals
a winning trade. Missing labels bound reliability; missing receipts never
count as intentional abstention or an accurate forecast.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from . import predictive_trials as trials
from .execution_trials import _campaign_records
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .predictive_model import Row
from .registered import verifier_hash

SOURCE = "prospective-calibration-observatory-v1"
AUTHORITY = {"execution_authority": False, "promotion_authority": False, "actual_fill_claim": False}
BINS = 10
MIN_PAIRS = 30
MIN_SESSIONS = 3
GAP = 0.10


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.calibration-observatory.v1",
        "code_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "bins": BINS,
        "minimum_pairs": MIN_PAIRS,
        "minimum_sessions": MIN_SESSIONS,
        "gap_threshold": GAP,
        "bucket_rule": "FIXED_EQUAL_WIDTH_PROBABILITY_AND_PREDECISION_SIDE_OR_SPREAD",
        "target": "REGISTERED_HORIZON_MIDPOINT_DIRECTION_NOT_RETURN",
        "missingness": "BOUNDED_LABELS_AND_UNRECEIPTED_FORECASTS",
        **AUTHORITY,
    }


def _prob(value: float) -> float:
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 1:
        raise IntegrityError("invalid frozen probability")
    return float(value)


def _bucket(value: float) -> int:
    return min(BINS - 1, int(_prob(value) * BINS))


def _summary(rows: list[tuple[str, float, bool | None]]) -> dict[str, Any]:
    days: dict[str, list[tuple[float, bool | None]]] = defaultdict(list)
    for day, p, y in rows:
        if y is not None and type(y) is not bool:
            raise IntegrityError("invalid label")
        days[day].append((_prob(p), y))
    observed = [(p, y) for _, p, y in rows if y is not None]
    lower, upper, brier_lo, brier_hi, probs = [], [], [], [], []
    for cohort in days.values():
        probs.append(mean(p for p, _ in cohort))
        lower.append(mean(float(y is True) - p for p, y in cohort))
        upper.append(mean(float(y is not False) - p for p, y in cohort))
        costs = [
            ((p - 0) ** 2, (p - 1) ** 2) if y is None else ((p - int(y)) ** 2,) * 2 for p, y in cohort
        ]
        brier_lo.append(mean(min(pair) for pair in costs))
        brier_hi.append(mean(max(pair) for pair in costs))
    bounds = [mean(lower), mean(upper)] if rows else None
    adequate = (
        len(observed) >= MIN_PAIRS
        and sum(any(y is not None for _, y in d) for d in days.values()) >= MIN_SESSIONS
    )
    state = (
        "INSUFFICIENT_SUPPORT"
        if not adequate or bounds is None
        else "BOUNDED_OVERCONFIDENCE"
        if bounds[1] < -GAP
        else "BOUNDED_UNDERCONFIDENCE"
        if bounds[0] > GAP
        else "UNRESOLVED_OR_SMALL_GAP"
    )
    return {
        "forecast_count": len(rows),
        "matched": len(observed),
        "label_unknown": len(rows) - len(observed),
        "sessions": len(days),
        "matched_sessions": sum(any(y is not None for _, y in d) for d in days.values()),
        "session_balanced_mean_probability": mean(probs) if probs else None,
        "session_balanced_event_minus_probability_bounds": bounds,
        "session_balanced_brier_bounds": [mean(brier_lo), mean(brier_hi)] if rows else None,
        "status": state,
    }


def diagnostics(rows: list[Row], probabilities: dict[str, float]) -> dict[str, Any]:
    if len({r.signal_id for r in rows}) != len(rows) or not probabilities.keys() <= {
        r.signal_id for r in rows
    }:
        raise IntegrityError("calibration cohort identity mismatch")
    # Disjoint side and spread partitions are reported separately, not pooled as new data.
    strata: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        strata["ALL"].append(row)
        strata[
            "SIDE:" + ("BUY" if row.side == 1 else "SELL" if row.side == -1 else "UNKNOWN")
        ].append(row)
        spread = row.features[3] if row.features is not None else None
        strata[
            "SPREAD:" + ("UNKNOWN" if spread is None else "TIGHT" if spread <= 0.10 else "WIDE")
        ].append(row)
    strata.setdefault("ALL", [])
    output = []
    signatures = []
    for name, cohort in sorted(strata.items()):
        received = [
            (r, _prob(probabilities[r.signal_id])) for r in cohort if r.signal_id in probabilities
        ]
        bins = []
        for index in range(BINS):
            members = [(r.day, p, r.actual) for r, p in received if _bucket(p) == index]
            detail = _summary(members)
            if detail["status"].startswith("BOUNDED_"):
                signatures.append([name, index, detail["status"]])
            bins.append({"bin": index, **detail})
        raw_matched = [
            (r.day, _prob(r.raw_probability), r.actual)
            for r, _ in received
            if r.raw_probability is not None
        ]
        # Full opportunity proper-score bounds penalize missing forecasts without
        # fictional probabilities or claims about what would have been issued.
        full: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for r in cohort:
            if r.signal_id not in probabilities:
                full[r.day].append((0.0, 1.0))
            else:
                p = probabilities[r.signal_id]
                costs = [p * p, (1 - p) ** 2] if r.actual is None else [(p - int(r.actual)) ** 2]
                full[r.day].append((min(costs), max(costs)))
        output.append(
            {
                "stratum": name,
                "opportunities": len(cohort),
                "receipted": len(received),
                "missing_receipt": len(cohort) - len(received),
                "whole_cohort_session_balanced_brier_bounds": [
                    mean(mean(v[i] for v in d) for d in full.values()) for i in (0, 1)
                ]
                if full
                else None,
                "receipted_calibration": _summary([(r.day, p, r.actual) for r, p in received]),
                "raw_on_receipted_subset": _summary(raw_matched),
                "bins": bins,
            }
        )
    return {
        "strata": output,
        "failure_classes": signatures,
        "opportunities": len(rows),
        "receipts": len(probabilities),
    }


def _catalog(lake: Lake) -> tuple[dict[str, Record], dict[str, Record], dict[str, Record]]:
    plans, scores, audits = {}, {}, {}
    for r in lake.records(kind="RESEARCH"):
        if r.body["source"] == trials.SOURCE:
            key = r.body["source_id"]
            if key.startswith("plan:"):
                plans[key[5:]] = r
            elif key.startswith("score:"):
                scores[key[6:]] = r
        elif r.body["source"] == SOURCE:
            rid = r.body["payload"]["holdout"]
            if rid in audits:
                raise IntegrityError("duplicate calibration audit")
            audits[rid] = r
    return plans, scores, audits


def audit(lake: Lake, rid: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    plans, scores, _ = _catalog(lake)
    plan, score = plans[rid], scores[rid]
    # Verify exact original model, forecast and receipt, including time ordering.
    if trials.score(lake, rid) != {"result_id": score.event_id, **score.body["payload"]}:
        raise IntegrityError("calibration source score did not reproduce")
    regs, reports = _campaign_records(lake)
    report, rows, prefix = trials._assemble(lake, regs[rid], reports[rid])
    related = {r.body["source_id"]: r for r in prefix if r.body["source"] == trials.SOURCE}
    probs = {}
    receipts = []
    for row in rows:
        if row.case_id is None:
            continue
        f = related.get("forecast:" + row.case_id)
        if f is None:
            continue
        received = related.get("receipt:" + f.event_id)
        if received is not None:
            probs[row.signal_id] = _prob(f.body["payload"]["probability_up"])
            receipts.append(received.event_id)
    if digest(receipts) != score.body["payload"]["receipt_ids_hash"]:
        raise IntegrityError("calibration receipt commitment mismatch")
    result = diagnostics(rows, probs)
    if result["receipts"] != score.body["payload"]["metrics"]["forecast_count"]:
        raise IntegrityError("calibration receipt denominator mismatch")
    scope = plan.body["payload"]["scope_hash"]
    payload = {
        "recipe": recipe(),
        "holdout": rid,
        "scope_hash": scope,
        "interval": plan.body["payload"]["interval"],
        "score_id": score.event_id,
        "seal_id": report["seal_id"],
        "receipt_ids_hash": digest(receipts),
        "model_hash": score.body["payload"]["model_hash"],
        "status": "CALIBRATION_REVIEW"
        if result["failure_classes"]
        else "DESCRIPTIVE_ONLY"
        if probs
        else "NO_RECEIPTED_FORECASTS",
        **result,
        "failure_signatures": [
            digest([scope, digest(plan.body["payload"]["recipe"]), item])
            for item in result["failure_classes"]
        ],
        "statistical_significance_claim": False,
        **AUTHORITY,
    }
    stamp = utc(now or datetime.now(UTC))
    if stamp < score.ingested:
        raise IntegrityError("calibration audit before score")
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, "audit:" + rid)
        ).fetchone()
        if old:
            r = Lake._record(old)
            if r.body["payload"] != payload:
                raise IntegrityError("immutable calibration differs")
            return {"audit_id": r.event_id, **payload}
        eid = Lake._insert(
            db,
            Event("RESEARCH", SOURCE, "audit:" + rid, rid, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        db.commit()
    return {"audit_id": eid, **payload}


def run_due(lake: Lake, *, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid calibration batch limit")
    lake.verify()
    plans, scores, audits = _catalog(lake)
    regs, _ = _campaign_records(lake)
    due = sorted((rid for rid in scores if rid not in audits), key=lambda rid: scores[rid].seq)
    active = [
        rid
        for rid in due
        if plans[rid].body["payload"]["recipe"] == trials.recipe()
        and regs[rid].body["payload"]["verifier_hash"] == verifier_hash()
    ]
    values = [audit(lake, rid) for rid in active[:limit]]
    return {
        "audited": [{"audit_id": x["audit_id"], "status": x["status"]} for x in values],
        "version_pinned": len(due) - len(active),
        "remaining": max(0, len(active) - limit),
        **AUTHORITY,
    }


def inventory(records: list[Record], predictions: list[Record]) -> dict[str, Any]:
    source = {r.event_id: r for r in predictions if r.body["source_id"].startswith("score:")}
    seen = set()
    statuses: Counter[str] = Counter()
    signatures: Counter[str] = Counter()
    receipts = opportunities = 0
    for r in records:
        p = r.body["payload"]
        s = source.get(p["score_id"])
        if (
            s is None
            or s.seq >= r.seq
            or p["holdout"] in seen
            or p["receipt_ids_hash"] != s.body["payload"]["receipt_ids_hash"]
            or any(p[k] is not v for k, v in AUTHORITY.items())
        ):
            raise IntegrityError("unlinked calibration assessment")
        seen.add(p["holdout"])
        statuses[p["status"]] += 1
        signatures.update(p["failure_signatures"])
        receipts += p["receipts"]
        opportunities += p["opportunities"]
    return {
        "campaigns": len(seen),
        "statuses": dict(statuses),
        "receipts": receipts,
        "opportunities": opportunities,
        "failure_signatures": dict(signatures),
        "counts_not_independent_trials": True,
        **AUTHORITY,
    }
