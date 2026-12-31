"""Novelty-aware, evidence-bound research backlog and bounded compute allocation.

Repeated occurrences inform priority, not a claim of independent replications.
One immutable ticket per known failure signature; remediation requires its own
future evidence. Costs are operator-supplied cents, never inferred market value.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from . import broker_truth, calibration_observatory, execution_truth
from .ledger import Event, IntegrityError, Lake, Record, digest, require_digest, utc

SOURCE = "failure-research-frontier-v1"
AUTHORITY = {
    "execution_authority": False,
    "promotion_authority": False,
    "automatic_remediation": False,
    "compute_spend_authority": False,
}
FAMILIES = {
    broker_truth.SOURCE: (
        "PAPER_RECONCILIATION",
        3,
        "REPRODUCE_SIGNED_STATEMENT_DISCREPANCY_AND_POSITION_CONSERVATION",
    ),
    execution_truth.SOURCE: (
        "EXECUTION_REFERENCE",
        3,
        "REPRODUCE_TWIN_DIVERGENCE_WITH_PINNED_QUOTE_FIXTURE",
    ),
    calibration_observatory.SOURCE: (
        "CALIBRATION",
        2,
        "PROSPECTIVELY_REGISTER_NONOVERLAPPING_CALIBRATION_REPLICATION",
    ),
}


def _occurrences(records: list[Record]) -> dict[str, list[Record]]:
    result: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        if r.body["source"] not in FAMILIES:
            continue
        p = r.body["payload"]
        if (
            r.body["provenance"] != "OBSERVED"
            or p["execution_authority"] is not False
            or p["promotion_authority"] is not False
        ):
            raise IntegrityError("invalid failure source authority")
        for sig in sorted(set(p["failure_signatures"])):
            require_digest(sig)
            # Include source family separately to avoid pooling incompatible
            # semantics even if future producers choose the same signature.
            result[digest([r.body["source"], sig])].append(r)
    return result


def _ticket(key: str, first: Record) -> dict[str, Any]:
    family, priority, experiment = FAMILIES[first.body["source"]]
    return {
        "schema": "scorpion.failure-ticket.v1",
        "ticket_key": key,
        "family": family,
        "priority": priority,
        "first_evidence_id": first.event_id,
        "first_evidence_digest": first.digest,
        "falsification_contract": experiment,
        "state": "NEEDS_INDEPENDENT_REPLICATION_OR_REGRESSION",
        "automatic_repair_claim": False,
        **AUTHORITY,
    }


def inventory(records: list[Record]) -> dict[str, Any]:
    occurrences = _occurrences(records)
    tickets = {}
    for r in records:
        if r.body["source"] != SOURCE:
            continue
        p = r.body["payload"]
        k = p["ticket_key"]
        if (
            k in tickets
            or k not in occurrences
            or occurrences[k][0].seq >= r.seq
            or p != _ticket(k, occurrences[k][0])
            or r.body["source_id"] != k
        ):
            raise IntegrityError("unlinked or duplicate research ticket")
        tickets[k] = r
    rows = []
    for key, evidence in sorted(occurrences.items()):
        p = _ticket(key, evidence[0])
        rows.append(
            {
                **p,
                "ticket_id": tickets[key].event_id if key in tickets else None,
                "source_report_occurrences": len(evidence),
                "last_evidence_id": evidence[-1].event_id,
            }
        )
    return {
        "unique_failure_signatures": len(occurrences),
        "registered_tickets": len(tickets),
        "not_yet_registered": len(occurrences) - len(tickets),
        "source_report_occurrences": sum(len(v) for v in occurrences.values()),
        "duplicate_report_occurrences_consolidated": sum(len(v) - 1 for v in occurrences.values()),
        "occurrences_not_independent_trials": True,
        "tickets": rows,
        **AUTHORITY,
    }


def run_due(lake: Lake, *, limit: int = 10, now: datetime | None = None) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid research ticket batch limit")
    lake.verify()
    rows = inventory(list(lake.records(kind="RESEARCH")))["tickets"]
    pending = sorted(
        (r for r in rows if r["ticket_id"] is None),
        key=lambda r: (-r["priority"], -r["source_report_occurrences"], r["ticket_key"]),
    )
    created = []
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        for row in pending[:limit]:
            k = row["ticket_key"]
            if db.execute(
                "SELECT 1 FROM compound_events WHERE source=? AND source_id=?", (SOURCE, k)
            ).fetchone():
                continue
            origin = lake.get(row["first_evidence_id"])
            stamp = utc(now or datetime.now(UTC))
            if stamp < origin.ingested:
                raise IntegrityError("research ticket precedes failure")
            payload = _ticket(k, origin)
            eid = Lake._insert(
                db, Event("RESEARCH", SOURCE, k, k, stamp, stamp, "OBSERVED", payload).body(), stamp
            )
            created.append(eid)
        db.commit()
    return {"created": created, "remaining": max(0, len(pending) - limit), **AUTHORITY}


def budget_plan(
    frontier: dict[str, Any], cost_cents: dict[str, int], budget_cents: int, *, family_cap_cents: int
) -> dict[str, Any]:
    """Deterministic review queue with explicit opportunity cost and no spending."""
    if any(type(x) is not int or x < 0 for x in (budget_cents, family_cap_cents)):
        raise ValueError("invalid budget")
    rows = {t["ticket_key"]: t for t in frontier["tickets"] if t["ticket_id"] is not None}
    if not cost_cents.keys() <= rows.keys() or any(
        type(x) is not int or x <= 0 for x in cost_cents.values()
    ):
        raise ValueError("cost estimates must refer to registered tickets")
    ranked = sorted(
        cost_cents,
        key=lambda k: (-rows[k]["priority"], -rows[k]["source_report_occurrences"], cost_cents[k], k),
    )
    funded = []
    deferred = []
    remaining = budget_cents
    family: dict[str, int] = defaultdict(int)
    for k in ranked:
        cost, kind = cost_cents[k], rows[k]["family"]
        if cost > remaining or family[kind] + cost > family_cap_cents:
            deferred.append(
                {"ticket_key": k, "quoted_cost_cents": cost, "reason": "BUDGET_OR_FAMILY_CAP"}
            )
            continue
        funded.append({"ticket_key": k, "quoted_cost_cents": cost})
        remaining -= cost
        family[kind] += cost
    result = {
        "schema": "scorpion.research-budget-plan.v1",
        "frontier_hash": digest(frontier),
        "budget_cents": budget_cents,
        "family_cap_cents": family_cap_cents,
        "proposed": funded,
        "deferred": deferred,
        "missing_cost_estimates": sorted(rows.keys() - cost_cents.keys()),
        "remaining_cents": remaining,
        "actual_spend_cents": None,
        "roi_claim": False,
        "selection_rule": "PRIORITY_THEN_REPORTED_RECURRENCE_THEN_COST_NOT_OPTIMAL_KNAPSACK",
        **AUTHORITY,
    }
    return {**result, "plan_hash": digest(result)}
