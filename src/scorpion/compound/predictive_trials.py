"""Frozen direction models with actual deadline-enforced shadow forecast receipts."""

from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import predictive_model as model
from .execution_trials import _campaign_records, _latest_training, _scope, _study
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import _registration

SOURCE = "prospective-predictive-trial-v1"
SCHEMA = "scorpion.prediction-trial.v1"
EXECUTION_CELL = ("CROSS", 5000)
TRAIN_PAIRS = 60
TRAIN_DAYS = 4
VALIDATION_PAIRS = 30
VALIDATION_DAYS = 3
TEST_PAIRS = 60
TEST_DAYS = 5
MIN_COVERAGE = 0.90
MIN_IMPROVEMENT = 0.002


def recipe() -> dict[str, Any]:
    root = Path(__file__).parent
    return {
        "schema": SCHEMA,
        "implementation_hash": digest(
            [
                [name, digest((root / name).read_text(encoding="utf8"))]
                for name in ("predictive_model.py", "predictive_trials.py", "execution_trials.py")
            ]
        ),
        "features": list(model.FEATURES),
        "models": list(model.MODELS),
        "fit_steps": model.FIT_STEPS,
        "ridge": model.L2,
        "rate": model.RATE,
        "follow_threshold": model.FOLLOW_THRESHOLD,
        "execution_cell": list(EXECUTION_CELL),
        "execution_cap_bps": model.CAP,
        "train_pairs": TRAIN_PAIRS,
        "train_days": TRAIN_DAYS,
        "validation_pairs": VALIDATION_PAIRS,
        "validation_days": VALIDATION_DAYS,
        "test_pairs": TEST_PAIRS,
        "test_days": TEST_DAYS,
        "min_coverage": MIN_COVERAGE,
        "min_improvement": MIN_IMPROVEMENT,
        "discovery": "LATEST_COMPATIBLE_SEALED_CAMPAIGN_CHRONOLOGICAL_SPLIT",
        "forecast_deadline": "STRICTLY_BEFORE_SIGNAL_PLUS_5S_AND_DIRECTION_HORIZON",
        "authority": "RESEARCH_ONLY",
    }


def _side(signal: Record) -> int | None:
    value = signal.body["payload"].get("hypothetical_side")
    return value if type(value) is int and value in (-1, 1) else None


def _deadline(signal: Record, case: Record) -> str:
    return min(
        utc(datetime.fromisoformat(signal.ingested) + timedelta(milliseconds=EXECUTION_CELL[1])),
        utc(case.body["payload"]["due"]),
    )


def _features(signal: Record, case: Record, opening: Record) -> tuple[float, ...]:
    c, b = case.body["payload"], opening.body
    if (
        case.body["kind"] != "CAMPAIGN_CASE"
        or case.body["source"] != "supervised-campaign"
        or case.body["provenance"] != "OBSERVED"
        or c["status"] != "ENROLLED"
        or c["disposition"] != "ABSTAIN"
        or c["execution_authority"] is not False
        or c["signal_id"] != signal.event_id
        or case.body["subject"] != signal.body["subject"]
        or case.seq <= signal.seq
        or case.ingested > c["enrollment_deadline"]
        or case.ingested >= _deadline(signal, case)
        or signal.ingested > c["decision"]
        or c["decision"] > case.ingested
        or b["kind"] != "QUOTE"
        or b["source"] != c["quote_source"]
        or b["provenance"] != "OBSERVED"
        or b["subject"] != signal.body["subject"]
        or opening.seq >= case.seq
        or opening.ingested > c["decision"]
        or b["available"] > c["decision"]
        or b["occurred"] > c["decision"]
        or c["opening_id"] != opening.event_id
        or c["quote_ids"][-1] != opening.event_id
        or c["snapshot_hash"] != digest([signal.event_id, *c["quote_ids"]])
    ):
        raise IntegrityError("noncausal forecast case")
    return model.features(c, b["payload"], _side(signal))


def _assemble(
    lake: Lake, reg: Record, report: Record
) -> tuple[dict[str, Any], list[model.Row], tuple[Record, ...]]:
    result, grids = _study(lake, reg, report)
    p = reg.body["payload"]
    prefix = lake.records(through=lake.get(result["seal_id"]).seq)
    prefix = tuple(r for r in prefix if r.ingested <= p["settlement_cutoff"])
    by_id = {r.event_id: r for r in prefix}
    signals = [
        r
        for r in prefix
        if r.body["kind"] == "SIGNAL"
        and r.body["source"] == p["policy"]["signal_source"]
        and r.body["provenance"] == "OBSERVED"
        and p["interval"][0] <= r.ingested < p["interval"][1]
    ]
    cases = {
        r.body["payload"]["signal_id"]: r
        for r in prefix
        if r.body["source"] == "supervised-campaign"
        and r.body["kind"] == "CAMPAIGN_CASE"
        and r.body["payload"]["pipeline"] == p["pipeline"]
    }
    outcomes = {
        r.body["payload"]["case_id"]: r
        for r in prefix
        if r.body["source"] == "supervised-campaign"
        and r.body["kind"] == "CAMPAIGN_RESULT"
        and r.body["payload"]["pipeline"] == p["pipeline"]
    }
    rows = []
    for signal, (day, cells) in zip(signals, grids, strict=True):
        case = cases.get(signal.event_id)
        features = None
        raw = None
        actual = None
        end = None
        if case is not None and case.body["payload"]["status"] == "ENROLLED":
            c = case.body["payload"]
            outcome = outcomes.get(case.event_id)
            if outcome is not None and outcome.body["payload"]["status"] == "SCORED":
                actual = outcome.body["payload"]["actual_up"]
            # Late for execution would be unknown even if direction case was valid.
            if case.ingested <= c["enrollment_deadline"] and case.ingested < _deadline(signal, case):
                raw = c["challenger_probability"]
                features = _features(signal, case, by_id[c["opening_id"]])
                end = _deadline(signal, case)
        rows.append(
            model.Row(
                signal.event_id,
                case.event_id if case else None,
                day,
                raw,
                features,
                actual,
                _side(signal),
                cells.get(EXECUTION_CELL),
                end,
            )
        )
    if sum(r.actual is not None for r in rows) != result["scored"]:
        raise IntegrityError("direction cohort differs from verified outcome count")
    return result, rows, prefix


def _gates(metrics: dict[str, Any], *, pairs: int, days: int) -> dict[str, bool]:
    return {
        "pairs": metrics["matched_direction"] >= pairs,
        "days": metrics["matched_direction_sessions"] >= days,
        "coverage": metrics["direction_coverage"] >= MIN_COVERAGE,
        "both_labels": metrics["actual_up"] > 0 and metrics["actual_not_up"] > 0,
        "raw_improvement": metrics["raw_lower"] is not None
        and metrics["raw_lower"] >= MIN_IMPROVEMENT,
        "neutral_improvement": metrics["neutral_lower"] is not None
        and metrics["neutral_lower"] >= MIN_IMPROVEMENT,
        "raw_session_robust": metrics["raw_loso_lower"] is not None and metrics["raw_loso_lower"] > 0,
        "neutral_session_robust": metrics["neutral_loso_lower"] is not None
        and metrics["neutral_loso_lower"] > 0,
    }


def _discovery(rows: list[model.Row], live: bool) -> dict[str, Any]:
    days = sorted({r.day for r in rows})
    boundary = max(0, len(days) - max(VALIDATION_DAYS, len(days) // 3))
    train_days = set(days[:boundary])
    train = [r for r in rows if r.day in train_days]
    validation = [r for r in rows if r.day not in train_days]
    known = [r for r in train if r.actual is not None and r.features is not None]
    coverage = len(known) / len(train) if train else 0.0
    eligible = (
        live
        and len(known) >= TRAIN_PAIRS
        and len({r.day for r in known}) >= TRAIN_DAYS
        and len(days) - boundary >= VALIDATION_DAYS
        and coverage >= MIN_COVERAGE
        and {r.actual for r in known} == {True, False}
    )
    candidates: list[dict[str, Any]] = []
    if eligible:
        for name in model.MODELS:
            fitted = model.fit(train, name)
            predictions = {
                r.signal_id: model.predict(fitted, r.features)
                for r in validation
                if r.features is not None
            }
            metrics = model.evaluate(validation, predictions)
            gates = _gates(metrics, pairs=VALIDATION_PAIRS, days=VALIDATION_DAYS)
            candidates.append({"model": fitted, "metrics": metrics, "gates": gates})
    admissible = [r for r in candidates if all(r["gates"].values())]
    selected = max(
        admissible,
        key=lambda r: (
            r["metrics"]["raw_lower"],
            r["metrics"]["neutral_lower"],
            -model.MODELS.index(r["model"]["name"]),
        ),
        default=None,
    )
    return {
        "training_ids_hash": digest([r.signal_id for r in train]),
        "validation_ids_hash": digest([r.signal_id for r in validation]),
        "training_sessions": sorted(train_days),
        "validation_sessions": days[boundary:],
        "training_opportunities": len(train),
        "training_matched": len(known),
        "training_coverage": coverage,
        "discovery_admitted": eligible,
        "candidates": candidates,
        "model": selected["model"] if selected else None,
    }


def _find(db: sqlite3.Connection, key: str) -> Record | None:
    row = db.execute(
        "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
    ).fetchone()
    return Lake._record(row) if row is not None else None


def _get(db: sqlite3.Connection, identity: str) -> Record:
    row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (identity,)).fetchone()
    if row is None:
        raise IntegrityError("missing forecast source event")
    record = Lake._record(row)
    record.verify(record.previous)
    return record


def _commit(
    lake: Lake,
    key: str,
    subject: str,
    payload: dict[str, Any],
    *,
    now: datetime | None,
    deadline: str | None = None,
    earliest: str | None = None,
) -> Record | None:
    """Serialized immutable append and real clock check inside write transaction."""
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if existing := _find(db, key):
            if existing.body["payload"] != payload or existing.body["subject"] != subject:
                raise IntegrityError("predictive ledger identity changed")
            return existing
        stamp = utc(now or datetime.now(UTC))
        if (deadline is not None and stamp >= deadline) or (
            earliest is not None and stamp < earliest
        ):
            return None
        Lake._insert(
            db,
            Event("RESEARCH", SOURCE, key, subject, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        result = _find(db, key)
        db.commit()
        return result


def freeze(lake: Lake, holdout_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    with lake.connection() as db:
        if existing := _find(db, "plan:" + holdout_id):
            return {"plan_id": existing.event_id, **existing.body["payload"]}
    holdout = _registration(lake, holdout_id)
    start = holdout.body["payload"]["interval"][0]
    if utc(now or datetime.now(UTC)) >= start:
        raise IntegrityError("prediction model must freeze before holdout")
    regs, reports = _campaign_records(lake)
    latest = _latest_training(regs, reports, holdout)
    if latest is None:
        return {"status": "AWAITING_COMPATIBLE_TRAINING", "execution_authority": False}
    train, evidence = latest
    report, rows, _ = _assemble(lake, train, evidence)
    discovery = _discovery(rows, report["observation_coverage"]["complete"])
    payload = {
        "recipe": recipe(),
        "scope_hash": _scope(holdout),
        "holdout": holdout_id,
        "interval": holdout.body["payload"]["interval"],
        "training": train.event_id,
        "training_evidence": evidence.event_id,
        "discovery": discovery,
        "status": "FROZEN" if discovery["model"] else "NO_CALIBRATED_CHALLENGER",
        "execution_authority": False,
        "promotion_authority": False,
    }
    # Check latest compatible report inside the same serialized freeze transaction
    # before committing. Model fit is not allowed to hold the market ingestion lock.
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if existing := _find(db, "plan:" + holdout_id):
            return {"plan_id": existing.event_id, **existing.body["payload"]}
        recent = [
            Lake._record(row)
            for row in db.execute(
                "SELECT * FROM compound_events WHERE kind='CAMPAIGN_EVIDENCE' AND seq>?",
                (evidence.seq,),
            )
        ]
        if recent:
            from .registered import SOURCE as campaign_source

            for record in recent:
                if record.body["source"] != campaign_source:
                    continue
                reg = _get(db, record.body["payload"]["registration_id"])
                if _latest_training({reg.event_id: reg}, {reg.event_id: record}, holdout) and (
                    reg.body["payload"]["interval"][1] > train.body["payload"]["interval"][1]
                ):
                    raise IntegrityError("new training settlement arrived; retry freeze")
        stamp = utc(now or datetime.now(UTC))
        if not evidence.ingested <= stamp < start:
            raise IntegrityError("training unavailable or holdout began")
        identity = Lake._insert(
            db,
            Event(
                "RESEARCH",
                SOURCE,
                "plan:" + holdout_id,
                holdout_id,
                stamp,
                stamp,
                "OBSERVED",
                payload,
            ).body(),
            stamp,
        )
        db.commit()
    return {"plan_id": identity, **payload}


def _forecast_payload(plan: Record, signal: Record, case: Record, opening: Record) -> dict[str, Any]:
    p = plan.body["payload"]
    vector = _features(signal, case, opening)
    probability = model.predict(p["discovery"]["model"], vector)
    return {
        "plan_id": plan.event_id,
        "holdout": p["holdout"],
        "signal_id": signal.event_id,
        "case_id": case.event_id,
        "opening_id": opening.event_id,
        "feature_hash": digest(vector),
        "model_hash": digest(p["discovery"]["model"]),
        "probability_up": probability,
        "follow_original_side": model.follow(probability, _side(signal)),
        "deadline": _deadline(signal, case),
        "execution_cell": list(EXECUTION_CELL),
        "actual_order": False,
        "execution_authority": False,
        "promotion_authority": False,
    }


def emit_pending(lake: Lake, *, now: datetime | None = None, limit: int = 32) -> dict[str, Any]:
    """Low-latency, bounded reader of committed cases; no full ledger scan per poll.

    A separate receipt records that the forecast append completed before its
    fixed execution/label horizon. A crashed, late or missing receipt never
    becomes a successful forecast at settlement. No broker or network method.
    """
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError("forecast batch limit outside safe range")
    with lake.connection() as db:
        # Cursor keys contain a fixed-width sequence, enabling an indexed
        # descending point lookup instead of a scan of all prior forecasts.
        cursor = db.execute(
            "SELECT source_id FROM compound_events WHERE source=? AND source_id>=? AND source_id<? "
            "ORDER BY source_id DESC LIMIT 1",
            (SOURCE, "cursor:", "cursor;"),
        ).fetchone()
        through = int(cursor["source_id"].split(":")[1]) if cursor else 0
        cases = [
            Lake._record(r)
            for r in db.execute(
                "SELECT * FROM compound_events WHERE kind='CAMPAIGN_CASE' AND seq>? "
                "ORDER BY seq LIMIT ?",
                (through, limit),
            )
        ]
        if not cases:
            return {"processed": 0, "forecasts": 0, "receipts": 0, "execution_authority": False}
        plans = [
            Lake._record(r)
            for r in db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id>=? AND source_id<?",
                (SOURCE, "plan:", "plan;"),
            )
        ]
    counts: Counter[str] = Counter()
    installed_recipe = recipe()
    for case in cases:
        case.verify(case.previous)
        c = case.body["payload"]
        if case.body["source"] != "supervised-campaign" or c.get("status") != "ENROLLED":
            counts["ineligible_case"] += 1
            continue
        with lake.connection() as db:
            signal = _get(db, c["signal_id"])
            applicable = []
            for plan in plans:
                plan.verify(plan.previous)
                p = plan.body["payload"]
                if (
                    p["status"] != "FROZEN"
                    or not p["interval"][0] <= signal.ingested < p["interval"][1]
                ):
                    continue
                reg = _get(db, p["holdout"])
                rp = reg.body["payload"]
                if (
                    c["pipeline"] == rp["pipeline"]
                    and c["policy_hash"] == digest(rp["policy"])
                    and signal.body["source"] == rp["policy"]["signal_source"]
                ):
                    if (
                        p["recipe"] != installed_recipe
                        or plan.ingested >= rp["interval"][0]
                        or plan.seq >= signal.seq
                        or p["scope_hash"] != _scope(reg)
                        or p["execution_authority"] is not False
                        or p["promotion_authority"] is not False
                        or signal.body["kind"] != "SIGNAL"
                        or signal.body["provenance"] != "OBSERVED"
                    ):
                        raise IntegrityError("invalid frozen prediction plan")
                    applicable.append(plan)
            if len(applicable) > 1:
                raise IntegrityError("overlapping prediction plans")
            if not applicable:
                counts["no_frozen_model"] += 1
                continue
            plan = applicable[0]
            if case.ingested > c["enrollment_deadline"] or utc(now or datetime.now(UTC)) >= _deadline(
                signal, case
            ):
                counts["expired"] += 1
                continue
            opening = _get(db, c["opening_id"])
        payload = _forecast_payload(plan, signal, case, opening)
        forecast = _commit(
            lake,
            "forecast:" + case.event_id,
            signal.event_id,
            payload,
            now=now,
            deadline=payload["deadline"],
            earliest=case.ingested,
        )
        if forecast is None:
            counts["expired"] += 1
            continue
        counts["forecasts"] += 1
        receipt = _commit(
            lake,
            "receipt:" + forecast.event_id,
            signal.event_id,
            {
                "forecast_id": forecast.event_id,
                "forecast_digest": forecast.digest,
                "actual_order": False,
                "execution_authority": False,
                "promotion_authority": False,
            },
            now=now,
            deadline=payload["deadline"],
            earliest=forecast.ingested,
        )
        counts["receipts" if receipt else "commit_receipt_expired"] += 1
    end = cases[-1].seq
    # Cursor is a local processing watermark, not a completeness claim.
    _commit(
        lake,
        f"cursor:{end:020d}",
        "case-reader",
        {"through": end, "execution_authority": False},
        now=now,
    )
    return {
        "processed": len(cases),
        "forecasts": counts["forecasts"],
        "receipts": counts["receipts"],
        "counts": dict(counts),
        "through": end,
        "execution_authority": False,
    }


def score(lake: Lake, holdout_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    with lake.connection() as db:
        plan = _find(db, "plan:" + holdout_id)
    if plan is None:
        raise IntegrityError("prediction plan absent")
    p = plan.body["payload"]
    holdout = _registration(lake, holdout_id)
    if (
        p["recipe"] != recipe()
        or p["scope_hash"] != _scope(holdout)
        or p["interval"] != holdout.body["payload"]["interval"]
        or plan.ingested >= p["interval"][0]
        or p["execution_authority"] is not False
        or p["promotion_authority"] is not False
    ):
        raise IntegrityError("prediction plan recipe/scope changed")
    regs, reports = _campaign_records(lake)
    latest = _latest_training(
        {k: r for k, r in regs.items() if r.seq < plan.seq},
        {k: r for k, r in reports.items() if r.seq < plan.seq},
        holdout,
    )
    if latest is None or (latest[0].event_id, latest[1].event_id) != (
        p["training"],
        p["training_evidence"],
    ):
        raise IntegrityError("prediction training precommitment changed")
    train_report, train_rows, _ = _assemble(lake, *latest)
    if _discovery(train_rows, train_report["observation_coverage"]["complete"]) != p["discovery"]:
        raise IntegrityError("frozen predictive model did not reproduce")
    evidence = reports.get(holdout_id)
    if evidence is None:
        return {"status": "AWAITING_HOLDOUT", "execution_authority": False}
    report, rows, prefix = _assemble(lake, holdout, evidence)
    by_id = {r.event_id: r for r in prefix}
    related = {r.body["source_id"]: r for r in prefix if r.body["source"] == SOURCE}
    predictions = {}
    accepted_receipts = []
    for row in rows:
        if row.case_id is None:
            continue
        forecast = related.get("forecast:" + row.case_id)
        if forecast is None:
            continue
        if p["discovery"]["model"] is None or row.features is None or row.deadline is None:
            raise IntegrityError("prediction emitted without eligible plan/case")
        case = by_id[row.case_id]
        signal = by_id[row.signal_id]
        expected = _forecast_payload(plan, signal, case, by_id[case.body["payload"]["opening_id"]])
        if (
            forecast.body["payload"] != expected
            or forecast.body["subject"] != row.signal_id
            or not case.seq < forecast.seq
            or not case.ingested <= forecast.ingested < row.deadline
        ):
            raise IntegrityError("forecast does not reproduce from frozen model and case")
        receipt = related.get("receipt:" + forecast.event_id)
        if receipt is None:
            continue
        if (
            receipt.body["payload"]
            != {
                "forecast_id": forecast.event_id,
                "forecast_digest": forecast.digest,
                "actual_order": False,
                "execution_authority": False,
                "promotion_authority": False,
            }
            or receipt.body["subject"] != row.signal_id
            or not forecast.seq < receipt.seq
            or not forecast.ingested <= receipt.ingested < row.deadline
        ):
            raise IntegrityError("invalid forecast durability receipt")
        predictions[row.signal_id] = expected["probability_up"]
        accepted_receipts.append(receipt.event_id)
    metrics = model.evaluate(rows, predictions)
    direction = _gates(metrics, pairs=TEST_PAIRS, days=TEST_DAYS)
    direction["observation_liveness"] = report["observation_coverage"]["complete"]
    execution = {
        "coverage": metrics["execution_coverage"] >= MIN_COVERAGE,
        "matched_sessions": metrics["matched_execution_sessions"] >= TEST_DAYS,
        "modeled_improvement": metrics["execution_lower_bps"] is not None
        and metrics["execution_lower_bps"] > 0,
        "modeled_session_robust": metrics["execution_loso_lower_bps"] is not None
        and metrics["execution_loso_lower_bps"] > 0,
        "positive_capped_policy_value": metrics["policy_value_lower_bps"] is not None
        and metrics["policy_value_lower_bps"] > 0,
        "nontrivial_issuance": 0.10 <= metrics["issued_fraction"] < 1.0,
    }
    status = (
        "NO_CALIBRATED_CHALLENGER"
        if p["discovery"]["model"] is None
        else "JOINT_DESCRIPTIVE_REPLICATION_MET"
        if all(direction.values()) and all(execution.values())
        else "DIRECTION_ONLY_MET"
        if all(direction.values())
        else "REPLICATION_NOT_MET"
    )
    payload = {
        "plan_id": plan.event_id,
        "holdout": holdout_id,
        "holdout_evidence": evidence.event_id,
        "model_hash": digest(p["discovery"]["model"]),
        "receipt_ids_hash": digest(accepted_receipts),
        "metrics": metrics,
        "direction_gates": direction,
        "execution_gates": execution,
        "status": status,
        "actual_fill_claim": False,
        "statistical_significance_claim": False,
        "execution_authority": False,
        "promotion_authority": False,
    }
    record = _commit(lake, "score:" + holdout_id, holdout_id, payload, now=now)
    if record is None:
        raise IntegrityError("score append failed")
    return {"result_id": record.event_id, **payload}


def run_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid prediction trial batch")
    lake.verify()
    stamp = utc(now or datetime.now(UTC))
    through = utc(datetime.fromisoformat(stamp) + timedelta(hours=24))
    regs, reports = _campaign_records(lake)
    with lake.connection() as db:
        plans = {
            r["source_id"].split(":")[1]
            for r in db.execute(
                "SELECT source_id FROM compound_events WHERE source=? "
                "AND source_id>=? AND source_id<?",
                (SOURCE, "plan:", "plan;"),
            )
        }
        completed = {
            r["source_id"].split(":")[1]
            for r in db.execute(
                "SELECT source_id FROM compound_events WHERE source=? "
                "AND source_id>=? AND source_id<?",
                (SOURCE, "score:", "score;"),
            )
        }
    pending = sorted(
        (
            rid
            for rid, reg in regs.items()
            if rid not in plans
            and stamp < reg.body["payload"]["interval"][0] <= through
            and _latest_training(regs, reports, reg) is not None
        ),
        key=lambda rid: regs[rid].body["payload"]["interval"][0],
    )
    due = sorted(
        (rid for rid in plans if rid in reports and rid not in completed),
        key=lambda rid: reports[rid].seq,
    )
    return {
        "frozen": [freeze(lake, rid, now=now)["status"] for rid in pending[:limit]],
        "scored": [score(lake, rid, now=now)["status"] for rid in due[:limit]],
        "remaining_freezes": max(0, len(pending) - limit),
        "remaining_scores": max(0, len(due) - limit),
        "execution_authority": False,
        "promotion_authority": False,
    }


def inventory(records: list[Record]) -> dict[str, Any]:
    """Disclosure-safe lifecycle and economic evidence from one verified room prefix.

    This layer checks durable linkage and count conservation. Full model/label
    reproduction remains the settlement verifier's responsibility.
    """
    counts: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    plans: dict[str, Record] = {}
    forecasts: dict[str, Record] = {}
    receipts: dict[str, Record] = {}
    scores: dict[str, Record] = {}
    forecast_counts: Counter[str] = Counter()
    receipt_counts: Counter[str] = Counter()
    for r in records:
        b = r.body
        if b["source"] != SOURCE:
            continue
        action, identity = b["source_id"].split(":", 1)
        p = b["payload"]
        if (
            b["kind"] != "RESEARCH"
            or b["provenance"] != "OBSERVED"
            or p["execution_authority"] is not False
            or (action != "cursor" and p["promotion_authority"] is not False)
        ):
            raise IntegrityError("predictive research crossed authority boundary")
        counts[action] += 1
        if action == "plan":
            if (
                identity != p["holdout"]
                or b["subject"] != identity
                or identity in plans
                or r.ingested >= p["interval"][0]
                or p["status"] not in ("FROZEN", "NO_CALIBRATED_CHALLENGER")
                or (p["status"] == "FROZEN") != (p["discovery"]["model"] is not None)
            ):
                raise IntegrityError("invalid prospective prediction plan in inventory")
            plans[identity] = r
        elif action == "forecast":
            plan = plans.get(p["holdout"])
            probability = p["probability_up"]
            if (
                plan is None
                or plan.event_id != p["plan_id"]
                or plan.seq >= r.seq
                or plan.body["payload"]["status"] != "FROZEN"
                or identity != p["case_id"]
                or b["subject"] != p["signal_id"]
                or r.ingested >= p["deadline"]
                or r.event_id in forecasts
                or p["actual_order"] is not False
                or type(probability) not in (int, float)
                or not 0 <= probability <= 1
                or p["model_hash"] != digest(plan.body["payload"]["discovery"]["model"])
            ):
                raise IntegrityError("unlinked or invalid forecast in inventory")
            forecasts[r.event_id] = r
            forecast_counts[p["holdout"]] += 1
        elif action == "receipt":
            forecast = forecasts.get(identity)
            if (
                forecast is None
                or identity in receipts
                or p["forecast_id"] != identity
                or p["forecast_digest"] != forecast.digest
                or forecast.seq >= r.seq
                or b["subject"] != forecast.body["subject"]
                or r.ingested >= forecast.body["payload"]["deadline"]
                or p["actual_order"] is not False
            ):
                raise IntegrityError("unlinked or invalid forecast receipt in inventory")
            receipts[identity] = r
            receipt_counts[forecast.body["payload"]["holdout"]] += 1
        elif action == "score":
            plan = plans.get(identity)
            if (
                plan is None
                or identity in scores
                or p["holdout"] != identity
                or b["subject"] != identity
                or p["plan_id"] != plan.event_id
                or plan.seq >= r.seq
                or p["metrics"]["forecast_count"] != receipt_counts[identity]
                or p["actual_fill_claim"] is not False
                or p["statistical_significance_claim"] is not False
            ):
                raise IntegrityError("unlinked prediction result or receipt denominator mismatch")
            scores[identity] = r
            statuses[p["status"]] += 1
        elif action == "cursor":
            if b["subject"] != "case-reader" or identity != f"{p['through']:020d}":
                raise IntegrityError("prediction reader watermark mismatch")
        else:
            raise IntegrityError("unknown predictive research event")
    results = []
    for rid, plan in plans.items():
        p = plan.body["payload"]
        fitted = p["discovery"]["model"]
        row = {
            "registration_id": rid,
            "plan_id": plan.event_id,
            "training_evidence_id": p["training_evidence"],
            "interval": p["interval"],
            "discovery_status": p["status"],
            "model_family": fitted["name"] if fitted else None,
            "forecasts_written": forecast_counts[rid],
            "durability_receipts": receipt_counts[rid],
            "outcome_status": "AWAITING_SETTLEMENT",
        }
        if scored := scores.get(rid):
            s = scored.body["payload"]
            if s["metrics"]["forecast_count"] != receipt_counts[rid]:
                raise IntegrityError("prediction receipts changed after settlement")
            metrics = s["metrics"]
            row.update(
                {
                    "result_id": scored.event_id,
                    "holdout_evidence_id": s["holdout_evidence"],
                    "outcome_status": s["status"],
                    **{
                        k: metrics[k]
                        for k in (
                            "opportunities",
                            "matched_direction",
                            "matched_execution",
                            "direction_coverage",
                            "execution_coverage",
                            "brier",
                            "raw_brier",
                            "raw_lower",
                            "neutral_lower",
                            "issued_fraction",
                            "issued_direction_accuracy",
                            "execution_lower_bps",
                            "policy_value_lower_bps",
                        )
                    },
                    "direction_gates": s["direction_gates"],
                    "execution_gates": s["execution_gates"],
                }
            )
        results.append(row)
    return {
        "records": dict(counts),
        "result_statuses": dict(statuses),
        "trials": results,
        "actual_fill_claim": False,
        "statistical_significance_claim": False,
        "execution_authority": False,
        "promotion_authority": False,
    }
