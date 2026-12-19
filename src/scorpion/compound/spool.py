"""Authenticated Stock Finder delta consumer; ACK follows durable lake commit."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from .exchange import cursor, import_delta
from .ledger import IntegrityError, Lake
from .wire import canonical, position, publish, read_signed, signed, slot


def consume_pending(lake: Lake, root: Path, *, stream: str, key: bytes) -> dict[str, Any]:
    """One safe poll. Restart after commit/before ACK repairs ACK from the ledger."""
    current = cursor(lake, stream)
    ack = slot(root, stream, "ACK")
    if ack.exists():
        previous = position(read_signed(ack, stream, "ACK", key))
        if previous[0] > current[0] or (previous[0] == current[0] and previous != current):
            raise IntegrityError("ACK is ahead of or contradicts local durable checkpoint")
    path = slot(root, stream, "DELTA", current[0])
    if path.exists():
        batch = read_signed(path, stream, "DELTA", key)
        if (batch["after_sequence"], batch["after_hash"]) != current:
            raise IntegrityError("signed delta does not match durable cursor")
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "delta.json"
            raw.write_bytes(canonical(batch))
            result = import_delta(lake, raw, stream=stream)
    else:
        result = {"status": "WAITING_FOR_DELTA", "inserted": 0, "cursor": current}
    # Never acknowledge an uncommitted source event. Durable ledger is authoritative.
    end = cursor(lake, stream)
    payload = {"sequence": end[0], "head": end[1]}
    publish(ack, signed(stream, "ACK", payload, key), replace=True)
    return {**result, "acknowledged": list(end), "execution_authority": False}
