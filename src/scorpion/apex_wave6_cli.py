"""Offline Wave VI evidence commands; never connects to a trading venue."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_campaign import Checkpoint, Transition, append_transition, audit_journal, create_journal
from .apex_frontier import FrontierPolicy
from .apex_futures_cli import _read
from .apex_native import NativePolicy, NativeRecord, Segment, admit_native, replay_native
from .apex_receipt_bridge import ChannelBinding, Link, Message, Receipt, ReceiptPolicy, corroborate
from .apex_surveillance import (
    Pair,
    SessionEvidence,
    SessionRoster,
    SignedSession,
    SurveillancePolicy,
    monitor,
)
from .apex_wave5_cli import _claim, _inventory, _plan, _scope
from .provenance import canonical_json, stable_hash


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path | None = None) -> object:
    if mode in ("native", "native-manifest"):
        common = {"plan", "segments", "records"}
        _scope(data, common if mode == "native-manifest" else common | {
            "claim", "frontier_policy", "native_policy"})
        plan = _plan(data["plan"])
        segments = tuple(Segment(**r) for r in data["segments"])
        records = tuple(NativeRecord(**r) for r in data["records"])
        if mode == "native-manifest":
            return {"scope_sha256": stable_hash((plan.contracts, segments, stable_hash(records))),
                    "records_sha256": stable_hash(records), "authority": "UNREVIEWED_HASH_ONLY"}
        claim, key = _claim(data["claim"], keys)
        admission = admit_native(plan.contracts, segments, records, claim, key)
        return {"admission": admission, "replay": replay_native(
            plan, admission, FrontierPolicy(**data["frontier_policy"]),
            NativePolicy(**data["native_policy"]))}
    if mode == "receipt":
        _scope(data, {"inventory", "messages", "receipts", "channels", "links", "policy",
                      "source_claim", "observer_claim"})
        source, source_key = _claim(data["source_claim"], keys)
        observer, observer_key = _claim(data["observer_claim"], keys)
        return corroborate(_inventory(data["inventory"]),
                           tuple(Message(**r) for r in data["messages"]),
                           tuple(Receipt(**r) for r in data["receipts"]),
                           tuple(ChannelBinding(**r) for r in data["channels"]),
                           tuple(Link(**r) for r in data["links"]),
                           ReceiptPolicy(**data["policy"]), source, source_key, observer,
                           observer_key)
    if mode == "monitor":
        _scope(data, {"roster", "policy", "seal", "sessions", "observer_key_id", "now_ms"})
        seal, custodian = _claim(data["seal"], keys)
        sessions: list[SignedSession] = []
        for row in data["sessions"]:
            _scope(row, {"evidence", "claim"})
            raw = dict(row["evidence"])
            evidence = SessionEvidence(pairs=tuple(Pair(**r) for r in raw.pop("pairs")), **raw)
            sessions.append(SignedSession(evidence, Claim(**row["claim"])))
        return monitor(tuple(SessionRoster(**dict(r, signal_ids=tuple(r["signal_ids"])))
                             for r in data["roster"]), SurveillancePolicy(**data["policy"]),
                       seal, custodian, tuple(sessions), keys[data["observer_key_id"]],
                       data["now_ms"])
    if journal is None:
        raise ValueError("private journal path required")
    registry = tuple(keys.values())
    if mode == "campaign-init":
        _scope(data, {"campaign"})
        create_journal(journal, data["campaign"], registry)
        return audit_journal(journal, data["campaign"], registry)
    common = {"campaign", "checkpoint", "checkpoint_claim"}
    _scope(data, common if mode == "campaign-audit" else common | {
        "transition", "claim", "now_ms"})
    point = Checkpoint(**data["checkpoint"]) if data["checkpoint"] is not None else None
    proof = Claim(**data["checkpoint_claim"]) if data["checkpoint_claim"] is not None else None
    if mode == "campaign-audit":
        return audit_journal(journal, data["campaign"], registry, point, proof)
    if mode == "campaign-append":
        return append_transition(journal, data["campaign"], registry,
                                 Transition(**data["transition"]), Claim(**data["claim"]),
                                 data["now_ms"], point, proof)
    raise ValueError("unknown command")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("native-manifest", "native", "receipt", "monitor",
                                        "campaign-init", "campaign-audit", "campaign-append"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust", type=Path)
    parser.add_argument("--trust-sha256")
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 256 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research scope")
    keys: dict[str, TrustKey] = {}
    if args.mode != "native-manifest":
        if args.trust is None or args.trust_sha256 is None:
            raise ValueError("separately pinned trust registry required")
        trust = _read(args.trust, args.trust_sha256, 64 << 10)
        _scope(trust, {"keys"})
        for row in trust["keys"]:
            key = TrustKey(**row)
            if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
                raise ValueError("duplicate trust key")
            keys[key.key_id] = key
        if not 1 <= len(keys) <= 64:
            raise ValueError("trust registry bound")
    elif args.trust is not None or args.trust_sha256 is not None:
        raise ValueError("unexpected trust registry")
    if args.mode.startswith("campaign-") != (args.journal is not None):
        raise ValueError("journal argument scope")
    # Reserve output before a mutating journal operation. A crash may leave an
    # empty output file; reconcile via campaign-audit rather than guessing.
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        report = execute(args.mode, data, keys, args.journal)
        stream.write(canonical_json(report)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
