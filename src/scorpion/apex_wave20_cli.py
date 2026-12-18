"""Offline, hash-pinned retrospective review accounting."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_decision_accountability import Decision, Outcome, Protocol, Report, account
from .apex_entry_verdict import Verdict
from .apex_futures_cli import _read
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .provenance import canonical_json


def execute(data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int) -> Report:
    _scope(data, {"campaign", "protocol", "seal", "reviewer", "observer",
                  "decisions", "outcomes"})
    campaign = _campaign(data["campaign"])
    if max(len(data["decisions"]), len(data["outcomes"])) > len(campaign.intents):
        raise ValueError("evidence roster bound")
    seal = Claim(**data["seal"])
    decisions = []
    for row in data["decisions"]:
        _scope(row, {"intent", "verdict", "claim"})
        raw = dict(row["verdict"])
        raw["blockers"] = tuple(raw["blockers"])
        decisions.append(Decision(row["intent"], Verdict(**raw), Claim(**row["claim"])))
    outcomes = []
    for row in data["outcomes"]:
        _scope(row, {"outcome", "claim"})
        outcomes.append((Outcome(**row["outcome"]), Claim(**row["claim"])))
    return account(campaign, Protocol(**data["protocol"]), seal, keys[seal.key_id],
                   tuple(decisions), keys[data["reviewer"]], tuple(outcomes),
                   keys[data["observer"]], now_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("input", "trust", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research-only scope")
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
    result = execute(data, keys, time.time_ns()//1_000_000)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
