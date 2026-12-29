"""Checkpointed Stock Finder replication; never an execution or live signal feed."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .ledger import GENESIS, Event, IntegrityError, Lake, digest, require_digest, utc

MAX_BYTES = 32 * 1024 * 1024
MAX_RECORDS = 10000
SCHEMA = "scorpion.research.delta.v2"


def _sequence(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise IntegrityError("invalid sequence")
    return value


def _hash(value: Any) -> str:
    if not isinstance(value, str):
        raise IntegrityError("invalid hash")
    return require_digest(value)


def _observation(body: dict[str, Any]) -> Event:
    p = body["payload"]
    if (
        set(body)
        != {
            "schema",
            "kind",
            "source_id",
            "subject",
            "session",
            "occurred",
            "available",
            "research_only",
            "payload",
            "payload_hash",
        }
        or body["schema"] != "scorpion.research.exchange.v1"
        or body["kind"] != "STOCK_OBSERVATION"
        or body["research_only"] is not True
        or p["authority"] != "RESEARCH_ONLY"
        or p["source_time_precision"] != "SESSION_DATE_ONLY"
        or p["outcome_scope"] != "HISTORICAL_RESEARCH_NOT_VERIFIED_PNL"
        or body["payload_hash"] != digest(p)
        or body["source_id"]
        != digest({"session": body["session"], "subject": body["subject"], "payload": p})
        or date.fromisoformat(body["session"]).isoformat() != body["session"]
        or body["occurred"] != body["session"] + "T00:00:00.000000+00:00"
        or utc(body["available"]) != body["available"]
        or not isinstance(body["subject"], str)
        or not 1 <= len(body["subject"]) <= 32
        or p.get("execution_authority", False) is not False
    ):
        raise IntegrityError("nonconforming historical observation")
    # Reject unknown payload fields, rather than accidentally transporting private data.
    if set(p) != {
        "outcome_tag",
        "case_kind",
        "lane",
        "morning_bucket",
        "float_known",
        "reported_pnl_pct",
        "regime",
        "regime_unknown",
        "negative_observation",
        "source_time_precision",
        "outcome_scope",
        "source_row_hash",
        "authority",
    }:
        raise IntegrityError("unexpected observation payload fields")
    return Event(
        "STOCK_OBSERVATION",
        "stock-finder",
        body["source_id"],
        body["subject"],
        body["occurred"],
        body["available"],
        "HISTORICAL",
        p,
    )


def _decode(path: Path) -> tuple[dict[str, Any], tuple[Event, ...]]:
    with path.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise IntegrityError("delta exceeds byte budget")
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, dict):
            raise IntegrityError("delta is not an object")
        manifest = dict(envelope)
        batch_hash = _hash(manifest.pop("batch_hash"))
        if (
            set(manifest)
            != {
                "schema",
                "after_sequence",
                "after_hash",
                "end_sequence",
                "end_hash",
                "source_sequence",
                "source_head",
                "research_only",
                "execution_authority",
                "records",
            }
            or manifest["schema"] != SCHEMA
            or manifest["research_only"] is not True
            or manifest["execution_authority"] is not False
            or batch_hash != digest(manifest)
        ):
            raise IntegrityError("invalid delta manifest")
        start, end, tip = (
            _sequence(manifest[k]) for k in ("after_sequence", "end_sequence", "source_sequence")
        )
        previous, end_hash, head = (
            _hash(manifest[k]) for k in ("after_hash", "end_hash", "source_head")
        )
        records = manifest["records"]
        if (
            not isinstance(records, list)
            or len(records) > MAX_RECORDS
            or end - start != len(records)
            or not start <= end <= tip
            or (start == 0 and previous != GENESIS)
            or (end == tip and end_hash != head)
            or (not records and end != tip)
        ):
            raise IntegrityError("invalid delta range")
        events = []
        for seq, record in enumerate(records, start + 1):
            if (
                set(record) != {"sequence", "previous", "record_hash", "body"}
                or _sequence(record["sequence"]) != seq
                or record["previous"] != previous
                or record["record_hash"]
                != digest({"sequence": seq, "body": record["body"], "previous": previous})
            ):
                raise IntegrityError("delta chain mismatch")
            previous = record["record_hash"]
            events.append(_observation(record["body"]))
        if previous != end_hash:
            raise IntegrityError("delta endpoint does not match chain")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise IntegrityError("malformed stock delta") from exc
    return envelope, tuple(events)


def _latest(db: sqlite3.Connection, source: str) -> tuple[int, str]:
    row = db.execute(
        "SELECT * FROM compound_events WHERE source=? AND kind='EXCHANGE_CHECKPOINT' "
        "ORDER BY seq DESC LIMIT 1",
        (source,),
    ).fetchone()
    if row is None:
        return 0, GENESIS
    rec = Lake._record(row)
    rec.verify(rec.previous)
    p = rec.body["payload"]
    return _sequence(p["end_sequence"]), _hash(p["end_hash"])


def cursor(lake: Lake, stream: str) -> tuple[int, str]:
    with lake.connection() as db:
        return _latest(db, _source(stream))


def _source(stream: str) -> str:
    if not stream or len(stream) > 100 or not all(c.isalnum() or c in "-_." for c in stream):
        raise ValueError("invalid configured stream name")
    return "stock-delta:" + stream


def _index_batch(
    db: sqlite3.Connection,
    envelope: dict[str, Any],
    events: tuple[Event, ...],
    checkpoint_id: str,
    stream: str,
    stamp: str,
) -> None:
    source = "stock-index:" + stream
    batch_id = envelope["batch_hash"]
    payload = {
        "checkpoint_id": checkpoint_id,
        "batch_hash": batch_id,
        "after_sequence": envelope["after_sequence"],
        "after_hash": envelope["after_hash"],
        "end_sequence": envelope["end_sequence"],
        "end_hash": envelope["end_hash"],
        "records": [
            [r["sequence"], r["record_hash"], r["body"]["source_id"], r["body"]["session"]]
            for r in envelope["records"]
        ],
        "execution_authority": False,
    }
    previous = db.execute(
        "SELECT * FROM compound_events WHERE source=? AND source_id=?", (source, batch_id)
    ).fetchone()
    if previous is not None:
        prior = Lake._record(previous)
        prior.verify(prior.previous)
        if prior.body["payload"] != payload:
            raise IntegrityError("existing stock source index differs from accepted batch")
        return
    for event in events:
        row = db.execute(
            "SELECT event_id FROM compound_events WHERE source=? AND source_id=?",
            (event.source, event.source_id),
        ).fetchone()
        if row is None or row[0] != event.event_id:
            raise IntegrityError("indexed observation absent from accepted ledger")
    Lake._insert(
        db,
        Event(
            "STOCK_SOURCE_INDEX",
            source,
            batch_id,
            stream,
            stamp,
            stamp,
            "OBSERVED",
            payload,
        ).body(),
        stamp,
    )


def import_delta(
    lake: Lake,
    path: Path,
    *,
    stream: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """All records and checkpoint commit together; no gaps or divergent replays."""
    source = _source(stream)
    envelope, events = _decode(path)
    start = (envelope["after_sequence"], envelope["after_hash"])
    end = (envelope["end_sequence"], envelope["end_hash"])
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        current = _latest(db, source)
        # Exact previously accepted batches may be replayed even after advancement.
        prior = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?",
            (source, envelope["batch_hash"]),
        ).fetchone()
        if prior:
            accepted = Lake._record(prior)
            accepted.verify(accepted.previous)
            if accepted.body["kind"] != "EXCHANGE_CHECKPOINT" or accepted.body["payload"] != {
                **{k: v for k, v in envelope.items() if k != "records"},
                "count": len(events),
                "stream": stream,
            }:
                raise IntegrityError("replayed batch differs from durable checkpoint")
            if events:
                _index_batch(
                    db, envelope, events, accepted.event_id, stream, utc(now or datetime.now(UTC))
                )
            db.commit()
            return {"status": "REPLAY", "inserted": 0, "cursor": current}
        if current != start:
            raise IntegrityError("delta gap or divergent source prefix")
        if not events:
            db.commit()
            return {"status": "EMPTY", "inserted": 0, "cursor": current}
        stamp = utc(now or datetime.now(UTC))
        before = Lake._head(db)[0]
        for event in events:
            Lake._insert(db, event.body(), stamp)
        inserted = Lake._head(db)[0] - before
        payload = {k: v for k, v in envelope.items() if k != "records"}
        payload.update({"count": len(events), "stream": stream})
        checkpoint = Event(
            "EXCHANGE_CHECKPOINT",
            source,
            envelope["batch_hash"],
            stream,
            stamp,
            stamp,
            "OBSERVED",
            payload,
        )
        checkpoint_id = Lake._insert(db, checkpoint.body(), stamp)
        _index_batch(db, envelope, events, checkpoint_id, stream, stamp)
        db.commit()
    return {"status": "APPLIED", "inserted": inserted, "cursor": end}
