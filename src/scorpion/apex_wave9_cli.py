"""Private paper-shadow journal and independent sampled intraday evidence."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_futures import Contract
from .apex_futures_cli import _read
from .apex_intraday_paper import BookMark, BrokerMark, MarkPolicy, reconcile
from .apex_paper_bridge import join
from .apex_paper_evidence import AccountRule, Intent, Journal, PaperFill
from .apex_paper_lifecycle import Campaign, Checkpoint, Event, append, audit, initialize
from .apex_wave5_cli import _claim, _scope
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey], path: Path) -> object:
    common = {"campaign", "approval", "observer_key"}
    fields = {"init": set(), "audit": {"checkpoint", "checkpoint_claim"},
              "append": {"checkpoint", "checkpoint_claim", "event", "claim", "now_ms"},
              "marks": {"checkpoint", "checkpoint_claim", "policy", "broker", "books",
                        "mark_claim", "quote_claim"},
              "reconcile": {"checkpoint", "checkpoint_claim", "policy", "broker", "books",
                            "mark_claim", "quote_claim", "journal", "provider_fills",
                            "journal_claim", "rule", "rule_claim", "intent_claim"}}
    _scope(data, common | fields[mode])
    raw = dict(data["campaign"])
    campaign = Campaign(contracts=tuple(Contract(**r) for r in raw.pop("contracts")),
                        intents=tuple(Intent(**r) for r in raw.pop("intents")), **raw)
    approval, reviewer = _claim(data["approval"], keys)
    observer = keys[data["observer_key"]]
    if mode == "init":
        initialize(path, campaign, approval, reviewer, observer)
        return audit(path, campaign, approval, reviewer, observer)
    point = Checkpoint(**data["checkpoint"]) if data["checkpoint"] is not None else None
    proof = Claim(**data["checkpoint_claim"]) if data["checkpoint_claim"] is not None else None
    if mode == "append":
        return append(path, campaign, approval, reviewer, observer, Event(**data["event"]),
                      Claim(**data["claim"]), data["now_ms"], point, proof)
    result = audit(path, campaign, approval, reviewer, observer, point, proof)
    if mode == "audit":
        return result
    mark_claim, mark_key = _claim(data["mark_claim"], keys)
    if mark_key != observer:
        raise ValueError("paper observer identity mismatch")
    quote_claim, data_reviewer = _claim(data["quote_claim"], keys)
    if mode == "reconcile":
        journal_claim, journal_key = _claim(data["journal_claim"], keys)
        rule_claim, rule_key = _claim(data["rule_claim"], keys)
        intent_claim, intent_key = _claim(data["intent_claim"], keys)
        if journal_key != observer or rule_key != reviewer or intent_key != reviewer:
            raise ValueError("provider evidence reviewer mismatch")
        return join(campaign, result, Journal(**data["journal"]),
                    tuple(PaperFill(**r) for r in data["provider_fills"]), journal_claim,
                    observer, AccountRule(**data["rule"]), rule_claim, intent_claim, reviewer,
                    MarkPolicy(**data["policy"]), tuple(BrokerMark(**r) for r in data["broker"]),
                    tuple(BookMark(**r) for r in data["books"]), mark_claim, quote_claim,
                    data_reviewer)
    return reconcile(campaign, result, MarkPolicy(**data["policy"]),
                     tuple(BrokerMark(**r) for r in data["broker"]),
                     tuple(BookMark(**r) for r in data["books"]),
                     mark_claim, observer, quote_claim, data_reviewer)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "append", "audit", "marks", "reconcile"))
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust", type=Path, required=True)
    parser.add_argument("--trust-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("paper shadow only")
    raw = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(raw, {"keys"})
    keys: dict[str, TrustKey] = {}
    for row in raw["keys"]:
        key = TrustKey(**row)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate key")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        result = execute(args.mode, data, keys, args.journal)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
