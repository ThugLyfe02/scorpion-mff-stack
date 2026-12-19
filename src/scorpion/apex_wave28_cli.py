"""Recompute frozen historical tournament folds and additional PAPER review."""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey, verify
from .apex_economic_reservation import EconomicReceipt, consume
from .apex_economic_witness import (
    Estimate,
    Fold,
    History,
    Policy,
    ReviewedFold,
    Witness,
    review,
    validate,
)
from .apex_entry_verdict import Verdict
from .apex_futures import integer
from .apex_futures_cli import _read
from .apex_paper_lifecycle import Checkpoint, Event
from .apex_review_coordinator import Dossier
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .apex_wave23_cli import evaluate as paper_review
from .apex_wave27_cli import _protocol, admission
from .apex_wave27_cli import execute as tournament
from .provenance import canonical_json, stable_hash


def history(data: dict[str, Any], keys: dict[str, TrustKey],
            now_ms: int) -> tuple[History, Policy, tuple[ReviewedFold, ...]]:
    _scope(data, {"policy", "seal", "folds"})
    raw = dict(data["policy"])
    raw["folds"] = tuple(Fold(**f) for f in raw["folds"])
    p = Policy(**raw)
    seal = Claim(**data["seal"])
    if len(data["folds"]) != len(p.folds):
        raise ValueError("fold roster")
    verify(seal, keys[seal.key_id], "apex-economic-witness-policy", "CUSTODIAN",
           stable_hash(p))
    folds = []
    exports: set[str] = set()
    for idx, (f, row) in enumerate(zip(p.folds, data["folds"], strict=True)):
        _scope(row, {"tournament", "admission"})
        t = row["tournament"]
        c = _campaign(t["campaign"])
        protocol = _protocol(t["protocol"])
        if (stable_hash(c) != f.campaign_sha256 or stable_hash(protocol) != f.protocol_sha256):
            raise ValueError("fold scope")
        # Reject repeated raw-export identities across chronological folds.
        identifiers = {s["original_export_sha256"] for s in t["capture"]["segments"]}
        if identifiers & exports:
            raise ValueError("cross-fold shared capture export identity")
        exports.update(identifiers)
        report = tournament(t, keys, now_ms)
        ad = None
        if row["admission"] is not None:
            a = dict(row["admission"])
            _scope(a, {"prior_campaign", "paper_dossier", "policy", "seal",
                       "research_review", "paper_review"})
            a["tournament"] = t
            ad = admission(a, keys, now_ms)
            if (idx+1 < len(p.folds) and Claim(**a["research_review"]).signed_ms
                    >= data["folds"][idx+1]["tournament"]["campaign"]["starts_ms"]):
                # Later admission reviews cannot enter a predeclared fold chronology.
                raise ValueError("fold review chronology")
        folds.append(ReviewedFold(c, protocol, report, ad))
    result = tuple(folds)
    return validate(p, seal, keys[seal.key_id], result, now_ms), p, result


def evaluate(data: dict[str, Any], keys: dict[str, TrustKey],
             journal: Path, now_ms: int) -> tuple[Witness, Dossier, Verdict]:
    _scope(data, {"history", "history_claim", "paper_review", "estimate", "estimate_claim"})
    proof = Claim(**data["history_claim"])
    # Evaluate historical evidence at its independently declared review time.
    if proof.signed_ms > now_ms:
        raise ValueError("future history review")
    h, policy, folds = history(data["history"], keys, proof.signed_ms)
    current = data["paper_review"]["current"]
    c = _campaign(current["journal_audit"]["campaign"])
    dossier, verdict = paper_review(data["paper_review"], keys, journal, now_ms)
    witness = review(c, current["intent_id"], dossier, verdict, policy, folds[-1].protocol, h,
                     proof, Estimate(**data["estimate"]), Claim(**data["estimate_claim"]),
                     keys, now_ms)
    return witness, dossier, verdict



def execute(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path,
            now_ms: int) -> Witness:
    return evaluate(data, keys, journal, now_ms)[0]


def reserve_shadow(data: dict[str, Any], keys: dict[str, TrustKey], journal: Path,
                   clock_ms: Callable[[], int]) -> EconomicReceipt:
    _scope(data, {"review", "review_ms", "economic_claim", "review_claim", "event", "event_claim"})
    now = integer(data["review_ms"], 1, clock_ms())
    evaluation = data["review"]
    witness, dossier, verdict = evaluate(evaluation, keys, journal, now)
    raw = evaluation["paper_review"]["current"]["journal_audit"]
    if raw["checkpoint"] is None or raw["checkpoint_claim"] is None:
        raise ValueError("fresh signed checkpoint required")
    approval = Claim(**raw["approval"])
    return consume(journal, _campaign(raw["campaign"]), approval, keys[approval.key_id],
                   keys[raw["observer_key"]], Checkpoint(**raw["checkpoint"]),
                   Claim(**raw["checkpoint_claim"]), dossier, verdict, witness,
                   Claim(**data["economic_claim"]), Claim(**data["review_claim"]),
                   Event(**data["event"]), Claim(**data["event_claim"]), clock_ms)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("history", "review", "reserve-shadow"))
    for name in ("input", "trust", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--journal", type=Path)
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
    if args.mode != "history" and args.journal is None:
        raise ValueError("journal required")
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        now = time.time_ns()//1_000_000
        result: History | Witness | EconomicReceipt
        if args.mode == "history":
            result = history(data, keys, now)[0]
        elif args.mode == "review":
            result = execute(data, keys, args.journal, now)
        else:
            result = reserve_shadow(data, keys, args.journal, lambda: time.time_ns()//1_000_000)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
