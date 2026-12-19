"""Local read-only observation boundary for entitled signal and quote adapters.

This module has no network or brokerage dependencies. An authenticated upstream
adapter is responsible for source identity; the local lake, not upstream payloads,
assigns the receipt time. Historical replay belongs to the historical capture path.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any, BinaryIO

from .ledger import Event, Lake, utc

MAX_LINE_BYTES = 64 * 1024


def observe(
    lake: Lake,
    message: dict[str, Any],
    *,
    source: str,
    kind: str,
    now: datetime | None = None,
) -> str:
    if kind not in {"SIGNAL", "QUOTE"} or not source.strip():
        raise ValueError("explicit observer kind and source required")
    if set(message) != {"source_id", "subject", "occurred", "payload"}:
        raise ValueError("invalid observation envelope")
    if any(
        not isinstance(message[k], str) or not message[k].strip() or len(message[k]) > 256
        for k in ("source_id", "subject", "occurred")
    ):
        raise ValueError("invalid observation identity")
    p = message["payload"]
    if not isinstance(p, dict):
        raise ValueError("payload must be an object")
    if kind == "QUOTE":
        if set(p) != {"bid", "ask", "bid_depth", "ask_depth"}:
            raise ValueError("unknown quote fields")
        if any(type(p[k]) not in (int, float) or not math.isfinite(p[k]) for k in ("bid", "ask")):
            raise ValueError("invalid quote price")
        if not 0 < p["bid"] <= p["ask"]:
            raise ValueError("crossed or invalid quote")
        for key in ("bid_depth", "ask_depth"):
            if p[key] is not None and (type(p[key]) is not int or p[key] < 0):
                raise ValueError("invalid displayed depth")
    elif set(p) not in (set(), {"hypothetical_side", "hypothetical_size", "tick_size"}):
        raise ValueError("unknown signal fields")
    elif p and (
        type(p["hypothetical_side"]) is not int
        or p["hypothetical_side"] not in (-1, 1)
        or type(p["hypothetical_size"]) is not int
        or p["hypothetical_size"] <= 0
        or type(p["tick_size"]) not in (float, int)
        or not math.isfinite(p["tick_size"])
        or p["tick_size"] <= 0
    ):
        raise ValueError("invalid hypothetical scenario")
    occurred = utc(message["occurred"])
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        stamp = utc(now or datetime.now(UTC))
        # Preserve original availability for exact retries, not the retry timestamp.
        prior = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?",
            (source, message["source_id"]),
        ).fetchone()
        available = str(prior["available"]) if prior else stamp
        event = Event(
            kind, source, message["source_id"], message["subject"], occurred, available, "OBSERVED", p
        )
        result = Lake._insert(db, event.body(), stamp)
        db.commit()
        return result


def stream_observations(
    lake: Lake,
    stream: BinaryIO,
    *,
    source: str,
    kind: str,
) -> int:
    """Consume newline-delimited observations until EOF; malformed input halts loudly."""
    count = 0
    while line := stream.readline(MAX_LINE_BYTES + 1):
        if len(line) > MAX_LINE_BYTES or not line.endswith(b"\\n"):
            raise ValueError("oversized or partial observation frame")
        message = json.loads(line)
        if not isinstance(message, dict):
            raise ValueError("observation must be an object")
        observe(lake, message, source=source, kind=kind)
        count += 1
    return count
