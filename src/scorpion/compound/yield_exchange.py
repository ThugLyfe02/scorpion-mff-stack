"""Detached aggregate yield admission bound to accepted forward certificates.

The producer replays its journal; the receiver checks authentication, lineage
and conservation, not independently observed market truth. Scope and recipe
identities remain separate, and no data is converted into trading authority.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import forward_contract as contract
from .forward_exchange import SOURCE as FORWARD_SOURCE
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .wire import read_signed, slot

SOURCE = "stock-yield:"
SCHEMA = "scorpion.stock.yield-transfer.v1"
SCOPE_FIELDS = (
    "snapshots",
    "closed_sessions",
    "pending_sessions",
    "empty_sessions",
    "candidates",
    "matched_labels",
    "rejected",
    "closed_unknown",
    "pending_candidates",
    "complete_blocks",
    "supported_descriptive_blocks",
    "distinct_failure_signatures",
    "failure_contrast_occurrences",
)
ARTIFACT_FLAGS = {
    "report_count_is_knowledge": False,
    "compute_cost_observed": False,
    "roi_claim": False,
    "cross_scope_performance_pooled": False,
    "actual_fill_claim": False,
    **contract.AUTHORITY,
}
ARTIFACT_FIELDS = {
    "schema",
    "trajectory_hash",
    "replay_certificate_hash",
    "journal_anchor",
    "evaluation_cutoff",
    "unique_journal_events",
    "unique_snapshot_events",
    "unique_label_events",
    "scope_accounts",
    "evidence_yield_hash",
    *ARTIFACT_FLAGS,
}


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise IntegrityError(reason)


def channel(stream: str) -> str:
    slot(Path("."), stream, "FORWARD_ACK")
    return "yield-" + digest(stream)[:40]


def validate(batch: dict[str, Any], certificate: dict[str, Any]) -> dict[str, Any]:
    cert = contract.certificate(certificate)
    _require(
        set(batch)
        == {
            "schema",
            "endpoint",
            "reporting_recipe_hash",
            "artifact",
            "batch_hash",
            *contract.AUTHORITY,
        }
        and batch["schema"] == SCHEMA,
        "invalid yield batch schema",
    )
    contract.check_authority(batch)
    _require(
        batch["batch_hash"] == digest({k: v for k, v in batch.items() if k != "batch_hash"}),
        "yield batch digest mismatch",
    )
    contract.hash_value(batch["reporting_recipe_hash"])
    _require(
        contract.ack(batch["endpoint"]) == contract.endpoint(cert),
        "yield does not bind accepted certificate",
    )
    a = batch["artifact"]
    _require(
        isinstance(a, dict)
        and set(a) == ARTIFACT_FIELDS
        and a["schema"] == "scorpion.stock.evidence-yield.v1",
        "invalid yield artifact schema",
    )
    _require(
        all(a[k] is v for k, v in ARTIFACT_FLAGS.items()),
        "yield artifact authority or claim mismatch",
    )
    for key in ("trajectory_hash", "replay_certificate_hash", "evidence_yield_hash"):
        contract.hash_value(a[key])
    _require(
        a["evidence_yield_hash"]
        == digest({k: v for k, v in a.items() if k != "evidence_yield_hash"}),
        "yield artifact digest mismatch",
    )
    _require(
        a["replay_certificate_hash"] == cert["replay_certificate_hash"]
        and a["journal_anchor"] == cert["journal_anchor"]
        and a["evaluation_cutoff"] == cert["evaluation_cutoff"],
        "yield artifact lineage mismatch",
    )
    total, snapshots, labels = (
        contract.count(a[k])
        for k in ("unique_journal_events", "unique_snapshot_events", "unique_label_events")
    )
    _require(
        total == cert["journal_anchor"][0]
        and snapshots == cert["snapshot_count"]
        and labels == cert["label_count"]
        and total == snapshots + labels,
        "yield journal conservation mismatch",
    )
    accounts = a["scope_accounts"]
    _require(
        isinstance(accounts, list) and len(accounts) == len(cert["scopes"]),
        "yield scope denominator mismatch",
    )
    for row, scope in zip(accounts, cert["scopes"], strict=True):
        _require(
            isinstance(row, dict)
            and set(row) == {"scope_hash", *SCOPE_FIELDS}
            and row["scope_hash"] == scope["scope_hash"],
            "yield scope identity mismatch",
        )
        for key in SCOPE_FIELDS:
            contract.count(row[key])
        _require(
            row["snapshots"] == scope["snapshots"]
            and row["candidates"] == scope["candidate_symbols"],
            "yield scope differs from certificate",
        )
        _require(
            row["closed_sessions"] + row["pending_sessions"] == row["snapshots"]
            and row["empty_sessions"] <= row["snapshots"],
            "yield session conservation mismatch",
        )
        _require(
            row["matched_labels"]
            + row["rejected"]
            + row["closed_unknown"]
            + row["pending_candidates"]
            == row["candidates"],
            "yield candidate conservation mismatch",
        )
        # A session can remain open despite individual scored labels. Session-closed
        # counts therefore cannot exceed (but need not equal) certificate counts.
        _require(
            row["matched_labels"] <= scope["scored"]
            and row["closed_unknown"] <= scope["unknown_closed"]
            and row["rejected"] <= scope["candidate_symbols"] - scope["forecast_count"],
            "yield dispositions exceed certified support",
        )
        _require(
            row["supported_descriptive_blocks"]
            <= row["complete_blocks"]
            <= row["closed_sessions"] // 5
            and row["distinct_failure_signatures"]
            <= row["failure_contrast_occurrences"]
            <= 2 * max(0, row["complete_blocks"] - 1),
            "yield block or failure counts impossible",
        )
    return dict(a)


def progression(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    a, b = old["artifact"], new["artifact"]
    _require(
        new["endpoint"]["sequence"] > old["endpoint"]["sequence"]
        and contract.stamp(b["evaluation_cutoff"]) >= contract.stamp(a["evaluation_cutoff"]),
        "yield checkpoint reordered",
    )
    previous = {r["scope_hash"]: r for r in a["scope_accounts"]}
    current = {r["scope_hash"]: r for r in b["scope_accounts"]}
    _require(previous.keys() <= current.keys(), "yield scope disappeared")
    same = old["reporting_recipe_hash"] == new["reporting_recipe_hash"]
    for identity, before in previous.items():
        after = current[identity]
        fields: tuple[str, ...] = (
            "snapshots",
            "candidates",
            "closed_sessions",
            "empty_sessions",
            "matched_labels",
            "rejected",
            "closed_unknown",
        )
        if same:
            fields += (
                "complete_blocks",
                "supported_descriptive_blocks",
                "distinct_failure_signatures",
                "failure_contrast_occurrences",
            )
        _require(all(after[k] >= before[k] for k in fields), "yield cumulative disposition regressed")
        if after["snapshots"] == before["snapshots"]:
            _require(
                after["candidates"] == before["candidates"]
                and after["empty_sessions"] == before["empty_sessions"],
                "yield immutable opportunity mass changed",
            )
    snaps = b["unique_snapshot_events"] - a["unique_snapshot_events"]
    labels = b["unique_label_events"] - a["unique_label_events"]
    _require(
        min(snaps, labels) >= 0
        and snaps + labels == new["endpoint"]["sequence"] - old["endpoint"]["sequence"],
        "yield growth cannot reconcile",
    )
    return {"new_snapshots": snaps, "new_labels": labels, "reporting_recipe_continuous": same}


def _forward(records: Iterable[Record], stream: str) -> dict[str, Record]:
    return {
        r.body["payload"]["certificate"]["replay_certificate_hash"]: r
        for r in records
        if r.body["source"] == FORWARD_SOURCE + stream
    }


def _check(r: Record, cert: Record) -> dict[str, Any]:
    p = r.body["payload"]
    _require(
        r.body["kind"] == "RESEARCH"
        and r.body["provenance"] == "OBSERVED"
        and r.seq > cert.seq
        and r.body["source_id"] == p["endpoint"]["certificate_hash"],
        "invalid yield record lineage",
    )
    validate(p, cert.body["payload"]["certificate"])
    return dict(p)


def admit(
    lake: Lake, batch: dict[str, Any], *, stream: str, now: datetime | None = None
) -> dict[str, Any]:
    """Caller authenticates wire; admission and cursor checks share one transaction."""
    channel(stream)
    lake.verify()
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        certificates = _forward(
            (
                Lake._record(r)
                for r in db.execute(
                    "SELECT * FROM compound_events WHERE source=? ORDER BY seq",
                    (FORWARD_SOURCE + stream,),
                )
            ),
            stream,
        )
        ref = certificates.get(batch["endpoint"]["certificate_hash"])
        if ref is None:
            raise IntegrityError("yield requires previously admitted forward certificate")
        validate(batch, ref.body["payload"]["certificate"])
        prior = None
        for row in db.execute(
            "SELECT * FROM compound_events WHERE source=? ORDER BY seq", (SOURCE + stream,)
        ):
            r = Lake._record(row)
            p = _check(r, certificates[r.body["source_id"]])
            if prior:
                progression(prior, p)
            if r.body["source_id"] == batch["endpoint"]["certificate_hash"]:
                _require(p == batch, "immutable yield revision")
                return {"status": "YIELD_REPLAY", "event_id": r.event_id, **contract.AUTHORITY}
            prior = p
        if prior:
            progression(prior, batch)
        stamp = utc(now or datetime.now(UTC))
        _require(stamp >= ref.ingested, "yield admitted before certificate")
        eid = Lake._insert(
            db,
            Event(
                "RESEARCH",
                SOURCE + stream,
                batch["endpoint"]["certificate_hash"],
                "aggregate-yield-evidence",
                stamp,
                stamp,
                "OBSERVED",
                batch,
            ).body(),
            stamp,
        )
        db.commit()
    return {"status": "YIELD_ADMITTED", "event_id": eid, **contract.AUTHORITY}


def consume(lake: Lake, root: Path, *, stream: str, key: bytes, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid yield batch limit")
    anchor = lake.verify()
    records = lake.records(through=anchor[0])
    refs = _forward(records, stream)
    admitted = [r for r in records if r.body["source"] == SOURCE + stream]
    last = admitted[-1].body["payload"]["endpoint"]["sequence"] if admitted else 0
    ready = []
    for r in refs.values():
        cert = r.body["payload"]["certificate"]
        seq = cert["journal_anchor"][0]
        if seq <= last:
            continue
        path = slot(root, channel(stream), "FORWARD_DELTA", seq)
        if path.exists() or path.is_symlink():
            ready.append((seq, path))
    results = []
    for seq, path in sorted(ready)[:limit]:
        batch = read_signed(path, channel(stream), "FORWARD_DELTA", key)
        _require(batch.get("endpoint", {}).get("sequence") == seq, "yield spool slot mismatch")
        results.append(admit(lake, batch, stream=stream))
    return {
        "status": "YIELD_POLL",
        "admitted": len(results),
        "ready_remaining": max(0, len(ready) - limit),
        **contract.AUTHORITY,
    }


def inventory(records: list[Record], forward_records: list[Record]) -> dict[str, Any]:
    streams: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        stream = r.body["source"][len(SOURCE) :]
        ref = _forward(forward_records, stream).get(r.body["source_id"])
        if ref is None:
            raise IntegrityError("yield evidence detached from accepted certificate")
        p = _check(r, ref)
        prior = streams.setdefault(stream, [])
        if prior:
            progression(prior[-1], p)
        prior.append(p)
    for r in forward_records:
        streams.setdefault(r.body["source"][len(FORWARD_SOURCE) :], [])
    summaries = []
    for stream, history in sorted(streams.items()):
        if not history:
            summaries.append(
                {
                    "stream_hash": digest(stream),
                    "accepted_yield_checkpoints": 0,
                    "accepted_forward_checkpoints": len(_forward(forward_records, stream)),
                    "latest_anchor": None,
                    "new_snapshots_since_first": 0,
                    "new_labels_since_first": 0,
                    "scope_accounts": [],
                    "reporting_recipe_hash": None,
                    "unmatched_forward_checkpoints": len(_forward(forward_records, stream)),
                }
            )
            continue
        latest = history[-1]
        first = history[0]
        certs = _forward(forward_records, stream)
        summaries.append(
            {
                "stream_hash": digest(stream),
                "accepted_yield_checkpoints": len(history),
                "accepted_forward_checkpoints": len(certs),
                "latest_anchor": latest["endpoint"],
                "new_snapshots_since_first": latest["artifact"]["unique_snapshot_events"]
                - first["artifact"]["unique_snapshot_events"],
                "new_labels_since_first": latest["artifact"]["unique_label_events"]
                - first["artifact"]["unique_label_events"],
                "scope_accounts": latest["artifact"]["scope_accounts"],
                "reporting_recipe_hash": latest["reporting_recipe_hash"],
                "unmatched_forward_checkpoints": len(certs) - len(history),
            }
        )
    return {
        "streams": summaries,
        "cross_stream_counts_pooled": False,
        "independent_market_validation": False,
        **contract.AUTHORITY,
    }
