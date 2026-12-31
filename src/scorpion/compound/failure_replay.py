"""Automatically reproduce execution-truth failure tickets on sealed inputs.

One result per ticket/reference recipe. Reproducing a defect is not repairing
it. A changed implementation may remove the observed discrepancy, but an
independent prospective trial and review still remain necessary.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from . import execution_truth as truth
from . import research_frontier as frontier
from .execution_trials import _campaign_records
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import verifier_hash

SOURCE = "execution-failure-replay-v1"
AUTHORITY = {
    "execution_authority": False,
    "promotion_authority": False,
    "auto_repair_authority": False,
}


def run_due(lake: Lake, *, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid failure replay batch limit")
    lake.verify()
    records = list(lake.records(kind="RESEARCH"))
    # Validate ticket lineage and all originating evidence before choosing work.
    backlog = frontier.inventory(records)
    existing = {r.body["source_id"] for r in records if r.body["source"] == SOURCE}
    by_id = {r.event_id: r for r in records}
    regs, reports = _campaign_records(lake)
    reference_recipe = digest(truth.recipe())
    due = []
    blocked = 0
    for item in backlog["tickets"]:
        if item["family"] != "EXECUTION_REFERENCE" or item["ticket_id"] is None:
            continue
        key = digest([item["ticket_id"], reference_recipe])
        if key in existing:
            continue
        origin = by_id[item["first_evidence_id"]]
        rid = origin.body["payload"]["registration_id"]
        if regs[rid].body["payload"]["verifier_hash"] != verifier_hash():
            blocked += 1
            continue
        due.append((key, item, origin, rid))
    results = []
    # Multiple failure tickets in the same audit share one reconstruction.
    cache: dict[str, dict[str, Any]] = {}
    for key, item, origin, rid in due[:limit]:
        original = origin.body["payload"]
        if rid not in cache:
            cache[rid] = truth.evaluate(lake, regs[rid], reports[rid])
        replay = cache[rid]
        if (
            replay["registration_id"] != rid
            or replay["seal_id"] != original["seal_id"]
            or replay["opportunities"] != original["opportunities"]
        ):
            raise IntegrityError("failure replay changed original evidence cohort")
        old_signatures = set(original["failure_signatures"])
        relevant = {
            sig for sig in old_signatures if digest([truth.SOURCE, sig]) == item["ticket_key"]
        }
        if len(relevant) != 1:
            raise IntegrityError("ticket does not identify exactly one original failure signature")
        new_signatures = set(replay["failure_signatures"])
        status = (
            "FAILURE_REPRODUCED"
            if relevant <= new_signatures
            else "DIFFERENT_DIVERGENCE"
            if new_signatures
            else "NOT_REPRODUCED_ON_SAME_SEALED_INPUT"
        )
        payload = {
            "schema": "scorpion.failure-replay.v1",
            "ticket_id": item["ticket_id"],
            "first_evidence_id": origin.event_id,
            "registration_id": rid,
            "seal_id": original["seal_id"],
            "original_recipe_hash": digest(original["recipe"]),
            "reference_recipe_hash": reference_recipe,
            "original_mismatch_commitment": original["divergence_commitment"],
            "replay_mismatch_commitment": replay["divergence_commitment"],
            "replay_mismatch_fields": replay["mismatch_fields"],
            "status": status,
            "new_market_evidence": False,
            "independent_research_replication_claim": False,
            "repair_claim": False,
            **AUTHORITY,
        }
        with lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
            ).fetchone()
            if old:
                r = Lake._record(old)
                if r.body["payload"] != payload:
                    raise IntegrityError("immutable failure replay changed")
                eid = r.event_id
            else:
                stamp = utc(datetime.now(UTC))
                eid = Lake._insert(
                    db,
                    Event(
                        "RESEARCH", SOURCE, key, item["ticket_key"], stamp, stamp, "OBSERVED", payload
                    ).body(),
                    stamp,
                )
                db.commit()
        results.append({"replay_id": eid, "status": status})
    return {
        "replayed": results,
        "version_pinned": blocked,
        "remaining": max(0, len(due) - limit),
        **AUTHORITY,
    }


def inventory(records: list[Record], tickets: list[Record], oracles: list[Record]) -> dict[str, Any]:
    known = {r.event_id: r for r in tickets}
    origin = {r.event_id: r for r in oracles}
    status: Counter[str] = Counter()
    keys = set()
    for r in records:
        p = r.body["payload"]
        ticket = known.get(p["ticket_id"])
        evidence = origin.get(p["first_evidence_id"])
        key = digest([p["ticket_id"], p["reference_recipe_hash"]])
        if (
            ticket is None
            or evidence is None
            or ticket.seq >= r.seq
            or ticket.body["payload"]["first_evidence_id"] != evidence.event_id
            or p["seal_id"] != evidence.body["payload"]["seal_id"]
            or key in keys
            or key != r.body["source_id"]
            or any(p[k] is not v for k, v in AUTHORITY.items())
            or p["new_market_evidence"] is not False
            or p["repair_claim"] is not False
        ):
            raise IntegrityError("unlinked failure replay")
        keys.add(key)
        status[p["status"]] += 1
    return {"replays": len(keys), "statuses": dict(status), "new_market_evidence": False, **AUTHORITY}
