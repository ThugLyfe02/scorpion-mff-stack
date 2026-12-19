"""Private Wave XIV source storage, experiment exposure and gap diagnostics."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_execution_gap import GapReport
from .apex_experiment_ledger import Checkpoint as ExperimentCheckpoint
from .apex_experiment_ledger import Experiment, Ledger, SignedExperiment, require_fresh
from .apex_experiment_ledger import review as experiment_review
from .apex_forward_receipts import Batch, Checkpoint, Observation, Scope, SignedBatch
from .apex_futures_cli import _read
from .apex_gap_calibration import Evidence, Policy, evaluate
from .apex_native_seal import Cohort, NativeSeal
from .apex_receipt_spool import append, export, head, initialize
from .apex_runner_native import Session
from .apex_wave5_cli import _claim, _plan, _scope
from .apex_wave8_cli import _seal
from .apex_wave8_cli import execute as native_execute
from .apex_wave10_cli import _campaign
from .apex_wave10_cli import execute as paper_execute
from .provenance import canonical_json


def _signed(raw: dict[str, Any]) -> SignedBatch:
    _scope(raw, {"batch", "claim"})
    batch = dict(raw["batch"])
    return SignedBatch(Batch(events=tuple(Observation(**e) for e in batch.pop("events")), **batch),
                       Claim(**raw["claim"]))


def _experiment(raw: dict[str, Any]) -> SignedExperiment:
    _scope(raw, {"experiment", "seal_claim", "disclosure"})
    x = raw["experiment"]
    s = dict(x["seal"])
    seal = NativeSeal(train=Cohort(**s.pop("train")), holdout=Cohort(**s.pop("holdout")),
                      train_ids=tuple(s.pop("train_ids")), holdout_ids=tuple(s.pop("holdout_ids")),
                      purged_ids=tuple(s.pop("purged_ids")), **s)

    def sessions(name: str) -> tuple[Session, ...]:
        return tuple(Session(**dict(r, signals=tuple(r["signals"]))) for r in x[name])

    exp = Experiment(seal, _plan(x["train"]), _plan(x["holdout"]),
                     sessions("train_sessions"), sessions("holdout_sessions"),
                     x["prior_sha256"], x["ordinal"])
    return SignedExperiment(exp, Claim(**raw["seal_claim"]), Claim(**raw["disclosure"]))


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            spool: Path | None = None, journal_root: Path | None = None) -> object:
    if mode.startswith("spool-"):
        if spool is None or journal_root is not None:
            raise ValueError("private spool path required")
        common = {"scope", "observer_key"}
        extras = {"spool-init": set(), "spool-head": set(), "spool-append": {"signed"},
                  "spool-export": {"checkpoint", "checkpoint_claim"}}
        _scope(data, common | extras[mode])
        raw = dict(data["scope"])
        scope = Scope(channels=tuple(raw.pop("channels")), **raw)
        observer = keys[data["observer_key"]]
        if mode == "spool-init":
            initialize(spool, scope, observer)
            return head(spool, scope, observer)
        if mode == "spool-head":
            return head(spool, scope, observer)
        if mode == "spool-append":
            return append(spool, scope, observer, _signed(data["signed"]))
        claim, custodian = _claim(data["checkpoint_claim"], keys)
        return export(spool, scope, observer, Checkpoint(**data["checkpoint"]), claim, custodian)
    if spool is not None:
        raise ValueError("spool only for capture storage")
    if mode == "experiment-ledger":
        if journal_root is not None:
            raise ValueError("experiment ledger requires no journal")
        _scope(data, {"experiments", "checkpoint", "checkpoint_claim", "researcher_key", "now_ms"})
        claim, custodian = _claim(data["checkpoint_claim"], keys)
        return experiment_review(tuple(_experiment(x) for x in data["experiments"]),
                                 ExperimentCheckpoint(**data["checkpoint"]), claim, custodian,
                                 keys[data["researcher_key"]], data["now_ms"])
    if mode == "guarded-release":
        if journal_root is not None:
            raise ValueError("guarded release requires no paper journal")
        _scope(data, {"ledger", "release"})
        result = execute("experiment-ledger", data["ledger"], keys)
        if not isinstance(result, Ledger):
            raise ValueError("recomputed exposure ledger required")
        release = data["release"]
        require_fresh(result, _seal(release["seal"]))
        checkpoint, custodian = _claim(data["ledger"]["checkpoint_claim"], keys)
        release_claim, release_key = _claim(release["release_claim"], keys)
        _, researcher = _claim(release["selection_claim"], keys)
        if (custodian != release_key or researcher != keys[data["ledger"]["researcher_key"]]
                or checkpoint.signed_ms > release_claim.signed_ms):
            raise ValueError("ledger/release key or chronology mismatch")
        return {"ledger": result.report_sha256, "holdout": native_execute("release", release, keys),
                "authority": "RESEARCH_ONLY", "authorizes_orders": False}
    if mode == "gap-calibration":
        _scope(data, {"campaigns", "policy", "entries", "seal", "observer_key"})
        if journal_root is None or not journal_root.is_dir():
            raise ValueError("explicit private journal root required")
        if not 2 <= len(data["entries"]) <= 128:
            raise ValueError("campaign bound")
        entries = []
        for row in data["entries"]:
            _scope(row, {"journal_name", "gap", "claim"})
            name = Path(row["journal_name"])
            if name.name != str(name) or name.suffix != ".sqlite":
                raise ValueError("direct private journal filename required")
            result = paper_execute("gap", row["gap"], keys, journal_root/name)
            if not isinstance(result, GapReport):
                raise ValueError("recomputed gap required")
            claim = Claim(**row["claim"])
            if claim.signed_ms < Claim(**row["gap"]["paper_claim"]).signed_ms:
                raise ValueError("calibration claim precedes gap observation")
            entries.append(Evidence(_campaign(row["gap"]["journal_reconcile"]["campaign"]),
                                    result, claim))
        claim, custodian = _claim(data["seal"], keys)
        return evaluate(tuple(_campaign(c) for c in data["campaigns"]), Policy(**data["policy"]),
                        tuple(entries), claim, custodian, keys[data["observer_key"]])
    raise ValueError("unknown mode")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("spool-init", "spool-head", "spool-append",
                                        "spool-export", "experiment-ledger", "gap-calibration",
                                        "guarded-release"))
    for option in ("input", "trust", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    parser.add_argument("--spool", type=Path)
    parser.add_argument("--journal-root", type=Path)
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
    result = execute(args.mode, data, keys, args.spool, args.journal_root)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
