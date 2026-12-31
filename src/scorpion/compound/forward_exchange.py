"""Durable, authenticated admission of Stock Finder aggregate forward evidence."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import forward_contract as contract
from .ledger import Event, IntegrityError, Lake, Record, utc
from .wire import publish, read_signed, signed, slot

SOURCE = "stock-forward-certificate:"
KIND = "STOCK_FORWARD_CERTIFICATE"


# Aggregate checkpoints must conserve already-scored loss mass. A new snapshot
# with no resolved outcome cannot revise an immutable previously scored Brier.
# This strengthens admission without changing the wire or scanner recipe.
def _mass(metric: float | None, n: int) -> float:
    return float(metric) * n if metric is not None else 0.0


def _bounded_increment(old: float, new: float, n: int, *, scale: int) -> float:
    delta = new - old
    tolerance = max(1e-12, 8 * math.ulp(float(max(1, scale))))
    if not math.isfinite(delta) or delta < -tolerance or delta > n + tolerance:
        raise IntegrityError("forward score mass cannot arise from newly scored outcomes")
    return min(float(n), max(0.0, delta))


def _correct_mass(accuracy: float | None, n: int) -> int:
    value = _mass(accuracy, n)
    rounded = round(value)
    if abs(value - rounded) > max(1e-12, 8 * math.ulp(float(max(1, n)))):
        raise IntegrityError("forward accuracy does not identify an integer correct count")
    return rounded


def knowledge_increment(prior: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    """Measure evidence arrival, not market-time returns or independent observations.

    Check both full scores and calibrated subsets (plus their complements).
    Adding rows cannot subtract historical score mass, even if the supplier
    signs a structurally valid cumulative checkpoint.
    """
    old_cert = prior["certificate"] if prior else None
    cert = current["certificate"]
    old_scopes = {s["scope_hash"]: s for s in old_cert["scopes"]} if old_cert else {}
    old_quality = {q["scope_hash"]: q for q in prior["quality"]} if prior else {}
    scopes = []
    for scope, quality in zip(cert["scopes"], current["quality"], strict=True):
        identity = scope["scope_hash"]
        before = old_scopes.get(identity, {})
        q0 = old_quality.get(identity, {})
        snapshots = scope["snapshots"] - before.get("snapshots", 0)
        forecasts = scope["forecast_count"] - before.get("forecast_count", 0)
        candidates = scope["candidate_symbols"] - before.get("candidate_symbols", 0)
        n0, n1 = before.get("scored", 0), scope["scored"]
        n = n1 - n0
        c0, c1 = q0.get("calibrated_scored", 0), quality["calibrated_scored"]
        i0, i1 = q0.get("issued_scored", 0), quality["issued_scored"]
        c, i = c1 - c0, i1 - i0
        if (
            min(snapshots, forecasts, candidates, n, c, i) < 0
            or forecasts > candidates
            or (snapshots == 0 and (forecasts or candidates))
            or c > n
            or i > n
        ):
            raise IntegrityError("forward immutable cohort or score subset regressed")
        masses = {}
        for key in ("brier", "prior_brier"):
            a0, a1 = _mass(q0.get(key), n0), _mass(quality[key], n1)
            b0 = _mass(q0.get("calibrated_" + key), c0)
            b1 = _mass(quality["calibrated_" + key], c1)
            total = _bounded_increment(a0, a1, n, scale=n1)
            calibrated = _bounded_increment(b0, b1, c, scale=n1)
            _bounded_increment(a0 - b0, a1 - b1, n - c, scale=n1)
            masses[key] = total
            masses["calibrated_" + key] = calibrated
        correct = _correct_mass(quality["issued_direction_accuracy"], i1) - _correct_mass(
            q0.get("issued_direction_accuracy"), i0
        )
        if not 0 <= correct <= i:
            raise IntegrityError("forward issued correctness cannot arise from new issued labels")
        scopes.append(
            {
                "scope_hash": identity,
                "new_snapshots": snapshots,
                "new_candidates": candidates,
                "new_forecasts": forecasts,
                "new_scored": n,
                "new_calibrated_scored": c,
                "new_issued_scored": i,
                "new_issued_correct": correct,
                "net_closed_unknown_change": scope["unknown_closed"]
                - before.get("unknown_closed", 0),
                "arriving_brier": masses["brier"] / n if n else None,
                "arriving_prior_brier": masses["prior_brier"] / n if n else None,
                "arriving_prior_improvement": (masses["prior_brier"] - masses["brier"]) / n
                if n
                else None,
                "arriving_calibrated_brier": masses["calibrated_brier"] / c if c else None,
                "arriving_calibrated_prior_brier": masses["calibrated_prior_brier"] / c
                if c
                else None,
                "arriving_issued_accuracy": correct / i if i else None,
            }
        )
    labels = cert["label_count"] - (old_cert["label_count"] if old_cert else 0)
    if sum(s["new_scored"] for s in scopes) > labels:
        raise IntegrityError("newly scored outcomes exceed new label events")
    start = contract.endpoint(old_cert) if old_cert else contract.GENESIS_ACK
    return {
        "prior_endpoint": start,
        "endpoint": contract.endpoint(cert),
        "new_label_records": labels,
        "initial_catchup_not_incremental_market_time": prior is None,
        "scope_increments": scopes,
        "time_basis": "CHECKPOINT_RESOLUTION_ARRIVAL_NOT_MARKET_SESSION",
        "independent_market_validation": False,
        "statistical_significance_claim": False,
        **contract.AUTHORITY,
    }


def _check(record: Record, prior: dict[str, Any] | None) -> dict[str, Any]:
    p = contract.batch(record.body["payload"])
    expected = contract.endpoint(prior["certificate"]) if prior else contract.GENESIS_ACK
    if p["previous"] != expected or record.body["source_id"] != p["batch_hash"]:
        raise IntegrityError("forward evidence chain diverged")
    if record.body["kind"] != KIND or record.body["provenance"] != "OBSERVED":
        raise IntegrityError("forward import record identity mismatch")
    if prior:
        contract.progression(prior["certificate"], p["certificate"])
    knowledge_increment(prior, p)
    return p


def _history(db: sqlite3.Connection, stream: str) -> list[dict[str, Any]]:
    prior = None
    history = []
    for row in db.execute(
        "SELECT * FROM compound_events WHERE source=? ORDER BY seq", (SOURCE + stream,)
    ):
        record = Lake._record(row)
        record.verify(record.previous)
        prior = _check(record, prior)
        history.append(prior)
    return history


def import_forward(
    lake: Lake, value: dict[str, Any], *, stream: str, now: datetime | None = None
) -> dict[str, Any]:
    """Caller must authenticate the wire first. Serialize admission with cursor check."""
    batch = contract.batch(value)
    slot(Path("."), stream, "FORWARD_ACK")
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        history = _history(db, stream)
        for existing in history:
            if existing["batch_hash"] == batch["batch_hash"]:
                db.commit()
                return {"status": "FORWARD_REPLAY", **contract.AUTHORITY}
        previous = history[-1] if history else None
        prior = contract.endpoint(previous["certificate"]) if previous else contract.GENESIS_ACK
        if batch["previous"] != prior:
            raise IntegrityError("forward delta does not match durable cursor")
        cert = batch["certificate"]
        if previous:
            contract.progression(previous["certificate"], cert)
        knowledge_increment(previous, batch)
        stamp = utc(now or datetime.now(UTC))
        if contract.stamp(cert["evaluation_cutoff"]) > contract.stamp(stamp):
            raise IntegrityError("certificate cutoff exceeds receiver time")
        body = Event(
            KIND,
            SOURCE + stream,
            batch["batch_hash"],
            "aggregate-forward-evidence",
            stamp,
            stamp,
            "OBSERVED",
            batch,
        ).body()
        Lake._insert(db, body, stamp)
        db.commit()
    return {"status": "FORWARD_ADMITTED", "cursor": contract.endpoint(cert), **contract.AUTHORITY}


def consume_forward(lake: Lake, root: Path, *, stream: str, key: bytes) -> dict[str, Any]:
    """Repair an ACK only from durable history; never trust a spool ACK as truth."""
    with lake.connection() as db:
        history = _history(db, stream)
    current = contract.endpoint(history[-1]["certificate"]) if history else contract.GENESIS_ACK
    ack_path = slot(root, stream, "FORWARD_ACK")
    if ack_path.exists() or ack_path.is_symlink():
        prior = contract.ack(read_signed(ack_path, stream, "FORWARD_ACK", key))
        known = [contract.GENESIS_ACK, *(contract.endpoint(p["certificate"]) for p in history)]
        if prior not in known:
            raise IntegrityError("forward ACK is not in accepted receiver history")
    path = slot(root, stream, "FORWARD_DELTA", current["sequence"])
    if path.exists() or path.is_symlink():
        value = read_signed(path, stream, "FORWARD_DELTA", key)
        if value.get("previous") != current:
            raise IntegrityError("forward spool slot does not bind durable cursor")
        result = import_forward(lake, value, stream=stream)
    else:
        result = {"status": "WAITING_FOR_FORWARD_DELTA", **contract.AUTHORITY}
    with lake.connection() as db:
        history = _history(db, stream)
    current = contract.endpoint(history[-1]["certificate"]) if history else contract.GENESIS_ACK
    publish(ack_path, signed(stream, "FORWARD_ACK", current, key), replace=True)
    return {**result, "acknowledged": current}


def _assessment(scope: dict[str, Any], quality: dict[str, Any]) -> dict[str, Any]:
    """Descriptive review queue, never qualification or profitability."""
    low, high = quality["prior_improvement_lower"], quality["prior_improvement_upper"]
    coverage = scope["scored"] / scope["closed"] if scope["closed"] else None
    state = "INSUFFICIENT_EVIDENCE"
    if high is not None and scope["snapshots"] >= 10 and scope["closed"] >= 100:
        if high < 0:
            state = "REVIEW_UNDERPERFORMING_PRIOR"
        elif coverage is not None and coverage >= 0.9 and low is not None and low > 0:
            state = "BOUNDED_DESCRIPTIVE_PRIOR_BENEFIT"
        else:
            state = "REVIEW_UNRESOLVED_OR_LOW_COVERAGE"
    return {
        **quality,
        "scored_closed_coverage": coverage,
        "research_review_status": state,
        "missingness_bounds_not_confidence_intervals": True,
        "statistical_significance_claim": False,
        **contract.AUTHORITY,
    }


def inventory(records: Iterable[Record]) -> dict[str, Any]:
    streams: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        source = record.body["source"]
        if not source.startswith(SOURCE):
            raise IntegrityError("invalid forward source")
        chain = streams.setdefault(source.removeprefix(SOURCE), [])
        chain.append(_check(record, chain[-1] if chain else None))
    result = []
    for stream, chain in sorted(streams.items()):
        latest = chain[-1]["certificate"]
        first = chain[0]["certificate"]
        # Keep the public inventory bounded; the complete immutable checkpoints
        # remain in the ledger. The first increment is historical catch-up.
        recent = []
        for j in range(max(0, len(chain) - 10), len(chain)):
            recent.append(knowledge_increment(chain[j - 1] if j else None, chain[j]))
        result.append(
            {
                "stream_hash": contract.digest(stream),
                "journal_name": latest["journal_name"],
                "accepted_checkpoints": len(chain),
                "first": contract.endpoint(first),
                "latest": contract.endpoint(latest),
                "evaluation_cutoff": latest["evaluation_cutoff"],
                "snapshot_count": latest["snapshot_count"],
                "forecast_count": latest["forecast_count"],
                "label_count": latest["label_count"],
                "scope_inventory": latest["scopes"],
                "quality_projection": [
                    _assessment(s, q)
                    for s, q in zip(latest["scopes"], chain[-1]["quality"], strict=True)
                ],
                "observed_scope_count": len(latest["scopes"]),
                "recent_knowledge_increments": recent,
                "score_mass_conservation_checked": True,
                "additional_journal_events_since_first": (
                    latest["journal_anchor"][0] - first["journal_anchor"][0]
                ),
            }
        )
    return {
        "streams": result,
        "cross_stream_counts_pooled": False,
        "source_validation": "AUTHENTICATED_SUPPLIER_REPLAY_ASSERTION",
        "independent_market_validation": False,
        "external_timestamp_verified": False,
        "actual_fill_claim": False,
        "return_claim": False,
        **contract.AUTHORITY,
    }
