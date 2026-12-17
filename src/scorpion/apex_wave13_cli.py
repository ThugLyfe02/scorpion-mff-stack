"""Wave XIII private evidence workflow; no provider or trading transport."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_acquisition import Estimate, InstrumentBinding
from .apex_attestation import Claim, TrustKey
from .apex_batch_acquisition import BatchEstimate, BatchPlan, aggregate, prepare
from .apex_forward_receipts import Batch, Checkpoint, Observation, Scope, SignedBatch
from .apex_forward_receipts import review as capture_review
from .apex_futures_cli import _read
from .apex_paper_evidence import AccountRule, PaperFill
from .apex_paper_lifecycle import Audit
from .apex_paper_preflight import Policy
from .apex_paper_preflight import review as preflight_review
from .apex_provider_reconcile import Position, Snapshot, Working
from .apex_receipt_bridge import BridgeReport
from .apex_roster import Disposition
from .apex_wave5_cli import _claim, _inventory, _plan, _policy, _scope
from .apex_wave6_cli import execute as receipt_execute
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .provenance import canonical_json


def _batches(data: dict[str, Any], keys: dict[str, TrustKey]) -> BatchPlan:
    _scope(data, {"bridge", "dispositions", "roster_claim", "plan", "bindings",
                  "policy", "batch_size"})
    raw = data["bridge"]
    bridge = receipt_execute("receipt", raw, keys)
    if not isinstance(bridge, BridgeReport):
        raise ValueError("signed receipt bridge required")
    claim, reviewer = _claim(data["roster_claim"], keys)
    if claim.signed_ms < max(Claim(**raw["source_claim"]).signed_ms,
                             Claim(**raw["observer_claim"]).signed_ms):
        raise ValueError("roster approval must follow receipt corroboration")
    return prepare(_inventory(raw["inventory"]),
                   tuple(Disposition(**d) for d in data["dispositions"]), bridge,
                   claim, reviewer, _plan(data["plan"]),
                   tuple(InstrumentBinding(**b) for b in data["bindings"]),
                   _policy(data["policy"]), data["batch_size"])


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path | None = None) -> object:
    if mode == "opening":
        _scope(data, {"audit", "snapshot", "rule", "policy", "observation", "rule_claim",
                      "approval", "now_ms"})
        if journal is None:
            raise ValueError("actual local paper journal required")
        audit = journal_execute("audit", data["audit"], keys, journal)
        if not isinstance(audit, Audit):
            raise ValueError("paper audit required")
        raw = dict(data["snapshot"])
        snapshot = Snapshot(positions=tuple(Position(**r) for r in raw.pop("positions")),
                            working=tuple(Working(**r) for r in raw.pop("working")),
                            fills=tuple(PaperFill(**r) for r in raw.pop("fills")), **raw)
        checkpoint = data["audit"]["checkpoint_claim"]
        if checkpoint is None or Claim(**checkpoint).signed_ms > snapshot.observed_ms:
            raise ValueError("opening checkpoint must precede snapshot")
        obs, observer = _claim(data["observation"], keys)
        rule_claim, reviewer = _claim(data["rule_claim"], keys)
        approval, custodian = _claim(data["approval"], keys)
        return preflight_review(_campaign(data["audit"]["campaign"]), audit, snapshot,
                                AccountRule(**data["rule"]), Policy(**data["policy"]),
                                obs, observer, rule_claim, reviewer, approval, custodian,
                                data["now_ms"])
    if journal is not None:
        raise ValueError("journal only used for opening")
    if mode == "forward-receipts":
        _scope(data, {"scope", "batches", "checkpoint", "checkpoint_claim", "observer_key"})
        raw = dict(data["scope"])
        scope = Scope(channels=tuple(raw.pop("channels")), **raw)
        captures = []
        for row in data["batches"]:
            _scope(row, {"batch", "claim"})
            raw = dict(row["batch"])
            batch = Batch(events=tuple(Observation(**e) for e in raw.pop("events")), **raw)
            captures.append(SignedBatch(batch, Claim(**row["claim"])))
        claim, custodian = _claim(data["checkpoint_claim"], keys)
        return capture_review(scope, tuple(captures), Checkpoint(**data["checkpoint"]),
                              claim, custodian, keys[data["observer_key"]])
    if mode == "batches":
        return _batches(data, keys)
    if mode == "batch-budget":
        _scope(data, {"batches", "estimates", "claim", "now_ms"})
        plan = _batches(data["batches"], keys)
        estimates = tuple(BatchEstimate(e["ordinal"], tuple(Estimate(**r) for r in e["estimates"]))
                          for e in data["estimates"])
        claim, reviewer = _claim(data["claim"], keys)
        return aggregate(plan, _policy(data["batches"]["policy"]), estimates, claim,
                         reviewer, data["now_ms"])
    raise ValueError("unknown mode")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("forward-receipts", "batches", "batch-budget", "opening"))
    for option in ("input", "trust", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    parser.add_argument("--journal", type=Path)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research-only scope")
    trust = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(trust, {"keys"})
    keys: dict[str, TrustKey] = {}
    for raw in trust["keys"]:
        key = TrustKey(**raw)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate trust identity")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    result = execute(args.mode, data, keys, args.journal)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
