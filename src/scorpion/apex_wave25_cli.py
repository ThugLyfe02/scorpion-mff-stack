"""Offline full-roster paper outcome research; no provider transport."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_decision_accountability import Decision, Protocol
from .apex_entry_verdict import Verdict
from .apex_futures_cli import _read
from .apex_outcome_accountability import Policy, Report, evaluate
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Audit
from .apex_provider_reconcile import Position, Snapshot, Working
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave21_cli import _model
from .apex_wave22_cli import _capture
from .provenance import canonical_json


def execute(data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path, now_ms: int) -> Report:
    _scope(data, {"journal_audit", "protocol", "protocol_seal", "policy", "policy_seal",
                  "decisions", "snapshot", "snapshot_claim", "audit_claim", "capture", "model"})
    ja = data["journal_audit"]
    campaign = _campaign(ja["campaign"])
    a = journal_execute("audit", ja, keys, journal)
    if not isinstance(a, Audit):
        raise ValueError("actual journal audit required")
    raw = dict(data["snapshot"])
    snapshot = Snapshot(positions=tuple(Position(**p) for p in raw.pop("positions")),
                        working=tuple(Working(**w) for w in raw.pop("working")),
                        fills=tuple(PaperFill(**f) for f in raw.pop("fills")), **raw)
    sc, ac = Claim(**data["snapshot_claim"]), Claim(**data["audit_claim"])
    ps, seal = Claim(**data["protocol_seal"]), Claim(**data["policy_seal"])
    if (sc.key_id != ja["observer_key"] or ac.key_id != ja["approval"]["key_id"]
            or seal.key_id != ps.key_id or ja["checkpoint_claim"] is None
            or Claim(**ja["checkpoint_claim"]).signed_ms > ac.signed_ms):
        raise ValueError("journal and review key binding")
    if len(data["decisions"]) > len(campaign.intents):
        raise ValueError("decision roster bound")
    decisions = []
    for row in data["decisions"]:
        _scope(row, {"intent", "verdict", "claim"})
        v = dict(row["verdict"])
        v["blockers"] = tuple(v["blockers"])
        decisions.append(Decision(row["intent"], Verdict(**v), Claim(**row["claim"])))
    capture = _capture(data["capture"])
    return evaluate(campaign, Protocol(**data["protocol"]), ps, Policy(**data["policy"]),
                    seal, keys[seal.key_id], tuple(decisions), keys[ac.key_id], keys[sc.key_id],
                    a, snapshot, sc, ac, capture, keys[capture.claim.key_id],
                    _model(data["model"]), now_ms)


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
