"""Recompute and consume a signed, supervised PAPER SHADOW review."""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_futures import integer
from .apex_futures_cli import _read
from .apex_paper_lifecycle import Checkpoint, Event
from .apex_reviewed_reservation import Receipt, reserve
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .apex_wave23_cli import evaluate
from .provenance import canonical_json


def execute(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path,
            clock_ms: Callable[[], int]) -> Receipt:
    _scope(data, {"review", "review_ms", "review_claim", "event", "event_claim"})
    review_ms = integer(data["review_ms"], 1, clock_ms())
    review = data["review"]
    dossier, verdict = evaluate(review, keys, journal, review_ms)
    raw = review["current"]["journal_audit"]
    if raw["checkpoint"] is None or raw["checkpoint_claim"] is None:
        raise ValueError("current signed checkpoint required")
    approval = Claim(**raw["approval"])
    return reserve(journal, _campaign(raw["campaign"]), approval, keys[approval.key_id],
                   keys[raw["observer_key"]], Checkpoint(**raw["checkpoint"]),
                   Claim(**raw["checkpoint_claim"]), dossier, verdict,
                   Claim(**data["review_claim"]), Event(**data["event"]),
                   Claim(**data["event_claim"]), clock_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("input", "trust", "journal", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "SUPERVISED_PAPER_SHADOW_ONLY":
        raise ValueError("shadow-only scope")
    trust = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(trust, {"keys"})
    keys: dict[str, TrustKey] = {}
    for row in trust["keys"]:
        key = TrustKey(**row)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate trust identity")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    # Detect output conflicts before mutating the shadow journal.
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        result = execute(data, keys, args.journal, lambda: time.time_ns()//1_000_000)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
