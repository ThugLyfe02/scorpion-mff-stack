"""Independent decimal execution oracle and frozen, non-trading stress twin.

A matching model is not a matching fill. All results retain the full denominator
and the original sealed report. Neither this module nor its ledger grants authority.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

from .execution_trials import _campaign_records
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import settle, verifier_hash

SOURCE = "independent-execution-truth-v1"
AUTHORITY = {"execution_authority": False, "promotion_authority": False, "actual_fill_claim": False}
# Deliberately not imported from the primary float kernel.
DELAYS = (50, 100, 250, 500, 1000, 2000, 5000)
STYLES = ("PASSIVE", "MID", "MID_PLUS_1", "MID_PLUS_2", "CROSS")
BENCHMARK = ("CROSS", 250)
CAP = 50.0
TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Shock:
    name: str
    fee_add: int = 0
    depth_percent: int = 100
    receipt_delay_ms: int = 0


SHOCKS = (
    Shock("FEE_PLUS_2", fee_add=2),
    Shock("FEE_PLUS_5", fee_add=5),
    Shock("HALF_DEPTH", depth_percent=50),
    Shock("ZERO_DEPTH", depth_percent=0),
    Shock("RECEIPT_PLUS_100MS", receipt_delay_ms=100),
    Shock("RECEIPT_PLUS_500MS", receipt_delay_ms=500),
    Shock("COMBINED", fee_add=5, depth_percent=50, receipt_delay_ms=500),
)


@dataclass(frozen=True)
class Quote:
    identity: str
    observed: datetime
    received: datetime
    bid: Decimal
    ask: Decimal
    bid_depth: int | None
    ask_depth: int | None


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.execution-truth.v1",
        "implementation_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "reference": "INDEPENDENT_DECIMAL_PRICE_AND_BINARY_RECEIPT_LOOKUP",
        "precision": 40,
        "crossing_tolerance": "0.0000000001",
        "comparison_absolute_tolerance": 1e-8,
        "comparison_relative_tolerance": 1e-10,
        "delays": list(DELAYS),
        "styles": list(STYLES),
        "fixed_benchmark": list(BENCHMARK),
        "shocks": [asdict(s) for s in SHOCKS],
        "paired_delta_clip_bps": CAP,
        "missingness": "ALL_OPPORTUNITIES_SESSION_EQUAL_WEIGHT_CLIPPED_BOUNDS",
        **AUTHORITY,
    }


def _quote(r: Record) -> Quote:
    p = r.body["payload"]
    bid, ask = p["bid"], p["ask"]
    depths = (p.get("bid_depth"), p.get("ask_depth"))
    if (
        type(bid) not in (int, float)
        or type(ask) not in (int, float)
        or not math.isfinite(bid + ask)
        or not 0 < bid <= ask
        or any(d is not None and (type(d) is not int or d < 0) for d in depths)
    ):
        raise ValueError("invalid quote")
    seen = datetime.fromisoformat(r.body["occurred"])
    arrived = datetime.fromisoformat(max(r.ingested, r.body["available"]))
    if seen > arrived:
        raise ValueError("causality violation")
    return Quote(r.event_id, seen, arrived, Decimal(str(bid)), Decimal(str(ask)), *depths)


def reference(
    quotes: tuple[Quote, ...],
    origin: datetime,
    side: int,
    size: int,
    tick: float,
    fee: float,
    horizon: int,
    age_ms: int,
    *,
    shock: Shock = Shock("BASELINE"),
) -> list[dict[str, Any]]:
    """Independent reference: binary as-of selection, Decimal arithmetic, explicit states."""
    if type(side) is not int or side not in (-1, 1) or type(size) is not int or size <= 0:
        raise ValueError("invalid hypothetical position")
    if isinstance(tick, bool) or not math.isfinite(tick + fee) or tick <= 0 or fee < 0:
        raise ValueError("invalid economics")
    if horizon <= 5 or age_ms <= 0 or len({q.identity for q in quotes}) != len(quotes):
        raise ValueError("invalid time or duplicate quote")
    delay = timedelta(milliseconds=shock.receipt_delay_ms)
    ordered = sorted(quotes, key=lambda q: (q.received, q.identity))
    arrivals = [q.received + delay for q in ordered]

    def at(moment: datetime) -> Quote | None:
        i = bisect_right(arrivals, moment) - 1
        if i < 0:
            return None
        q = ordered[i]
        return q if timedelta(0) <= moment - q.observed <= timedelta(milliseconds=age_ms) else None

    def depth(q: Quote, buy: bool) -> int | None:
        d = q.ask_depth if buy else q.bid_depth
        return None if d is None else d * shock.depth_percent // 100

    base = at(origin)
    end = at(origin + timedelta(seconds=horizon))
    rows: list[dict[str, Any]] = []
    with localcontext() as ctx:
        ctx.prec = 40
        step = Decimal(str(tick))
        cost = Decimal(str(fee)) + shock.fee_add
        for dt in DELAYS:
            q = at(origin + timedelta(milliseconds=dt))
            for style in STYLES:
                row: dict[str, Any] = {
                    "delay_ms": dt,
                    "style": style,
                    "status": "MISSING_QUOTE",
                    "limit": None,
                    "supported_quantity": 0,
                    "model_price": None,
                    "quote_id": None,
                    "implementation_shortfall_bps": None,
                    "economic_value_bps": None,
                    "exit_supported_quantity": None,
                }
                rows.append(row)
                if q is None or base is None:
                    continue
                offer = q.ask if side == 1 else q.bid
                passive = q.bid if side == 1 else q.ask
                midpoint = (q.ask + q.bid) / 2
                limit = {
                    "PASSIVE": passive,
                    "MID": midpoint,
                    "MID_PLUS_1": midpoint + side * step,
                    "MID_PLUS_2": midpoint + side * step * 2,
                    "CROSS": offer,
                }[style]
                row.update(limit=float(limit), quote_id=q.identity, status="PASSIVE_UNKNOWN")
                if (limit - offer) * side < Decimal("-0.0000000001"):
                    continue
                displayed = depth(q, side == 1)
                row["status"] = "DEPTH_UNKNOWN" if displayed is None else "NO_DISPLAYED_DEPTH"
                if not displayed:
                    continue
                qty = min(displayed, size)
                anchor = (base.bid + base.ask) / 2
                shortfall = (offer - anchor) * side / anchor * 10000 + cost
                row.update(
                    supported_quantity=qty,
                    model_price=float(offer),
                    implementation_shortfall_bps=float(shortfall),
                    status="DISPLAYED_DEPTH_MODEL" if qty == size else "PARTIAL_DEPTH_MODEL",
                )
                if end is None:
                    continue
                exit_depth = depth(end, side != 1)
                if exit_depth is None:
                    row["status"] = "EXIT_DEPTH_UNKNOWN"
                    continue
                row["exit_supported_quantity"] = min(qty, exit_depth)
                if exit_depth < qty:
                    row["status"] = "EXIT_DEPTH_INSUFFICIENT"
                    continue
                exit_price = end.bid if side == 1 else end.ask
                value = ((exit_price - offer) * side / anchor * 10000 - 2 * cost) * qty / size
                row["economic_value_bps"] = float(value)
    return rows


def discrepancies(primary: list[dict[str, Any]], alternate: list[dict[str, Any]]) -> Counter[str]:
    result: Counter[str] = Counter()
    if len(primary) != len(alternate):
        result["CELL_COUNT"] += 1
    numeric = {"limit", "model_price", "implementation_shortfall_bps", "economic_value_bps"}
    for a, b in zip(primary, alternate, strict=False):
        if a.keys() != b.keys():
            result["FIELD_SET"] += 1
            continue
        for field, expected in b.items():
            actual = a[field]
            if field in numeric and expected is not None:
                same = type(actual) in (int, float) and math.isclose(
                    actual, expected, rel_tol=1e-10, abs_tol=1e-8
                )
            else:
                same = type(actual) is type(expected) and actual == expected
            if not same:
                result[field] += 1
    return result


def _benchmark(rows: list[dict[str, Any]]) -> float | None:
    value = next(r["economic_value_bps"] for r in rows if (r["style"], r["delay_ms"]) == BENCHMARK)
    return None if value is None else float(value)


def _bounds(rows: list[tuple[str, float | None, float | None]]) -> dict[str, Any]:
    days: dict[str, list[float | None]] = defaultdict(list)
    values = []
    for day, base, stressed in rows:
        delta = None if base is None or stressed is None else max(-CAP, min(CAP, stressed - base))
        days[day].append(delta)
        if delta is not None:
            values.append(delta)
    return {
        "opportunities": len(rows),
        "baseline_supported": sum(base is not None for _, base, _ in rows),
        "stressed_supported": sum(stress is not None for _, _, stress in rows),
        "matched": len(values),
        "unknown": len(rows) - len(values),
        "matched_mean_clipped_delta_bps": mean(values) if values else None,
        "sessions": len(days),
        "session_balanced_lower_clipped_delta_bps": mean(
            mean(-CAP if v is None else v for v in day) for day in days.values()
        )
        if days
        else None,
        "session_balanced_upper_clipped_delta_bps": mean(
            mean(CAP if v is None else v for v in day) for day in days.values()
        )
        if days
        else None,
    }


def evaluate(lake: Lake, registration: Record, report: Record) -> dict[str, Any]:
    result = settle(lake, registration.event_id)
    if result != {"evidence_id": report.event_id, **report.body["payload"]}:
        raise IntegrityError("primary sealed report mismatch")
    cfg = registration.body["payload"]
    policy = cfg["policy"]
    seal = lake.get(result["seal_id"])
    a, b = cfg["interval"]
    quotes: dict[str, list[Record]] = defaultdict(list)
    outputs: dict[str, Record] = {}
    signals = []
    for r in lake.records(through=seal.seq):
        if r.ingested > cfg["settlement_cutoff"]:
            continue
        body = r.body
        if (
            body["kind"] == "SIGNAL"
            and body["source"] == policy["signal_source"]
            and body["provenance"] == "OBSERVED"
            and a <= r.ingested < b
        ):
            signals.append(r)
        elif (
            body["kind"] == "QUOTE"
            and body["source"] == policy["quote_source"]
            and body["provenance"] == "OBSERVED"
        ):
            quotes[body["subject"]].append(r)
        elif (
            body["kind"] == "COUNTERFACTUAL"
            and body["source"] == "supervised-execution"
            and body["payload"].get("pipeline") == cfg["pipeline"]
        ):
            key = body["payload"]["signal_id"]
            if key in outputs:
                raise IntegrityError("duplicate output")
            outputs[key] = r
    # Occurrence index independent of output-declared quote IDs.
    index = {}
    for subject, items in quotes.items():
        ordered = sorted(items, key=lambda r: (r.body["occurred"], r.seq))
        index[subject] = ([r.body["occurred"] for r in ordered], ordered)
    from bisect import bisect_left

    mismatch: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    witnesses = []
    modeled = []
    stress_rows: dict[str, list[tuple[str, float | None, float | None]]] = defaultdict(list)
    compared = 0
    for signal in signals:
        origin = datetime.fromisoformat(signal.ingested)
        day = origin.astimezone(TZ).date().isoformat()
        endpoint = origin + timedelta(seconds=policy["horizon_seconds"])
        output = outputs.get(signal.event_id)
        base = None
        stressed: dict[str, float | None] = {}
        if output is None:
            reasons["MISSING_OUTPUT"] += 1
        elif output.body["payload"]["status"] != "MODELED":
            reasons["INELIGIBLE_INPUTS"] += 1
        else:
            modeled.append(output.event_id)
            payload = output.body["payload"]
            times, items = index.get(signal.body["subject"], ([], []))
            lo = bisect_left(times, utc(origin - timedelta(milliseconds=policy["max_quote_age_ms"])))
            hi = bisect_right(times, utc(endpoint))
            window = sorted(
                (q for q in items[lo:hi] if q.ingested <= utc(endpoint) and q.seq < output.seq),
                key=lambda q: q.seq,
            )
            ids = [q.event_id for q in window]
            differences: Counter[str] = Counter()
            if (
                ids != payload["quote_ids"]
                or digest([signal.event_id, *ids]) != payload["dataset_hash"]
            ):
                differences["INPUT_COMMITMENT"] += 1
            if len(window) > policy["max_quotes"]:
                differences["QUOTE_BUDGET"] += 1
            try:
                ticks = tuple(_quote(q) for q in window)
                s = signal.body["payload"]
                args = (
                    ticks,
                    origin,
                    s["hypothetical_side"],
                    s["hypothetical_size"],
                    float(s["tick_size"]),
                    policy["fee_bps"],
                    policy["horizon_seconds"],
                    policy["max_quote_age_ms"],
                )
                independent = reference(*args)
                differences.update(discrepancies(payload["alternatives"], independent))
                compared += len(independent)
                if not differences:
                    base = _benchmark(independent)
                    stressed = {
                        shock.name: _benchmark(reference(*args, shock=shock)) for shock in SHOCKS
                    }
            except (ValueError, TypeError, KeyError, ArithmeticError):
                differences["REFERENCE_REJECTED_INPUT"] += 1
            if differences:
                base, stressed = None, {}
                mismatch.update(differences)
                witnesses.append(digest([signal.event_id, output.event_id, dict(differences)]))
        for shock in SHOCKS:
            stress_rows[shock.name].append((day, base, stressed.get(shock.name)))
    econ = result["execution_evidence"]
    if (
        len(signals) != econ["opportunities"]
        or len(modeled) != econ["verified_grids"]
        or digest(modeled) != econ["verified_grid_ids_hash"]
    ):
        raise IntegrityError("reference denominator or grid commitment mismatch")
    matched = len(modeled) - len(witnesses)
    status = (
        "DIVERGENCE_REVIEW"
        if witnesses
        else "MATCHED_REFERENCE"
        if matched
        else "INSUFFICIENT_SUPPORT"
    )
    return {
        "recipe": recipe(),
        "registration_id": registration.event_id,
        "evidence_id": report.event_id,
        "seal_id": seal.event_id,
        "seal_digest": seal.digest,
        "status": status,
        "opportunities": len(signals),
        "modeled_grids": len(modeled),
        "matched_grids": matched,
        "divergent_grids": len(witnesses),
        "unmodeled_reasons": dict(reasons),
        "compared_cells": compared,
        "mismatch_fields": dict(mismatch),
        "divergence_commitment": digest(witnesses),
        "failure_signatures": [digest([cfg["verifier_hash"], name]) for name in sorted(mismatch)],
        "stress_scope": "FIXED_BENCHMARK_MODEL_ONLY_NO_QUEUE_FILL_OR_CAUSAL_CLAIM",
        "stress": [{"scenario": shock.name, **_bounds(stress_rows[shock.name])} for shock in SHOCKS],
        **AUTHORITY,
    }


def _existing(lake: Lake) -> dict[str, Record]:
    found = {}
    for r in lake.records(kind="RESEARCH"):
        if r.body["source"] != SOURCE:
            continue
        rid = r.body["payload"]["registration_id"]
        if rid in found or r.body["source_id"] != "audit:" + rid:
            raise IntegrityError("duplicate or invalid truth journal")
        found[rid] = r
    return found


def audit(lake: Lake, registration_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    regs, reports = _campaign_records(lake)
    if registration_id not in reports:
        raise IntegrityError("oracle requires settled campaign")
    report = reports[registration_id]
    payload = evaluate(lake, regs[registration_id], report)
    stamp = utc(now or datetime.now(UTC))
    if stamp < report.ingested:
        raise IntegrityError("audit cannot precede report")
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?",
            (SOURCE, "audit:" + registration_id),
        ).fetchone()
        if row is not None:
            r = Lake._record(row)
            if r.body["payload"] != payload:
                raise IntegrityError("immutable audit differs; retain the original recipe")
            return {"audit_id": r.event_id, **payload}
        eid = Lake._insert(
            db,
            Event(
                "RESEARCH",
                SOURCE,
                "audit:" + registration_id,
                registration_id,
                stamp,
                stamp,
                "OBSERVED",
                payload,
            ).body(),
            stamp,
        )
        db.commit()
    return {"audit_id": eid, **payload}


def run_due(lake: Lake, *, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid oracle batch limit")
    lake.verify()
    _, reports = _campaign_records(lake)
    existing = _existing(lake)
    pending = sorted((r for rid, r in reports.items() if rid not in existing), key=lambda r: r.seq)
    pinned = verifier_hash()
    blocked = [
        r.body["payload"]["registration_id"]
        for r in pending
        if r.body["payload"]["verifier_hash"] != pinned
    ]
    compatible = [r for r in pending if r.body["payload"]["verifier_hash"] == pinned]
    results = []
    for report in compatible[:limit]:
        value = audit(lake, report.body["payload"]["registration_id"])
        results.append({"audit_id": value["audit_id"], "status": value["status"]})
    return {
        "audited": results,
        "version_pinned_registration_ids": blocked,
        "remaining": max(0, len(compatible) - limit),
        **AUTHORITY,
    }


def inventory(records: list[Record], reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    seen = set()
    statuses: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    for r in records:
        p = r.body["payload"]
        rid = p["registration_id"]
        report = reports.get(rid)
        if (
            rid in seen
            or report is None
            or r.body["source_id"] != "audit:" + rid
            or p["evidence_id"] != report["evidence_id"]
            or p["seal_id"] != report["seal_id"]
            or any(p[k] is not v for k, v in AUTHORITY.items())
            or p["modeled_grids"] != report["verified_execution_grids"]
            or p["matched_grids"] + p["divergent_grids"] != p["modeled_grids"]
            or p["modeled_grids"] + sum(p["unmodeled_reasons"].values()) != p["opportunities"]
            or p["status"]
            != (
                "DIVERGENCE_REVIEW"
                if p["divergent_grids"]
                else "MATCHED_REFERENCE"
                if p["matched_grids"]
                else "INSUFFICIENT_SUPPORT"
            )
        ):
            raise IntegrityError("unlinked execution truth evidence")
        seen.add(rid)
        statuses[p["status"]] += 1
        for key in (
            "opportunities",
            "modeled_grids",
            "matched_grids",
            "divergent_grids",
            "compared_cells",
        ):
            totals[key] += p[key]
    return {
        "audited_campaigns": len(seen),
        "unaudited_campaigns": len(reports) - len(seen),
        "status_counts": dict(statuses),
        "totals": dict(totals),
        **AUTHORITY,
    }
