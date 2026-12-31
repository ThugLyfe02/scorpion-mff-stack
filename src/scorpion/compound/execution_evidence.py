"""Reproduce quote-supported execution economics from a sealed campaign prefix.

All eligible observed opportunities are the denominator of every cell/pair.
Unknown queue position, missing marks and unsupported depth are not zero P&L.
This is a modeled opportunity-cost surface, never broker P&L or causal latency.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timedelta
from statistics import mean, median
from typing import Any
from zoneinfo import ZoneInfo

from .execution import DELAYS_MS, STYLES, Tick, execution_grid, latency_value
from .ledger import IntegrityError, Record, digest, utc
from .supervisor import ResearchPolicy

TZ = ZoneInfo("America/New_York")


def _tick(record: Record) -> Tick:
    data = record.body["payload"]
    bid, ask = data["bid"], data["ask"]
    depth = [data.get("bid_depth"), data.get("ask_depth")]
    if (
        type(bid) not in (int, float)
        or type(ask) not in (int, float)
        or any(d is not None and (type(d) is not int or d < 0) for d in depth)
    ):
        raise ValueError("invalid quote evidence")
    return Tick(
        record.event_id,
        record.body["occurred"],
        max(record.ingested, record.body["available"]),
        float(bid),
        float(ask),
        depth[0],
        depth[1],
    )


def _summary(values: list[tuple[str, float]], total: int) -> dict[str, Any]:
    by_day: dict[str, list[float]] = defaultdict(list)
    for day, value in values:
        if not math.isfinite(value):
            raise IntegrityError("non-finite modeled execution value")
        by_day[day].append(value)
    means = [mean(v) for v in by_day.values()]
    observed = [v for _, v in values]
    return {
        "opportunities": total,
        "supported": len(values),
        "unknown": total - len(values),
        "coverage": len(values) / total if total else 0.0,
        "mean_bps": mean(observed) if observed else None,
        "median_bps": median(observed) if observed else None,
        "negative_fraction": mean(v < 0 for v in observed) if observed else None,
        "sessions": len(means),
        "session_equal_weight_bps": mean(means) if means else None,
        "minimum_session_mean_bps": min(means) if means else None,
        "maximum_session_mean_bps": max(means) if means else None,
        # Extremes expose fragility without falsely claiming independent draws or confidence.
        "leave_one_session_out_min_bps": min((sum(means) - v) / (len(means) - 1) for v in means)
        if len(means) > 1
        else None,
        "leave_one_session_out_max_bps": max((sum(means) - v) / (len(means) - 1) for v in means)
        if len(means) > 1
        else None,
    }


def execution_evidence(
    records: tuple[Record, ...],
    registration: Record,
) -> dict[str, Any]:
    """Cross-check every included execution output against exact original quote inputs.

    Uses the same versioned quote-grid kernel, but reselects inputs independently
    of the job queue and checks values, statuses, hashes and timing. Different
    code versions must get a new pipeline and registration.
    """
    p = registration.body["payload"]
    policy = ResearchPolicy(**p["policy"])
    policy_hash = digest(policy.checked())
    a, b = p["interval"]
    cutoff = p["settlement_cutoff"]
    signals: dict[str, Record] = {}
    outputs: dict[str, Record] = {}
    quotes: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        if r.ingested > cutoff:
            continue
        body = r.body
        data = body["payload"]
        if (
            body["source"] == policy.signal_source
            and body["kind"] == "SIGNAL"
            and body["provenance"] == "OBSERVED"
            and a <= r.ingested < b
        ):
            signals[r.event_id] = r
        elif (
            body["source"] == policy.quote_source
            and body["kind"] == "QUOTE"
            and body["provenance"] == "OBSERVED"
        ):
            quotes[body["subject"]].append(r)
        elif (
            body["source"] == "supervised-execution"
            and body["kind"] == "COUNTERFACTUAL"
            and data.get("pipeline") == p["pipeline"]
        ):
            identity = data.get("signal_id")
            if not isinstance(identity, str) or identity in outputs:
                raise IntegrityError("duplicate or unlinked execution observation")
            outputs[identity] = r
    # Occurrence-sorted index permits bounded range lookup, then original sequence order.
    index: dict[str, tuple[list[str], list[Record]]] = {}
    for subject, items in quotes.items():
        ordered = sorted(items, key=lambda r: (r.body["occurred"], r.seq))
        index[subject] = ([r.body["occurred"] for r in ordered], ordered)

    cells: dict[tuple[str, int], list[tuple[str, float]]] = defaultdict(list)
    statuses: dict[tuple[str, int], Counter[str]] = defaultdict(Counter)
    pairs: dict[tuple[str, int, int], list[tuple[str, float]]] = defaultdict(list)
    reasons: Counter[str] = Counter()
    verified = []
    total = len(signals)
    for identity, signal in signals.items():
        output = outputs.get(identity)
        if output is None:
            reasons["MISSING_OUTPUT"] += 1
            continue
        data = output.body["payload"]
        origin = datetime.fromisoformat(signal.ingested)
        endpoint = origin + timedelta(seconds=policy.horizon_seconds)
        if (
            output.body["provenance"] != "OBSERVED"
            or output.seq <= signal.seq
            or output.body["subject"] != signal.body["subject"]
            or output.ingested < utc(endpoint)
            or data.get("input_id") != identity
            or data.get("policy_hash") != policy_hash
            or data.get("code_hash") != policy.code_hash
            or data.get("actual_fill_claim") is not False
            or data.get("execution_authority") is not False
            or data.get("authority") != "RESEARCH_ONLY"
        ):
            raise IntegrityError("execution output provenance/policy mismatch")
        s = signal.body["payload"]
        try:
            side, size, step = s["hypothetical_side"], s["hypothetical_size"], s["tick_size"]
            if (
                type(side) is not int
                or side not in (-1, 1)
                or type(size) is not int
                or size <= 0
                or isinstance(step, bool)
            ):
                raise ValueError("invalid scenario")
            timestamps, items = index.get(signal.body["subject"], ([], []))
            lo = bisect_left(
                timestamps, utc(origin - timedelta(milliseconds=policy.max_quote_age_ms))
            )
            hi = bisect_right(timestamps, utc(endpoint))
            window = sorted(
                (r for r in items[lo:hi] if r.ingested <= utc(endpoint) and r.seq < output.seq),
                key=lambda r: r.seq,
            )
            if len(window) > policy.max_quotes:
                raise OverflowError("quote budget exceeded")
            alternatives = execution_grid(
                tuple(_tick(r) for r in window),
                signal.ingested,
                side,
                size,
                float(step),
                fee_bps=policy.fee_bps,
                horizon_seconds=policy.horizon_seconds,
                max_age_ms=policy.max_quote_age_ms,
            )
        except (ValueError, TypeError, KeyError, OverflowError):
            if data.get("status") != "INELIGIBLE":
                raise IntegrityError("execution output claims invalid scenario was modeled") from None
            reasons["INELIGIBLE_INPUTS"] += 1
            continue
        ids = [r.event_id for r in window]
        expected = [asdict(x) for x in alternatives]
        if (
            data.get("status") != "MODELED"
            or data.get("quote_ids") != ids
            or data.get("dataset_hash") != digest([identity, *ids])
            or digest(data.get("alternatives")) != digest(expected)
            or digest(data.get("paired_latency_values")) != digest(latency_value(alternatives))
            or data.get("known_values") != sum(x.economic_value_bps is not None for x in alternatives)
        ):
            raise IntegrityError("execution grid does not reproduce from original quote evidence")
        verified.append(output.event_id)
        day = origin.astimezone(TZ).date().isoformat()
        for row in alternatives:
            key = (row.style, row.delay_ms)
            statuses[key][row.status] += 1
            if row.economic_value_bps is not None:
                cells[key].append((day, row.economic_value_bps))
        for style, fast, slow, delta in latency_value(alternatives):
            pairs[(style, fast, slow)].append((day, delta))
    return {
        "scope": "DISPLAYED_DEPTH_MODEL_NOT_ACTUAL_FILLS_OR_CAUSAL_LATENCY",
        "opportunities": total,
        "verified_grids": len(verified),
        "unmodeled": total - len(verified),
        "unmodeled_reasons": dict(reasons),
        "verified_grid_ids_hash": digest(verified),
        "cells": [
            {
                "style": style,
                "delay_ms": delay,
                **_summary(cells[(style, delay)], total),
                "modeled_status_counts": dict(statuses[(style, delay)]),
            }
            for style in STYLES
            for delay in DELAYS_MS
        ],
        "paired_latency": [
            {
                "style": style,
                "fast_ms": fast,
                "slow_ms": slow,
                **_summary(pairs[(style, fast, slow)], total),
            }
            for style in STYLES
            for fast, slow in zip(DELAYS_MS[:-1], DELAYS_MS[1:], strict=True)
        ],
        "actual_fill_claim": False,
        "execution_authority": False,
        "selection_authority": False,
    }
