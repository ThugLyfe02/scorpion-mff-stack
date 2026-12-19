"""Private journal-backed paper entry review; no broker transport."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_entry_verdict import Evidence, Policy, Portfolio, Qualification, Source, review
from .apex_futures import Quote, Signal
from .apex_futures_cli import _read
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Audit
from .apex_portfolio_guard import AccountLimit, AccountState, Exposure, GuardPolicy, Shock
from .apex_provider_reconcile import Position, Snapshot, Working
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .provenance import canonical_json


def execute(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path, now_ms: int) -> object:
    _scope(data, {"journal_audit", "intent_id", "snapshot", "source", "quote", "qualification",
                  "portfolio", "policy", "evidence"})
    audit_input = data["journal_audit"]
    result = journal_execute("audit", audit_input, keys, journal)
    if not isinstance(result, Audit):
        raise ValueError("actual journal audit required")
    campaign = _campaign(audit_input["campaign"])
    raw = dict(data["snapshot"])
    snapshot = Snapshot(positions=tuple(Position(**p) for p in raw.pop("positions")),
                        working=tuple(Working(**w) for w in raw.pop("working")),
                        fills=tuple(PaperFill(**f) for f in raw.pop("fills")), **raw)
    raw_source = dict(data["source"])
    source = Source(signal=Signal(**raw_source.pop("signal")), **raw_source)
    p = data["portfolio"]
    _scope(p, {"limit", "state", "actual", "proposed", "shocks", "policy"})
    portfolio = Portfolio(AccountLimit(**p["limit"]), AccountState(**p["state"]),
                          tuple(Exposure(**x) for x in p["actual"]), Exposure(**p["proposed"]),
                          tuple(Shock(**x) for x in p["shocks"]), GuardPolicy(**p["policy"]))
    evidence = Evidence(**{name: Claim(**claim) for name, claim in data["evidence"].items()})
    if (evidence.audit_claim.key_id != audit_input["approval"]["key_id"]
            or evidence.snapshot_claim.key_id != audit_input["observer_key"]):
        raise ValueError("review keys differ from journal binding")
    checkpoint = audit_input["checkpoint_claim"]
    if checkpoint is not None and Claim(**checkpoint).signed_ms > evidence.audit_claim.signed_ms:
        raise ValueError("audit review precedes checkpoint")
    return review(campaign, data["intent_id"], result, snapshot, source, Quote(**data["quote"]),
                  Qualification(**data["qualification"]), portfolio, Policy(**data["policy"]),
                  evidence, keys, now_ms)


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
    roster = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(roster, {"keys"})
    keys: dict[str, TrustKey] = {}
    for row in roster["keys"]:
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
