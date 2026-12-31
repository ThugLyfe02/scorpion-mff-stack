"""Durable independent scoring implementation over verified receipted predictions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from . import blind_direction
from . import predictive_trials as trials
from .execution_trials import _campaign_records
from .ledger import Event, IntegrityError, Lake, Record, digest, require_digest, utc

SOURCE = "blind-direction-arithmetic-replication-v1"
AUTHORITY = {
    "execution_authority": False,
    "promotion_authority": False,
    "independent_market_data_claim": False,
    "independent_model_discovery_claim": False,
}


def prepare(lake: Lake, rid: str) -> tuple[dict[str, Any], Record]:
    lake.verify()
    score = next(
        (
            r
            for r in lake.records(kind="RESEARCH")
            if r.body["source"] == trials.SOURCE and r.body["source_id"] == "score:" + rid
        ),
        None,
    )
    if score is None:
        raise IntegrityError("blind packet requires a previously scored cohort")
    if trials.score(lake, rid) != {"result_id": score.event_id, **score.body["payload"]}:
        raise IntegrityError("source score failed replay")
    regs, reports = _campaign_records(lake)
    _, rows, prefix = trials._assemble(lake, regs[rid], reports[rid])
    events = {r.body["source_id"]: r for r in prefix if r.body["source"] == trials.SOURCE}
    receipts = []
    inputs = []
    for row in rows:
        probability = None
        forecast = events.get("forecast:" + row.case_id) if row.case_id else None
        if forecast:
            receipt = events.get("receipt:" + forecast.event_id)
            if receipt:
                probability = forecast.body["payload"]["probability_up"]
                receipts.append(receipt.event_id)
        inputs.append((row.day, row.raw_probability, probability, row.actual))
    if digest(receipts) != score.body["payload"]["receipt_ids_hash"]:
        raise IntegrityError("blind receipt commitment differs")
    return blind_direction.packet(inputs), score


def run_due(lake: Lake, *, limit: int = 10, now: datetime | None = None) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid replication limit")
    anchor = lake.verify()
    records = list(lake.records(kind="RESEARCH", through=anchor[0]))
    seen = {r.body["source_id"] for r in records if r.body["source"] == SOURCE}
    plans = {
        r.body["subject"]: r
        for r in records
        if r.body["source"] == trials.SOURCE and r.body["source_id"].startswith("plan:")
    }
    due = [
        r
        for r in records
        if r.body["source"] == trials.SOURCE
        and r.body["source_id"].startswith("score:")
        and r.event_id not in seen
    ]
    compatible = [
        r for r in due if plans[r.body["subject"]].body["payload"]["recipe"] == trials.recipe()
    ]
    created = []
    for score in compatible[:limit]:
        packet, verified = prepare(lake, score.body["subject"])
        computed = blind_direction.evaluate(packet)
        differences = blind_direction.discrepancies(
            verified.body["payload"]["metrics"], computed["metrics"]
        )
        body = {
            "schema": "scorpion.direction-arithmetic-replication.v1",
            "source_score_id": verified.event_id,
            "source_score_digest": verified.digest,
            "packet_hash": packet["packet_hash"],
            "independent_metrics": computed["metrics"],
            "difference_fields": differences,
            "status": "ARITHMETIC_DISAGREEMENT" if differences else "ARITHMETIC_REPRODUCED",
            **AUTHORITY,
        }
        with lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id=?",
                (SOURCE, verified.event_id),
            ).fetchone()
            if old:
                if Lake._record(old).body["payload"] != body:
                    raise IntegrityError("immutable replication differs")
                continue
            stamp = utc(now or datetime.now(UTC))
            eid = Lake._insert(
                db,
                Event(
                    "RESEARCH",
                    SOURCE,
                    verified.event_id,
                    verified.event_id,
                    stamp,
                    stamp,
                    "OBSERVED",
                    body,
                ).body(),
                stamp,
            )
            db.commit()
        created.append({"id": eid, "status": body["status"]})
    return {
        "created": created,
        "remaining": max(0, len(compatible) - limit),
        "pinned_recipe": len(due) - len(compatible),
        **AUTHORITY,
    }


def inventory(records: list[Record]) -> dict[str, Any]:
    scores = {
        r.event_id: r
        for r in records
        if r.body["source"] == trials.SOURCE and r.body["source_id"].startswith("score:")
    }
    results = {}
    for record in records:
        if record.body["source"] != SOURCE:
            continue
        p = record.body["payload"]
        key = p["source_score_id"]
        require_digest(p["packet_hash"])
        if (
            p["schema"] != "scorpion.direction-arithmetic-replication.v1"
            or key not in scores
            or key in results
            or scores[key].seq >= record.seq
            or p["source_score_digest"] != scores[key].digest
            or record.body["source_id"] != key
            or record.body["subject"] != key
            or record.body["kind"] != "RESEARCH"
            or record.body["provenance"] != "OBSERVED"
            or any(p[k] is not v for k, v in AUTHORITY.items())
        ):
            raise IntegrityError("invalid replication inventory identity")
        fields = blind_direction.discrepancies(
            scores[key].body["payload"]["metrics"], p["independent_metrics"]
        )
        if fields != p["difference_fields"] or p["status"] != (
            "ARITHMETIC_DISAGREEMENT" if fields else "ARITHMETIC_REPRODUCED"
        ):
            raise IntegrityError("replication status mismatch")
        results[key] = p["status"]
    return {
        "scores": len(scores),
        "arithmetically_reproduced": sum(v == "ARITHMETIC_REPRODUCED" for v in results.values()),
        "disagreements": sum(v == "ARITHMETIC_DISAGREEMENT" for v in results.values()),
        "pending": len(scores) - len(results),
        **AUTHORITY,
    }
