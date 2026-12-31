"""Immutable opening baseline for prior terminal, zero-fill broker orders only."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .options_paper_probe import PaperProbeError, _money
from .provenance import canonical_json, stable_hash

EMPTY_HISTORY = stable_hash(())


def zero_fill_history(rows: object) -> tuple[str, int]:
    """Commit to every prior raw order field; unknown, filled or working rows refuse."""
    if not isinstance(rows, list) or len(rows) >= 500:
        raise PaperProbeError("opening history incomplete")
    seen: set[str] = set()
    clients: set[str] = set()
    records: list[tuple[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise PaperProbeError("invalid opening history row")
        identity, client = row.get("id"), row.get("client_order_id")
        if (
            not isinstance(identity, str) or not isinstance(client, str) or not client
            or identity in seen or client in clients
            or row.get("status") not in ("canceled", "expired", "rejected")
            or _money(row.get("filled_qty"), allow_zero=True) != 0
            or row.get("legs") not in (None, [])
        ):
            raise PaperProbeError("legacy order is not an isolated terminal zero-fill")
        try:
            if str(UUID(identity)) != identity:
                raise ValueError
        except ValueError:
            raise PaperProbeError("invalid legacy broker identity") from None
        seen.add(identity)
        clients.add(client)
        records.append((identity, stable_hash(row)))
    return stable_hash(tuple(sorted(records))), len(records)


@dataclass(frozen=True, slots=True)
class HistoryApproval:
    account: str
    history_sha256: str
    count: int
    reviewed_at: datetime
    signature: bytes

    def payload(self) -> dict[str, object]:
        return {
            "schema": "scorpion.options-opening-history.v1",
            "authority": "PAPER_OPENING_ZERO_FILL_ONLY",
            "account": self.account, "history_sha256": self.history_sha256,
            "count": self.count, "reviewed_at": self.reviewed_at,
        }

    def verify(self, key: bytes, now: datetime) -> None:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        if (len(key) != 32 or len(self.signature) != 64
                or not re.fullmatch(r"[a-f0-9]{64}", self.history_sha256)
                or type(self.count) is not int or not 0 < self.count < 500
                or self.reviewed_at.utcoffset() is None or now.utcoffset() is None
                or self.reviewed_at > now):
            raise PaperProbeError("invalid opening history approval")
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(
                self.signature, canonical_json(self.payload()).encode(),
            )
        except (InvalidSignature, ValueError):
            raise PaperProbeError("opening history signature refused") from None
