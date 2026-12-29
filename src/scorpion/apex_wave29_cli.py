"""Journal-backed post-loss PAPER review and supervised shadow reservation."""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_economic_witness import Witness
from .apex_entry_verdict import Verdict
from .apex_futures import integer
from .apex_futures_cli import _read
from .apex_loss_autopsy import Autopsy, autopsy
from .apex_loss_recovery import Incident, Policy, Report, assess
from .apex_loss_reservation import Receipt, consume_recovery
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Audit, Checkpoint, Event
from .apex_portfolio_guard import Shock
from .apex_provider_reconcile import Position, Snapshot, Working
from .apex_review_coordinator import Dossier
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave25_cli import execute as outcome_review
from .apex_wave28_cli import evaluate as economic_review
from .provenance import canonical_json


def evaluate(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path,
             now_ms: int) -> tuple[Report, Witness, Dossier, Verdict]:
    _scope(data, {"economic_review", "policy", "seal", "incident", "incident_claim"})
    er = data["economic_review"]
    current = er["paper_review"]["current"]
    raw = dict(data["policy"])
    raw["reduction_bps_by_loss"] = tuple(raw["reduction_bps_by_loss"])
    raw["shocks"] = tuple(Shock(**s) for s in raw["shocks"])
    p = Policy(**raw)
    seal = Claim(**data["seal"])
    portfolio = current["portfolio"]
    if (tuple(Shock(**s) for s in portfolio["shocks"]) != p.shocks
            or portfolio["policy"]["friction_ticks"] != p.friction_ticks
            or seal.key_id != current["evidence"]["policy_claim"]["key_id"]
            or p.incident_reviewer_key in {claim["key_id"] for claim in current["evidence"].values()}
            or p.incident_reviewer_key in (er["history_claim"]["key_id"],
                                          er["estimate_claim"]["key_id"])):
        raise ValueError("post-loss risk or independent reviewer scope")
    ja = current["journal_audit"]
    c = _campaign(ja["campaign"])
    a = journal_execute("audit", ja, keys, journal)
    if not isinstance(a, Audit):
        raise ValueError("actual shadow journal audit required")
    snap = dict(current["snapshot"])
    snapshot = Snapshot(positions=tuple(Position(**x) for x in snap.pop("positions")),
                        working=tuple(Working(**x) for x in snap.pop("working")),
                        fills=tuple(PaperFill(**x) for x in snap.pop("fills")), **snap)
    witness, dossier, verdict = economic_review(er, keys, journal, now_ms)
    incident = None if data["incident"] is None else Incident(**data["incident"])
    incident_claim = None if data["incident_claim"] is None else Claim(**data["incident_claim"])
    if (incident is None) != (incident_claim is None):
        raise ValueError("incident and claim required together")
    result = assess(c, p, seal, a, snapshot, Claim(**current["evidence"]["snapshot_claim"]),
                    Claim(**current["evidence"]["audit_claim"]), witness, verdict,
                    current["intent_id"], current["source"]["signal"]["received_ms"],
                    incident, incident_claim, keys, now_ms)
    return result, witness, dossier, verdict


def reserve_shadow(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path,
                   clock_ms: Callable[[], int]) -> Receipt:
    _scope(data, {"review", "review_ms", "recovery_claim", "economic_claim", "review_claim",
                  "event", "event_claim"})
    now = integer(data["review_ms"], 1, clock_ms())
    raw = data["review"]
    recovery, witness, dossier, verdict = evaluate(raw, keys, journal, now)
    ja = raw["economic_review"]["paper_review"]["current"]["journal_audit"]
    if ja["checkpoint"] is None or ja["checkpoint_claim"] is None:
        raise ValueError("fresh checkpoint required")
    approval = Claim(**ja["approval"])
    return consume_recovery(journal, _campaign(ja["campaign"]), approval, keys[approval.key_id],
                            keys[ja["observer_key"]], Checkpoint(**ja["checkpoint"]),
                            Claim(**ja["checkpoint_claim"]), dossier, verdict, witness, recovery,
                            Claim(**data["recovery_claim"]), Claim(**data["economic_claim"]),
                            Claim(**data["review_claim"]), Event(**data["event"]),
                            Claim(**data["event_claim"]), clock_ms)


def diagnose(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path,
             now_ms: int) -> Autopsy:
    _scope(data, {"outcome_review", "gap_review_threshold_cents"})
    raw = data["outcome_review"]
    report = outcome_review(raw, keys, journal, now_ms)
    return autopsy(_campaign(raw["journal_audit"]["campaign"]), report,
                   data["gap_review_threshold_cents"])


def main() -> None:

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("autopsy", "review", "reserve-shadow"))
    for name in ("input", "trust", "out", "journal"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    scope = "SUPERVISED_PAPER_SHADOW_ONLY" if args.mode == "reserve-shadow" else "RESEARCH_ONLY"
    if data.pop("authority", None) != scope:
        raise ValueError("command authority scope")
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
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        result: Autopsy | Report | Receipt
        if args.mode == "autopsy":
            result = diagnose(data, keys, args.journal, time.time_ns()//1_000_000)
        elif args.mode == "review":
            result = evaluate(data, keys, args.journal, time.time_ns()//1_000_000)[0]
        else:
            result = reserve_shadow(data, keys, args.journal, lambda: time.time_ns()//1_000_000)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
