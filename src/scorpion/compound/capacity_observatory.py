"""Read-only displayed-liquidity capacity envelope over sealed quote evidence.

This is a sizing sensitivity research asset, not AUM capacity or a market-impact
model. No order is simulated beyond the original captured window and no queue
priority or repeated consumption of displayed depth is assumed.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from . import execution_truth as truth
from .execution_trials import _campaign_records
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import verifier_hash

SOURCE = "sealed-displayed-capacity-v1"
SCALES = (1, 2, 5, 10, 20, 50)
AUTHORITY = truth.AUTHORITY


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.displayed-capacity.v1",
        "code_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "reference_recipe": digest(truth.recipe()),
        "multipliers": list(SCALES),
        "benchmark": list(truth.BENCHMARK),
        "scope": "DISPLAYED_QUOTE_SIZE_SENSITIVITY_NOT_AUM_OR_MARKET_IMPACT",
        **AUTHORITY,
    }


def _cell(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return next(item for item in rows if (item["style"], item["delay_ms"]) == truth.BENCHMARK)


def summarize(values: list[tuple[str, int, dict[str, Any] | None]]) -> dict[str, Any]:
    days: dict[str, list[tuple[float, float]]] = defaultdict(list)
    full = known = entered = partial = 0
    economic = []
    statuses: Counter[str] = Counter()
    for day, size, row in values:
        if size <= 0:
            raise IntegrityError("nonpositive capacity quantity")
        if row is None:
            days[day].append((0, 1))
            statuses["UNMODELED"] += 1
            continue
        status = row["status"]
        statuses[status] += 1
        entry = row["supported_quantity"]
        exit_qty = row["exit_supported_quantity"]
        if not 0 <= entry <= size or (exit_qty is not None and not 0 <= exit_qty <= entry):
            raise IntegrityError("invalid capacity quantities")
        entered += int(entry > 0)
        # Full round-trip support requires both sides. A known entry shortfall
        # proves full size unsupported even if exit is missing. Zero observed
        # depth differs from an absent or queue-unknown quote.
        if status in ("MISSING_QUOTE", "DEPTH_UNKNOWN", "PASSIVE_UNKNOWN"):
            days[day].append((0, 1))
        elif entry < size:
            known += 1
            partial += int(entry > 0)
            days[day].append((0, 0))
        elif exit_qty is None:
            days[day].append((0, 1))
        else:
            known += 1
            full += int(exit_qty == size)
            v = float(exit_qty == size)
            days[day].append((v, v))
        if row["economic_value_bps"] is not None:
            economic.append(row["economic_value_bps"])
    return {
        "opportunities": len(values),
        "full_size_round_trip_supported": full,
        "known_full_size_support": known,
        "unknown_full_size_support": len(values) - known,
        "entry_supported": entered,
        "partial_entry": partial,
        "session_balanced_full_size_support_bounds": [
            mean(mean(x[i] for x in d) for d in days.values()) for i in (0, 1)
        ]
        if days
        else None,
        "valued_model_rows": len(economic),
        "conditional_mean_bps": mean(economic) if economic else None,
        "status_counts": dict(statuses),
    }


def audit(lake: Lake, rid: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    oracle = truth.audit(lake, rid, now=now)
    reg, report = _campaign_records(lake)
    cfg = reg[rid].body["payload"]
    policy = cfg["policy"]
    start, end = cfg["interval"]
    seal = lake.get(oracle["seal_id"])
    signals = []
    by_id = {}
    outputs = {}
    for r in lake.records(through=seal.seq):
        if r.ingested > cfg["settlement_cutoff"]:
            continue
        by_id[r.event_id] = r
        b = r.body
        if (
            b["kind"] == "SIGNAL"
            and b["source"] == policy["signal_source"]
            and b["provenance"] == "OBSERVED"
            and start <= r.ingested < end
        ):
            signals.append(r)
        elif (
            b["kind"] == "COUNTERFACTUAL"
            and b["source"] == "supervised-execution"
            and b["payload"].get("pipeline") == cfg["pipeline"]
            and b["payload"].get("status") == "MODELED"
        ):
            outputs[b["payload"]["signal_id"]] = r
    observed = []
    results: dict[int, list[tuple[str, int, dict[str, Any] | None]]] = defaultdict(list)
    for signal in signals:
        day = datetime.fromisoformat(signal.ingested).astimezone(truth.TZ).date().isoformat()
        output = outputs.get(signal.event_id)
        s = signal.body["payload"]
        size = s.get("hypothetical_size")
        # Invalid inputs remain denominator unknown; placeholder size is never valued.
        quantity = size if type(size) is int and size > 0 else 1
        if output is None or oracle["status"] != "MATCHED_REFERENCE":
            for multiplier in SCALES:
                results[multiplier].append((day, quantity * multiplier, None))
            continue
        observed.append(output.event_id)
        quotes = tuple(truth._quote(by_id[q]) for q in output.body["payload"]["quote_ids"])
        baseline = None
        for multiplier in SCALES:
            row = _cell(
                truth.reference(
                    quotes,
                    datetime.fromisoformat(signal.ingested),
                    s["hypothetical_side"],
                    quantity * multiplier,
                    float(s["tick_size"]),
                    policy["fee_bps"],
                    policy["horizon_seconds"],
                    policy["max_quote_age_ms"],
                )
            )
            if multiplier == 1:
                base = _cell(output.body["payload"]["alternatives"])
                if truth.discrepancies([base], [row]):
                    raise IntegrityError("capacity baseline disagreement")
            is_full = (
                row["supported_quantity"] == quantity * multiplier
                and row["exit_supported_quantity"] == quantity * multiplier
            )
            if baseline is False and is_full:
                raise IntegrityError("nonmonotonic fixed quote size support")
            baseline = is_full
            results[multiplier].append((day, quantity * multiplier, row))
    if len(signals) != oracle["opportunities"] or (
        oracle["status"] == "MATCHED_REFERENCE"
        and digest(observed)
        != report[rid].body["payload"]["execution_evidence"]["verified_grid_ids_hash"]
    ):
        raise IntegrityError("capacity denominator mismatch")
    curves = [{"quantity_multiplier": m, **summarize(results[m])} for m in SCALES]
    payload = {
        "recipe": recipe(),
        "registration_id": rid,
        "oracle_id": oracle["audit_id"],
        "seal_id": seal.event_id,
        "opportunities": len(signals),
        "status": "DISPLAYED_CAPACITY_RESEARCH_ONLY" if observed else "INSUFFICIENT_VERIFIED_INPUTS",
        "curves": curves,
        "market_impact_claim": False,
        "aum_capacity_claim": False,
        **AUTHORITY,
    }
    stamp = utc(now or datetime.now(UTC))
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, "audit:" + rid)
        ).fetchone()
        if existing:
            r = Lake._record(existing)
            if r.body["payload"] != payload:
                raise IntegrityError("immutable capacity report changed")
            return {"audit_id": r.event_id, **payload}
        eid = Lake._insert(
            db,
            Event("RESEARCH", SOURCE, "audit:" + rid, rid, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        db.commit()
    return {"audit_id": eid, **payload}


def run_due(lake: Lake, *, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid capacity batch limit")
    lake.verify()
    regs, _ = _campaign_records(lake)
    records = lake.records(kind="RESEARCH")
    existing = {r.body["payload"]["registration_id"] for r in records if r.body["source"] == SOURCE}
    pending = [
        r
        for r in records
        if r.body["source"] == truth.SOURCE and r.body["payload"]["registration_id"] not in existing
    ]
    due = [
        r.body["payload"]["registration_id"]
        for r in pending
        if r.body["payload"]["recipe"] == truth.recipe()
        and regs[r.body["payload"]["registration_id"]].body["payload"]["verifier_hash"]
        == verifier_hash()
    ]
    scores = [audit(lake, rid) for rid in due[:limit]]
    return {
        "audited": [{"audit_id": r["audit_id"], "status": r["status"]} for r in scores],
        "version_pinned": len(pending) - len(due),
        "remaining": max(0, len(due) - limit),
        **AUTHORITY,
    }


def inventory(records: list[Record], oracles: list[Record]) -> dict[str, Any]:
    linked = {r.event_id: r for r in oracles}
    statuses: Counter[str] = Counter()
    for r in records:
        p = r.body["payload"]
        oracle = linked.get(p["oracle_id"])
        if (
            oracle is None
            or oracle.seq >= r.seq
            or oracle.body["payload"]["registration_id"] != p["registration_id"]
            or any(p[k] is not v for k, v in AUTHORITY.items())
        ):
            raise IntegrityError("unlinked capacity evidence")
        statuses[p["status"]] += 1
    return {
        "campaigns": len(records),
        "statuses": dict(statuses),
        "scope": "DISPLAYED_DEPTH_NOT_AUM_OR_MARKET_IMPACT",
        **AUTHORITY,
    }
