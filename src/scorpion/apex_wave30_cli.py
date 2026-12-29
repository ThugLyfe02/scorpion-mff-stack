"""Sealed PAPER account loss memory and offline repair review (no order authority)."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from . import apex_loss_learning as learning
from . import apex_loss_memory as memory
from .apex_attestation import Claim, TrustKey, distinct_keys
from .apex_futures_cli import _read
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import GENESIS, Audit
from .apex_provider_reconcile import Position, Snapshot, Working
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave29_cli import evaluate
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey], archive: Path,
            journal: Path | None, now_ms: int) -> object:
    common = {"policy", "seal"}
    extra = {
        "init": set(), "memory": set(), "prepare": {"journal_audit", "snapshot",
            "snapshot_claim", "audit_claim", "contexts"},
        "append": {"journal_audit", "snapshot", "snapshot_claim", "audit_claim",
                   "contexts", "account_claim", "observer_claim"},
        "guard": {"recovery_review"}, "learn": {"repair_policy", "repair_seal"},
        "review-repair": {"repair_policy", "repair_seal", "review", "review_claim"},
    }[mode]
    _scope(data, common | extra | ({"expected_head"} if mode != "init" else set()))
    raw = dict(data["policy"])
    raw["campaign_sha256s"] = tuple(raw["campaign_sha256s"])
    raw["reduction_bps_by_loss"] = tuple(raw["reduction_bps_by_loss"])
    p = memory.Policy(**raw)
    seal = Claim(**data["seal"])
    if seal.signed_ms > now_ms:
        raise ValueError("future memory seal")
    if mode == "init":
        memory.initialize(archive, p, seal, keys)
        return memory.read(archive, p, seal, keys, GENESIS)
    head = data["expected_head"]
    m = memory.read(archive, p, seal, keys, head)
    if m.head_signed_ms > now_ms:
        raise ValueError("future memory head")
    if mode == "memory":
        return m
    if mode in ("learn", "review-repair"):
        rp = dict(data["repair_policy"])
        rp["candidates"] = tuple(learning.Rule(**dict(r, cohort=learning.Cohort(**r["cohort"])))
                                 for r in rp["candidates"])
        rs = Claim(**data["repair_seal"])
        if rs.key_id != seal.key_id:
            raise ValueError("repair custodian mismatch")
        proposal = learning.propose(learning.Policy(**rp), rs, keys[rs.key_id], m)
        if mode == "learn":
            return proposal
        rc = Claim(**data["review_claim"])
        distinct_keys(keys[rc.key_id], keys[seal.key_id], keys[p.account_reviewer],
                      keys[p.paper_observer], keys[p.context_observer])
        if not m.head_signed_ms <= rc.signed_ms <= now_ms:
            raise ValueError("repair review chronology")
        return {"proposal": proposal, "review_sha256": learning.review(
            proposal, learning.Review(**data["review"]), rc, keys[rc.key_id])}
    if journal is None:
        raise ValueError("actual paper journal required")
    if mode == "guard":
        rr = data["recovery_review"]
        ja = rr["economic_review"]["paper_review"]["current"]["journal_audit"]
        if (ja["approval"]["key_id"], ja["observer_key"]) != (
            p.account_reviewer, p.paper_observer
        ):
            raise ValueError("account journal identities")
        return memory.guard(p, m, _campaign(ja["campaign"]),
                            evaluate(rr, keys, journal, now_ms)[0])
    ja = data["journal_audit"]
    if (ja["approval"]["key_id"], ja["observer_key"]) != (p.account_reviewer, p.paper_observer):
        raise ValueError("account journal identities")
    a = journal_execute("audit", ja, keys, journal)
    if not isinstance(a, Audit) or ja["checkpoint_claim"] is None:
        raise ValueError("checkpointed journal audit required")
    sc, ac = Claim(**data["snapshot_claim"]), Claim(**data["audit_claim"])
    if Claim(**ja["checkpoint_claim"]).signed_ms > ac.signed_ms:
        raise ValueError("checkpoint precedes account review")
    snap = dict(data["snapshot"])
    s = Snapshot(positions=tuple(Position(**r) for r in snap.pop("positions")),
                 working=tuple(Working(**r) for r in snap.pop("working")),
                 fills=tuple(PaperFill(**r) for r in snap.pop("fills")), **snap)
    contexts = tuple((memory.Context(**r["context"]), Claim(**r["claim"]))
                     for r in data["contexts"])
    record = memory.prepare(p, seal, _campaign(ja["campaign"]), a, s, sc, ac,
                            contexts, m, keys, now_ms)
    if mode == "prepare":
        return record
    account, observer = Claim(**data["account_claim"]), Claim(**data["observer_claim"])
    if observer.signed_ms > now_ms:
        raise ValueError("future archive append")
    return memory.append(archive, p, seal, keys, head, record, account, observer)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "memory", "prepare", "append", "guard",
                                        "learn", "review-repair"))
    for name in ("input", "trust", "out", "archive"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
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
        result = execute(args.mode, data, keys, args.archive, args.journal,
                         time.time_ns()//1_000_000)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
