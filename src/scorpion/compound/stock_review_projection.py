"""Independent Stock Finder review-corpus commitment from admitted source chains.

Only the exact receipt-covered source prefix is comparable; later observations
await their capture receipts. No cross-stream mixing. This reconstruction uses
the same published wire contract but no Stock Finder code or atlas claims.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .ledger import GENESIS, IntegrityError, Record, digest

SCHEMA = "scorpion.stock.review-projection.v1"
KINDS = {
    "STOCK_OBSERVATION",
    "STOCK_SOURCE_INDEX",
    "STOCK_CAPTURE",
    "STOCK_CAPTURE_CHECKPOINT",
    "EXCHANGE_CHECKPOINT",
}


def _unit(
    day: str, symbol: str, records: list[Record], membership: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    bodies = [r.body for r in records]
    ids = sorted(b["source_id"] for b in bodies)
    ps = [b["payload"] for b in bodies]
    semantic = sorted({digest({k: v for k, v in p.items() if k != "source_row_hash"}) for p in ps})
    tags = {p["outcome_tag"] for p in ps}
    negative = {p["negative_observation"] for p in ps}
    contexts = sorted(
        {
            digest(
                {
                    k: p[k]
                    for k in ("lane", "regime", "morning_bucket", "float_known", "regime_unknown")
                }
            )
            for p in ps
        }
    )
    reasons = [
        code
        for code, condition in (
            ("UNRECEIPTED_REVISION", any(not membership[i] for i in ids)),
            (
                "CURRICULUM_HASH_UNDECLARED_FOR_REVISION",
                any(
                    not any(
                        r["source_artifacts"] is not None
                        and r["source_artifacts"]["curriculum"] is not None
                        for r in membership[i]
                    )
                    for i in ids
                ),
            ),
            ("SEMANTIC_REVISION_CONFLICT", len(semantic) > 1),
            ("LABEL_DISAGREEMENT", len(tags) > 1 or len(negative) > 1),
            ("UNKNOWN_OUTCOME", any(t in {"UNKNOWN", ""} for t in tags)),
            (
                "UNKNOWN_REPORTED_REGIME",
                any(p["regime_unknown"] is not False or not p["regime"] for p in ps),
            ),
            ("UNKNOWN_FLOAT", any(p["float_known"] is not True for p in ps)),
        )
        if condition
    ]
    return {
        "unit_id": digest([day, symbol]),
        "session": day,
        "cohort": "QUARANTINE"
        if reasons
        else ("HARD_NEGATIVE_REVIEW" if negative == {True} else "OTHER_REPORTED_REVIEW"),
        "quarantine_reasons": reasons,
        "observation_ids": ids,
        "capture_ids": sorted({c["capture_id"] for i in ids for c in membership[i]}),
        "semantic_variant_ids": semantic,
        "reported_context_ids": contexts,
    }


def _project(
    stream: str,
    checkpoint: Record,
    indexes: list[Record],
    captures: list[Record],
    observations: dict[str, Record],
    checkpoints: dict[str, Record],
) -> dict[str, Any]:
    cp = checkpoint.body["payload"]
    ceiling = cp["last_observation_sequence"]
    capture_end = cp["end_sequence"]
    # Reproduce original observation-chain bytes in source sequence; do not
    # treat the receiver's event sequence as the publisher's sequence.
    source_hashes = {0: GENESIS}
    positions: dict[str, tuple[int, str, Record]] = {}
    tip, previous = 0, GENESIS
    for index in sorted(indexes, key=lambda r: r.body["payload"]["after_sequence"]):
        if index.seq >= checkpoint.seq or tip >= ceiling:
            continue
        p = index.body["payload"]
        received = checkpoints.get(p["checkpoint_id"])
        if (
            received is None
            or received.seq >= index.seq
            or received.body["source"] != "stock-delta:" + stream
            or received.body["source_id"] != p["batch_hash"]
            or p["after_sequence"] != tip
            or p["after_hash"] != previous
            or p["execution_authority"] is not False
            or received.body["payload"]["count"] != len(p["records"])
            or any(
                received.body["payload"][k] != p[k]
                for k in ("after_sequence", "after_hash", "end_sequence", "end_hash")
            )
        ):
            raise IntegrityError("review projection source index discontinuity")
        for n, h, oid, day in p["records"]:
            r = observations.get(oid)
            if r is None or r.seq >= received.seq or oid in positions:
                raise IntegrityError("review projection source observation absent or duplicated")
            b = r.body
            source_body = {
                "schema": "scorpion.research.exchange.v1",
                "kind": "STOCK_OBSERVATION",
                "source_id": oid,
                "subject": b["subject"],
                "session": day,
                "occurred": b["occurred"],
                "available": b["available"],
                "research_only": True,
                "payload": b["payload"],
                "payload_hash": digest(b["payload"]),
            }
            if (
                n != tip + 1
                or b["occurred"][:10] != day
                or h != digest({"sequence": n, "body": source_body, "previous": previous})
            ):
                raise IntegrityError("review projection source observation hash mismatch")
            tip, previous = n, h
            source_hashes[n] = h
            positions[oid] = (n, day, r)
        if (tip, previous) != (p["end_sequence"], p["end_hash"]):
            raise IntegrityError("review projection index endpoint mismatch")
    if ceiling not in source_hashes:
        raise IntegrityError("review projection receipt references missing index")
    membership: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seq, previous, last_observation = 0, GENESIS, 0
    for r in sorted(captures, key=lambda v: v.body["payload"]["receipt_sequence"]):
        if r.seq >= checkpoint.seq:
            continue
        seq += 1
        p = r.body["payload"]
        original = {k: v for k, v in p.items() if k not in {"receipt_sequence", "receipt_hash"}}
        obs_seq, obs_hash = p["observation_anchor"]
        capture_hash = digest({"sequence": seq, "body": original, "previous": previous})
        if (
            p["receipt_sequence"] != seq
            or p["receipt_hash"] != capture_hash
            or p["capture_id"] != r.body["source_id"]
            or p["capture_id"]
            != digest(
                {
                    k: p[k]
                    for k in ("schema", "session", "observation_ids", "source_artifacts", "scope")
                }
            )
            or p["execution_authority"] is not False
            or not last_observation <= obs_seq <= ceiling
            or source_hashes.get(obs_seq) != obs_hash
            or p["observation_ids"] != sorted(set(p["observation_ids"]))
        ):
            raise IntegrityError("review projection capture chain mismatch")
        for oid in p["observation_ids"]:
            position = positions.get(oid)
            if position is None or position[0] > obs_seq or position[1] != p["session"]:
                raise IntegrityError("review projection capture membership mismatch")
            membership[oid].append(original)
        last_observation, previous = obs_seq, capture_hash
    if (seq, previous, last_observation) != (capture_end, cp["end_hash"], ceiling):
        raise IntegrityError("review projection capture endpoint mismatch")
    groups: dict[tuple[str, str], list[Record]] = defaultdict(list)
    for _, (n, day, r) in positions.items():
        if n <= ceiling:
            groups[(day, r.body["subject"])].append(r)
    units = [_unit(day, symbol, rows, membership) for (day, symbol), rows in groups.items()]
    units.sort(key=lambda x: (x["session"], x["unit_id"]))
    projection = {
        "schema": SCHEMA,
        "observation_anchor": [ceiling, source_hashes[ceiling]],
        "receipt_anchor": [capture_end, previous],
        "units": units,
    }
    return {
        "stream_hash": digest(stream),
        "observation_anchor": projection["observation_anchor"],
        "receipt_anchor": projection["receipt_anchor"],
        "review_projection_hash": digest(projection),
        "units": len(units),
        "cohorts": dict(Counter(u["cohort"] for u in units)),
        "quarantine_reason_counts": dict(
            Counter(reason for u in units for reason in u["quarantine_reasons"])
        ),
        "scope": "EXACT_RECEIPT_COVERED_HISTORICAL_SOURCE_PREFIX",
        "publisher_summary_used": False,
        "source_artifact_bytes_verified": False,
        "execution_authority": False,
        "promotion_authority": False,
    }


def projections(records: list[Record]) -> list[dict[str, Any]]:
    """Consume only records from the evidence-room's verified prefix."""
    observations = {}
    checkpoint_by_id = {}
    index_by_stream: dict[str, list[Record]] = defaultdict(list)
    capture_by_stream: dict[str, list[Record]] = defaultdict(list)
    newest: dict[str, Record] = {}
    for r in records:
        b = r.body
        source = b["source"]
        if (
            b["kind"] == "STOCK_OBSERVATION"
            and source == "stock-finder"
            and b["provenance"] == "HISTORICAL"
        ):
            observations[b["source_id"]] = r
        elif b["kind"] == "EXCHANGE_CHECKPOINT" and source.startswith("stock-delta:"):
            checkpoint_by_id[r.event_id] = r
        elif b["kind"] == "STOCK_SOURCE_INDEX" and source.startswith("stock-index:"):
            index_by_stream[source.removeprefix("stock-index:")].append(r)
        elif b["kind"] == "STOCK_CAPTURE" and source.startswith("stock-capture:"):
            capture_by_stream[source.removeprefix("stock-capture:")].append(r)
        elif b["kind"] == "STOCK_CAPTURE_CHECKPOINT" and source.startswith("stock-capture-delta:"):
            newest[source.removeprefix("stock-capture-delta:")] = r
    return [
        _project(
            stream,
            record,
            index_by_stream[stream],
            capture_by_stream[stream],
            observations,
            checkpoint_by_id,
        )
        for stream, record in sorted(newest.items())
    ]
