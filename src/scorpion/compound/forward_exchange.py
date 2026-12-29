"""Durable, authenticated admission of Stock Finder aggregate forward evidence."""

from __future__ import annotations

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


def _check(record: Record, prior: dict[str, Any] | None) -> dict[str, Any]:
    p = contract.batch(record.body["payload"])
    expected = contract.endpoint(prior["certificate"]) if prior else contract.GENESIS_ACK
    if p["previous"] != expected or record.body["source_id"] != p["batch_hash"]:
        raise IntegrityError("forward evidence chain diverged")
    if record.body["kind"] != KIND or record.body["provenance"] != "OBSERVED":
        raise IntegrityError("forward import record identity mismatch")
    if prior:
        contract.progression(prior["certificate"], p["certificate"])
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
