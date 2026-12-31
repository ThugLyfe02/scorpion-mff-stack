"""Materialize a replayable execution observation per eligible signal, without orders."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from .execution import Tick, execution_grid, latency_value
from .ledger import DatasetIdentity, Event, Lake, digest, utc


def observe_market(
    lake: Lake,
    *,
    source: str,
    source_id: str,
    subject: str,
    occurred: str,
    received: str,
    kind: str,
    payload: dict[str, object],
    now: datetime | None = None,
) -> str:
    """Trusted adapters call at actual receipt, never infer it from exchange time."""
    if kind not in {"SIGNAL", "QUOTE", "TRADE", "BOOK", "REGIME", "NEWS", "MACRO"}:
        raise ValueError("not a market observation")
    return lake.append(
        [Event(kind, source, source_id, subject, occurred, received, "OBSERVED", payload)], now=now
    )[0]


def learn_execution(
    lake: Lake,
    *,
    code_hash: str,
    policy_hash: str,
    fee_bps: float,
    now: datetime | None = None,
    horizon_seconds: int = 10,
    maximum: int = 500,
) -> int:
    """Deterministic post-horizon materialization.

    Uses typed, observed SIGNAL events carrying a hypothetical side/size/tick size
    and explicit quote source. No model observes future outcomes before decision time.
    """
    if maximum < 1:
        raise ValueError("positive batch limit required")
    stamp = now or datetime.now(UTC)
    asof = utc(stamp)
    prior = {r.body["source_id"] for r in lake.records(kind="COUNTERFACTUAL")}
    quotes = lake.records(kind="QUOTE")
    assumptions = digest(
        {
            "fees_bps": fee_bps,
            "horizon_seconds": horizon_seconds,
            "max_quote_age_ms": 1000,
            "model": "instantaneous_displayed_depth_v1",
        }
    )
    emitted = 0
    for signal in lake.records(kind="SIGNAL"):
        payload = signal.body["payload"]
        if signal.body["provenance"] != "OBSERVED":
            continue
        if (
            not {"hypothetical_side", "hypothetical_size", "tick_size", "quote_source"}
            <= payload.keys()
        ):
            continue
        source_id = digest([signal.event_id, assumptions, code_hash, policy_hash])
        if source_id in prior:
            continue
        decision = datetime.fromisoformat(signal.ingested)
        endpoint = decision + timedelta(seconds=horizon_seconds)
        if endpoint > stamp:
            continue
        start = decision - timedelta(seconds=1)
        relevant = [
            r
            for r in quotes
            if r.body["subject"] == signal.body["subject"]
            and r.body["provenance"] == "OBSERVED"
            and r.body["source"] == payload["quote_source"]
            and utc(start) <= r.body["occurred"] <= utc(endpoint)
            and r.ingested <= utc(endpoint)
        ]
        ticks = tuple(
            Tick(
                r.event_id,
                r.body["occurred"],
                max(r.ingested, r.body["available"]),
                float(r.body["payload"]["bid"]),
                float(r.body["payload"]["ask"]),
                r.body["payload"].get("bid_depth"),
                r.body["payload"].get("ask_depth"),
            )
            for r in relevant
        )
        alternatives = execution_grid(
            ticks,
            signal.ingested,
            int(payload["hypothetical_side"]),
            int(payload["hypothetical_size"]),
            float(payload["tick_size"]),
            fee_bps=fee_bps,
            horizon_seconds=horizon_seconds,
        )
        identity = DatasetIdentity(
            digest([signal.event_id, *[r.event_id for r in relevant]]),
            code_hash,
            policy_hash,
            assumptions,
        )
        body = {
            "signal_id": signal.event_id,
            "identity": asdict(identity),
            "identity_key": identity.key(),
            "mode": "DISPLAYED_DEPTH_COUNTERFACTUAL",
            "alternatives": [asdict(a) for a in alternatives],
            "paired_latency_values": latency_value(alternatives),
            "actual_fill_claim": False,
        }
        lake.append(
            [
                Event(
                    "COUNTERFACTUAL",
                    "execution-lab",
                    source_id,
                    signal.body["subject"],
                    utc(endpoint),
                    asof,
                    "OBSERVED",
                    body,
                )
            ],
            now=stamp,
        )
        emitted += 1
        if emitted >= maximum:
            break
    return emitted
