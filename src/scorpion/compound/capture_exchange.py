"""Second-chain Stock Finder capture receipt admission with exact source membership.

Receipts are evidence of historical supplied inputs, not prospective signals.
Observation receipt anchors and each member are reconciled against immutable
indices derived from already accepted source deltas. A legacy missing index
must be restored from the original signed delta, never guessed.
"""

from __future__ import annotations

import sqlite3
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .exchange import cursor, import_delta
from .ledger import GENESIS, Event, IntegrityError, Lake, digest, utc
from .wire import canonical, position, publish, read_signed, signed, slot

SCHEMA = "scorpion.stock.capture-delta.v1"
RECEIPT_SCHEMA = "scorpion.stock.research-census.v1"
MAX_RECEIPTS = 1000
MAX_MEMBERS = 10000
MAX_BATCH_MEMBERS = 100000


class MissingSourceIndex(IntegrityError):
    def __init__(self, after_sequence: int):
        super().__init__("legacy source index unavailable; replay original authenticated delta")
        self.after_sequence = after_sequence


def _hash(x: Any) -> str:
    return position({"sequence": 0, "head": x})[1]


def _seq(x: Any) -> int:
    return position({"sequence": x, "head": GENESIS})[0]


def _anchor(x: Any) -> tuple[int, str]:
    if not isinstance(x, list) or len(x) != 2:
        raise IntegrityError("invalid capture anchor")
    return position({"sequence": x[0], "head": x[1]})


def _latest(db: sqlite3.Connection, stream: str) -> tuple[int, str, int]:
    row = db.execute(
        "SELECT * FROM compound_events WHERE kind='STOCK_CAPTURE_CHECKPOINT' AND source=? "
        "ORDER BY seq DESC LIMIT 1",
        ("stock-capture-delta:" + stream,),
    ).fetchone()
    if row is None:
        return 0, GENESIS, 0
    r = Lake._record(row)
    r.verify(r.previous)
    p = r.body["payload"]
    return _seq(p["end_sequence"]), _hash(p["end_hash"]), _seq(p["last_observation_sequence"])


def capture_cursor(lake: Lake, stream: str) -> tuple[int, str]:
    with lake.connection() as db:
        seq, head, _ = _latest(db, stream)
        return seq, head


def _source_positions(
    db: sqlite3.Connection,
    stream: str,
    through: int,
) -> tuple[dict[int, str], dict[str, tuple[int, str]]]:
    """Verify contiguous source-index lineage and retrieve exact membership."""
    hashes = {0: GENESIS}
    members: dict[str, tuple[int, str]] = {}
    seq, head = 0, GENESIS
    if through == 0:
        return hashes, members
    rows = db.execute(
        "SELECT * FROM compound_events WHERE kind='STOCK_SOURCE_INDEX' AND source=? "
        "ORDER BY CAST(json_extract(payload,'$.after_sequence') AS INTEGER)",
        ("stock-index:" + stream,),
    )
    for row in rows:
        r = Lake._record(row)
        r.verify(r.previous)
        p = r.body["payload"]
        after = _seq(p["after_sequence"])
        if after > seq:
            raise MissingSourceIndex(seq)
        if (
            after != seq
            or p["after_hash"] != head
            or p["batch_hash"] != r.body["source_id"]
            or p["execution_authority"] is not False
        ):
            raise IntegrityError("source index chain diverged")
        accepted = db.execute(
            "SELECT * FROM compound_events WHERE event_id=?", (p["checkpoint_id"],)
        ).fetchone()
        if accepted is None:
            raise IntegrityError("source index missing accepted checkpoint")
        ck = Lake._record(accepted)
        ck.verify(ck.previous)
        q = ck.body["payload"]
        if (
            ck.body["kind"] != "EXCHANGE_CHECKPOINT"
            or ck.body["source"] != "stock-delta:" + stream
            or ck.body["source_id"] != p["batch_hash"]
            or ck.seq >= r.seq
            or any(q[k] != p[k] for k in ("after_sequence", "after_hash", "end_sequence", "end_hash"))
            or q["count"] != len(p["records"])
        ):
            raise IntegrityError("source index not linked to accepted delta")
        for item in p["records"]:
            if not isinstance(item, list) or len(item) != 4:
                raise IntegrityError("invalid source position")
            n, h, identity, day = item
            if (
                _seq(n) != seq + 1
                or not isinstance(day, str)
                or date.fromisoformat(day).isoformat() != day
            ):
                raise IntegrityError("source index sequence/session mismatch")
            if _hash(identity) in members:
                raise IntegrityError("source observation identity duplicated")
            # Reconstruct the exact Stock Finder exchange body from the already
            # admitted historical event, then check every original source hash.
            found = db.execute(
                "SELECT * FROM compound_events WHERE source='stock-finder' AND source_id=?",
                (identity,),
            ).fetchone()
            if found is None:
                raise IntegrityError("indexed historical observation missing")
            obs = Lake._record(found)
            obs.verify(obs.previous)
            b = obs.body
            payload = b["payload"]
            body = {
                "schema": "scorpion.research.exchange.v1",
                "kind": "STOCK_OBSERVATION",
                "source_id": identity,
                "subject": b["subject"],
                "session": day,
                "occurred": b["occurred"],
                "available": b["available"],
                "research_only": True,
                "payload": payload,
                "payload_hash": digest(payload),
            }
            if (
                obs.seq >= ck.seq
                or b["kind"] != "STOCK_OBSERVATION"
                or b["provenance"] != "HISTORICAL"
                or b["occurred"][:10] != day
                or _hash(h) != digest({"sequence": n, "body": body, "previous": head})
            ):
                raise IntegrityError("source position does not reproduce historical observation")
            seq, head = n, h
            hashes[seq] = head
            members[identity] = (seq, day)
        if (seq, head) != (_seq(p["end_sequence"]), _hash(p["end_hash"])):
            raise IntegrityError("source index endpoint mismatch")
        if seq >= through:
            return hashes, members
    raise MissingSourceIndex(seq)


def import_capture_delta(
    lake: Lake,
    batch: dict[str, Any],
    *,
    stream: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Commit all capture receipt rows/checkpoint together; call after transport authentication."""
    try:
        fields = {k: v for k, v in batch.items() if k != "batch_hash"}
        if (
            set(fields)
            != {
                "schema",
                "after_sequence",
                "after_hash",
                "end_sequence",
                "end_hash",
                "observation_ack",
                "records",
                "research_only",
                "execution_authority",
            }
            or fields["schema"] != SCHEMA
            or fields["research_only"] is not True
            or fields["execution_authority"] is not False
            or _hash(batch["batch_hash"]) != digest(fields)
        ):
            raise IntegrityError("invalid capture delta manifest")
        start = (_seq(fields["after_sequence"]), _hash(fields["after_hash"]))
        end = (_seq(fields["end_sequence"]), _hash(fields["end_hash"]))
        acknowledged = _anchor(fields["observation_ack"])
        records = fields["records"]
        if (
            not isinstance(records, list)
            or not 1 <= len(records) <= MAX_RECEIPTS
            or end[0] - start[0] != len(records)
        ):
            raise IntegrityError("invalid capture delta range")
    except (KeyError, TypeError, ValueError) as exc:
        raise IntegrityError("malformed capture delta") from exc
    source = "stock-capture-delta:" + stream
    # Querying observation cursor before the transaction is conservative: it
    # can only advance, and the source position is revalidated inside.
    observed = cursor(lake, stream)
    if acknowledged[0] > observed[0]:
        raise IntegrityError("capture delta precedes durable observation admission")
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        cur_seq, cur_head, last_obs_seq = _latest(db, stream)
        prior = db.execute(
            "SELECT event_id FROM compound_events WHERE source=? AND source_id=?",
            (source, batch["batch_hash"]),
        ).fetchone()
        if prior:
            return {"status": "REPLAY", "inserted": 0, "cursor": [cur_seq, cur_head]}
        if (cur_seq, cur_head) != start:
            raise IntegrityError("capture delta gap or divergent receipt prefix")
        hashes, members = _source_positions(db, stream, acknowledged[0])
        if hashes.get(acknowledged[0]) != acknowledged[1]:
            raise IntegrityError("capture observation ACK prefix disagrees")
        stamp = utc(now or datetime.now(UTC))
        previous = cur_head
        events = []
        total_members = 0
        for n, r in enumerate(records, cur_seq + 1):
            try:
                b = r["body"]
                if (
                    set(r) != {"sequence", "previous", "record_hash", "body"}
                    or _seq(r["sequence"]) != n
                    or r["previous"] != previous
                    or _hash(r["record_hash"])
                    != digest({"sequence": n, "body": b, "previous": previous})
                    or set(b)
                    != {
                        "schema",
                        "session",
                        "observation_ids",
                        "source_artifacts",
                        "scope",
                        "capture_id",
                        "captured_at",
                        "observation_anchor",
                        "research_only",
                        "execution_authority",
                    }
                    or b["schema"] != RECEIPT_SCHEMA
                    or b["scope"] != "SUPPLIED_HISTORICAL_ROWS_ONLY"
                    or b["research_only"] is not True
                    or b["execution_authority"] is not False
                ):
                    raise IntegrityError("malformed capture receipt chain")
                day = b["session"]
                if date.fromisoformat(day).isoformat() != day:
                    raise IntegrityError("invalid capture session")
                ids = b["observation_ids"]
                artifacts = b["source_artifacts"]
                anchor = _anchor(b["observation_anchor"])
                if (
                    not isinstance(ids, list)
                    or len(ids) > MAX_MEMBERS
                    or ids != sorted(set(ids))
                    or not last_obs_seq <= anchor[0] <= acknowledged[0]
                    or hashes.get(anchor[0]) != anchor[1]
                    or any(
                        _hash(x) not in members or members[x][0] > anchor[0] or members[x][1] != day
                        for x in ids
                    )
                    or (
                        artifacts is not None
                        and (
                            not isinstance(artifacts, dict)
                            or set(artifacts) != {"curriculum", "followthrough", "verdict"}
                            or any(v is not None and _hash(v) != v for v in artifacts.values())
                        )
                    )
                    or utc(b["captured_at"]) != b["captured_at"]
                    or day > b["captured_at"][:10]
                    or b["captured_at"] > stamp
                ):
                    raise IntegrityError("capture receipt membership, source scope or time mismatch")
                total_members += len(ids)
                if total_members > MAX_BATCH_MEMBERS:
                    raise IntegrityError("capture batch membership budget exceeded")
                identity = {
                    k: b[k]
                    for k in ("schema", "session", "observation_ids", "source_artifacts", "scope")
                }
                if _hash(b["capture_id"]) != digest(identity):
                    raise IntegrityError("capture identity mismatch")
                last_obs_seq = anchor[0]
                previous = r["record_hash"]
                events.append(
                    Event(
                        "STOCK_CAPTURE",
                        "stock-capture:" + stream,
                        b["capture_id"],
                        day,
                        day + "T00:00:00.000000+00:00",
                        b["captured_at"],
                        "HISTORICAL",
                        {**b, "receipt_sequence": n, "receipt_hash": previous},
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise IntegrityError("invalid capture receipt") from exc
        if previous != end[1]:
            raise IntegrityError("capture endpoint mismatch")
        for event in events:
            Lake._insert(db, event.body(), stamp)
        checkpoint = {k: v for k, v in batch.items() if k != "records"}
        checkpoint["last_observation_sequence"] = last_obs_seq
        Lake._insert(
            db,
            Event(
                "STOCK_CAPTURE_CHECKPOINT",
                source,
                batch["batch_hash"],
                stream,
                stamp,
                stamp,
                "OBSERVED",
                checkpoint,
            ).body(),
            stamp,
        )
        db.commit()
    return {"status": "APPLIED", "inserted": len(events), "cursor": list(end)}


def consume_captures(lake: Lake, root: Path, *, stream: str, key: bytes) -> dict[str, Any]:
    current = capture_cursor(lake, stream)
    ack = slot(root, stream, "CAPTURE_ACK")
    if ack.exists():
        prior = position(read_signed(ack, stream, "CAPTURE_ACK", key))
        if prior[0] > current[0] or (prior[0] == current[0] and prior != current):
            raise IntegrityError("capture ACK ahead of durable receipt cursor")
    path = slot(root, stream, "CAPTURE_DELTA", current[0])
    if path.exists():
        batch = read_signed(path, stream, "CAPTURE_DELTA", key)
        if (batch["after_sequence"], batch["after_hash"]) != current:
            raise IntegrityError("capture delta does not match durable cursor")
        try:
            result = import_capture_delta(lake, batch, stream=stream)
        except MissingSourceIndex as exc:
            # Recover one legacy index per poll from the exact original signed
            # observation delta, which must already be durably accepted.
            archived = slot(root, stream, "DELTA", exc.after_sequence)
            if not archived.exists():
                return {
                    "status": "WAITING_FOR_ARCHIVED_DELTA",
                    "missing_after_sequence": exc.after_sequence,
                    "execution_authority": False,
                }
            original = read_signed(archived, stream, "DELTA", key)
            if original["end_sequence"] > cursor(lake, stream)[0]:
                raise IntegrityError(
                    "legacy index replay exceeds admitted observation prefix"
                ) from exc
            with tempfile.TemporaryDirectory() as directory:
                raw = Path(directory) / "delta.json"
                raw.write_bytes(canonical(original))
                replay = import_delta(lake, raw, stream=stream)
                if replay["status"] != "REPLAY":
                    raise IntegrityError(
                        "legacy index restoration did not match prior accepted batch"
                    ) from exc
            return {"status": "RESTORED_LEGACY_INDEX", "execution_authority": False}
    else:
        result = {"status": "WAITING_FOR_CAPTURE_DELTA", "inserted": 0, "cursor": list(current)}
    end = capture_cursor(lake, stream)
    publish(
        ack, signed(stream, "CAPTURE_ACK", {"sequence": end[0], "head": end[1]}, key), replace=True
    )
    return {**result, "acknowledged": list(end), "execution_authority": False}
