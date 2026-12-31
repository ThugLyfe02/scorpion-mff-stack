"""Cross-family research trial lineage and holdout-reuse quarantine evidence.

A score is a research attempt, not an independent replication. This observer
never modifies a frozen plan, authorizes capital, or supersedes its verifier.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from . import execution_genome, execution_trials, predictive_trials
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import SOURCE as CAMPAIGN_SOURCE

SOURCE = "cross-family-research-lineage-v1"
AUTHORITY = {"execution_authority": False, "promotion_authority": False, "independence_claim": False}
FAMILIES = {
    execution_trials.SOURCE: (
        "execution",
        "trial",
        "holdout_registration",
        "training_registration",
        "trial_id",
        "holdout_interval",
    ),
    execution_genome.SOURCE: (
        "genome",
        "plan",
        "holdout",
        "training_registration",
        "plan_id",
        "holdout_interval",
    ),
    predictive_trials.SOURCE: ("prediction", "plan", "holdout", "training", "plan_id", "interval"),
}


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise IntegrityError(reason)


def relevant(r: Record) -> bool:
    b = r.body
    return (
        b["source"] == SOURCE
        or (
            b["source"] == CAMPAIGN_SOURCE
            and b["kind"] in ("CAMPAIGN_REGISTRATION", "CAMPAIGN_EVIDENCE")
        )
        or (b["source"] in FAMILIES and b["source_id"].split(":", 1)[0] in ("trial", "plan", "score"))
    )


def catalog(records: list[Record]) -> list[dict[str, Any]]:
    regs: dict[str, Record] = {}
    reports: dict[str, Record] = {}
    plans: dict[tuple[str, str], Record] = {}
    scored = set()
    rows = []
    for r in sorted(records, key=lambda x: x.seq):
        b = r.body
        p = b["payload"]
        source = b["source"]
        if source == CAMPAIGN_SOURCE:
            if b["kind"] == "CAMPAIGN_REGISTRATION":
                regs[r.event_id] = r
            elif b["kind"] == "CAMPAIGN_EVIDENCE":
                rid = p["registration_id"]
                _require(
                    rid in regs and rid not in reports, "lineage campaign report identity conflict"
                )
                reports[rid] = r
            continue
        if source not in FAMILIES:
            continue
        family, plan_action, holdout_key, training_key, plan_id, interval_key = FAMILIES[source]
        action = b["source_id"].split(":", 1)[0]
        if action not in (plan_action, "score"):
            continue
        _require(
            b["kind"] == "RESEARCH"
            and b["provenance"] == "OBSERVED"
            and p["execution_authority"] is False
            and p["promotion_authority"] is False,
            "lineage authority or provenance violation",
        )
        rid = p[holdout_key]
        key = (source, rid)
        _require(
            rid in regs and b["subject"] == rid and b["source_id"] == action + ":" + rid,
            "lineage holdout identity mismatch",
        )
        holdout = regs[rid].body["payload"]
        if action == plan_action:
            train = p[training_key]
            _require(
                key not in plans and train in reports and train in regs,
                "lineage missing or duplicate training evidence",
            )
            training = regs[train].body["payload"]
            evidence = reports[train]
            _require(
                p["training_evidence"] == evidence.event_id
                and evidence.seq < r.seq
                and evidence.ingested <= r.ingested
                and training["settlement_cutoff"] < holdout["interval"][0]
                and r.ingested < holdout["interval"][0]
                and p[interval_key] == holdout["interval"],
                "lineage noncausal training or holdout commitment",
            )
            plans[key] = r
            continue
        _require(
            key in plans and key not in scored and rid in reports,
            "lineage missing prospective plan or settlement",
        )
        plan = plans[key]
        report = reports[rid]
        _require(
            p[plan_id] == plan.event_id
            and p["holdout_evidence"] == report.event_id
            and plan.seq < report.seq < r.seq,
            "lineage score does not bind sealed campaign",
        )
        scored.add(key)
        train = plan.body["payload"][training_key]
        rows.append(
            {
                "score_id": r.event_id,
                "score_sequence": r.seq,
                "family": family,
                "plan_id": plan.event_id,
                "recipe_hash": digest(plan.body["payload"]["recipe"]),
                "training_registration": train,
                "holdout_registration": rid,
                "holdout_evidence": report.event_id,
                "interval": holdout["interval"],
                "status": p["status"],
            }
        )
    return rows


def assessments(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Chronological, immutable evaluation of previously scored dependencies."""
    result = []
    history: list[dict[str, Any]] = []
    for row in rows:
        start, end = row["interval"]
        shared = [
            old["score_id"]
            for old in history
            if old["holdout_registration"] == row["holdout_registration"]
        ]
        overlap = [
            old["score_id"]
            for old in history
            if old["holdout_registration"] != row["holdout_registration"]
            and old["interval"][0] < end
            and start < old["interval"][1]
        ]
        shared_training = [
            old["score_id"]
            for old in history
            if old["training_registration"] == row["training_registration"]
        ]
        former_holdout = [
            old["score_id"]
            for old in history
            if old["holdout_registration"] == row["training_registration"]
        ]
        # Training on a previously resolved holdout can be legitimate walk-forward,
        # but these claims must not be pooled as wholly independent validation.
        disposition = (
            "SHARED_HOLDOUT_REVIEW"
            if shared
            else "OVERLAPPING_MARKET_WINDOW_REVIEW"
            if overlap
            else "NO_PRIOR_HOLDOUT_OVERLAP_OBSERVED"
        )
        body = {
            "schema": "scorpion.research-lineage.v1",
            **row,
            "prior_shared_holdout_scores": shared,
            "prior_overlapping_window_scores": overlap,
            "prior_shared_training_scores": shared_training,
            "prior_holdout_reused_as_training": former_holdout,
            "disposition": disposition,
            "scope": "DESCRIPTIVE_SCORE_LINEAGE_NOT_INDEPENDENT_REPLICATION",
            "qualification_override": False,
            **AUTHORITY,
        }
        result.append({**body, "lineage_hash": digest(body)})
        history.append(row)
    return result


def inventory(records: list[Record]) -> dict[str, Any]:
    rows = catalog(records)
    reports = assessments(rows)
    expected = {x["score_id"]: x for x in reports}
    stored = set()
    for r in records:
        if r.body["source"] != SOURCE:
            continue
        p = r.body["payload"]
        score = p["score_id"]
        _require(
            score not in stored
            and score in expected
            and p == expected[score]
            and r.seq > p["score_sequence"]
            and r.body["source_id"] == score
            and r.body["kind"] == "RESEARCH"
            and r.body["provenance"] == "OBSERVED",
            "invalid research-lineage audit",
        )
        stored.add(score)
    return {
        "scored_attempts": len(rows),
        "unique_holdout_registrations": len({r["holdout_registration"] for r in rows}),
        "audited_attempts": len(stored),
        "pending_audits": len(rows) - len(stored),
        "dispositions": dict(Counter(x["disposition"] for x in reports)),
        "families": dict(Counter(x["family"] for x in rows)),
        "shared_training_attempts": sum(bool(x["prior_shared_training_scores"]) for x in reports),
        "reused_previous_holdout_as_training": sum(
            bool(x["prior_holdout_reused_as_training"]) for x in reports
        ),
        "not_an_independent_trial_count": True,
        **AUTHORITY,
    }


def run_due(lake: Lake, *, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid lineage batch limit")
    anchor = lake.verify()
    records = [r for r in lake.records(through=anchor[0]) if relevant(r)]
    inventory(records)
    existing = {r.body["source_id"] for r in records if r.body["source"] == SOURCE}
    pending = [p for p in assessments(catalog(records)) if p["score_id"] not in existing]
    emitted = []
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        for payload in pending[:limit]:
            key = payload["score_id"]
            old = db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
            ).fetchone()
            if old:
                _require(
                    Lake._record(old).body["payload"] == payload, "immutable lineage audit differs"
                )
                continue
            stamp = utc(datetime.now(UTC))
            eid = Lake._insert(
                db,
                Event(
                    "RESEARCH",
                    SOURCE,
                    key,
                    payload["holdout_registration"],
                    stamp,
                    stamp,
                    "OBSERVED",
                    payload,
                ).body(),
                stamp,
            )
            emitted.append(eid)
        db.commit()
    return {"audits": emitted, "remaining": max(0, len(pending) - limit), **AUTHORITY}
