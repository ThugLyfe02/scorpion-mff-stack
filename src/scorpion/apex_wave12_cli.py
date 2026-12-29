"""Private Wave XII evidence operations. No market-data or order transport."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_acquisition import InstrumentBinding, plan_acquisition
from .apex_attestation import TrustKey
from .apex_campaign_dossier import Policy, assess
from .apex_evidence_frontier import quote_coverage, receipt_queue
from .apex_futures_cli import _read
from .apex_paper_bridge import IntegratedPaper
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Audit
from .apex_provider_reconcile import Comparison, Position, Snapshot, Working
from .apex_receipt_bridge import BridgeReport
from .apex_wave5_cli import _claim, _inventory, _plan, _policy, _scope
from .apex_wave6_cli import execute as receipt_execute
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave10_cli import execute as provider_execute
from .apex_wave11_cli import execute as research_execute
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path | None = None) -> object:
    if mode == "dossier":
        _scope(data, {"reconcile", "snapshot", "policy", "seal", "review", "now_ms"})
        if journal is None:
            raise ValueError("actual local paper journal required")
        reconcile = data["reconcile"]
        snap = data["snapshot"]
        audit_input = snap["journal_audit"]
        if reconcile["campaign"] != audit_input["campaign"]:
            raise ValueError("same paper campaign required")
        audit = journal_execute("audit", audit_input, keys, journal)
        integrated = journal_execute("reconcile", reconcile, keys, journal)
        comparison = provider_execute("snapshot", snap, keys, journal)
        if (not isinstance(audit, Audit) or not isinstance(integrated, IntegratedPaper)
                or not isinstance(comparison, Comparison)):
            raise ValueError("paper evidence required")
        seal, custodian = _claim(data["seal"], keys)
        proof, reviewer = _claim(data["review"], keys)
        raw = dict(snap["snapshot"])
        snapshot = Snapshot(positions=tuple(Position(**r) for r in raw.pop("positions")),
                            working=tuple(Working(**r) for r in raw.pop("working")),
                            fills=tuple(PaperFill(**r) for r in raw.pop("fills")), **raw)
        return assess(_campaign(audit_input["campaign"]), audit, integrated, comparison,
                      snapshot, Policy(**data["policy"]), seal, custodian, proof, reviewer,
                      data["now_ms"])
    if journal is not None:
        raise ValueError("journal only used for dossier")
    if mode == "receipt-queue":
        _scope(data, {"inventory"})
        return receipt_queue(_inventory(data["inventory"]))
    if mode == "corroborated-queue":
        result = receipt_execute("receipt", data, keys)
        if not isinstance(result, BridgeReport):
            raise ValueError("actual signed bridge required")
        return receipt_queue(_inventory(data["inventory"]), result)
    if mode == "quote-coverage":
        _scope(data, {"plan", "bindings", "policy"})
        plan = _plan(data["plan"])
        bindings = tuple(InstrumentBinding(**r) for r in data["bindings"])
        policy = _policy(data["policy"])
        return quote_coverage(plan, bindings, policy, plan_acquisition(plan, bindings, policy))
    if mode == "delay":
        return research_execute("delay", data, keys)
    raise ValueError("unknown mode")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("receipt-queue", "corroborated-queue", "quote-coverage",
                                        "delay", "dossier"))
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
