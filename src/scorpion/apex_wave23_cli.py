"""Recompute historical challenge and current paper review; never send orders."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_entry_verdict import Qualification, Verdict
from .apex_futures_cli import _read
from .apex_native_decision_audit import CalibrationProtocol
from .apex_review_coordinator import Dossier, ReviewPolicy, coordinate
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .apex_wave19_cli import execute as review_execute
from .apex_wave21_cli import _model
from .apex_wave22_cli import execute as challenge_execute
from .provenance import canonical_json


def evaluate(data: dict[str, Any], keys: dict[str, TrustKey],
             journal: Path, now_ms: int) -> tuple[Dossier, Verdict]:
    _scope(data, {"historical", "current", "review_policy", "review_policy_seal"})
    historical, current = data["historical"], data["current"]
    cp_raw = dict(historical["calibration"])
    cp_raw["model"] = _model(cp_raw["model"])
    cp = CalibrationProtocol(**cp_raw)
    policy = ReviewPolicy(**data["review_policy"])
    seal = Claim(**data["review_policy_seal"])
    # Reject expensive historical reconstruction if the chronological binding
    # is impossible. No externally serialized report can substitute for it.
    source_ms = current["source"]["signal"]["received_ms"]
    qualification_claim = Claim(**current["evidence"]["qualification_claim"])
    if (not cp.deadline_ms <= qualification_claim.signed_ms < source_ms <= now_ms
            or seal.key_id != current["evidence"]["policy_claim"]["key_id"]
            or seal.key_id != historical["challenge_seal"]["key_id"]):
        raise ValueError("review chronology or custodian binding")
    report = challenge_execute(historical, keys, now_ms)
    verdict = review_execute(current, keys, journal, now_ms)
    if not isinstance(verdict, Verdict):
        raise ValueError("fresh journal-backed verdict required")
    dossier = coordinate(_campaign(current["journal_audit"]["campaign"]),
                      current["intent_id"], Qualification(**current["qualification"]), verdict,
                      _campaign(historical["campaign"]), cp, report, policy, seal,
                      keys[seal.key_id], source_ms, now_ms)
    return dossier, verdict


def execute(data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path, now_ms: int) -> Dossier:
    return evaluate(data, keys, journal, now_ms)[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("input", "trust", "journal", "out"):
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
    result = execute(data, keys, args.journal, time.time_ns()//1_000_000)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
