"""Private offline evidence commands for APEX Wave V.

No command accesses a data vendor, broker or trading venue. Every input is
pinned; signed modes require a separately supplied pinned trust-key registry.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_acquisition import (
    Acquisition,
    AcquisitionPolicy,
    Estimate,
    Gap,
    InstrumentBinding,
    Request,
    plan_acquisition,
    review_budget,
)
from .apex_attestation import Claim, TrustKey
from .apex_evidence_envelope import ExactMean
from .apex_frontier import FrontierPolicy
from .apex_futures import Contract, Plan, Quote, Signal
from .apex_futures_cli import _read
from .apex_paper_evidence import (
    AccountRule,
    Intent,
    Journal,
    PaperFill,
    PaperQualification,
    TradeAudit,
    qualify_paper,
)
from .apex_readiness import ReadinessPolicy, assess_readiness
from .apex_roster import Admission, CandidateRow, Disposition, Inventory, SourceFile, admit_roster
from .apex_sealed_lab import (
    Cohort,
    LockedCell,
    LockedReport,
    Release,
    Seal,
    TrainingReceipt,
    evaluate_released,
    train_locked,
)
from .apex_strategy_lab import Candidate, LabPolicy, SessionWindow
from .provenance import canonical_json


def _scope(data: dict[str, Any], fields: set[str]) -> None:
    if set(data) != fields:
        raise ValueError("command input scope")


def _plan(data: dict[str, Any]) -> Plan:
    p = dict(data)
    return Plan(signals=tuple(Signal(**r) for r in p.pop("signals")),
                contracts=tuple(Contract(**r) for r in p.pop("contracts")),
                delays_ms=tuple(p.pop("delays_ms")), stress_ticks=tuple(p.pop("stress_ticks")), **p)


def _inventory(data: dict[str, Any]) -> Inventory:
    d = dict(data)
    return Inventory(files=tuple(tuple(v) for v in d.pop("files")),
                     candidates=tuple(CandidateRow(**r) for r in d.pop("candidates")),
                     counts=tuple(tuple(v) for v in d.pop("counts")), **d)


def _admission(data: dict[str, Any]) -> Admission:
    d = dict(data)
    return Admission(signals=tuple(Signal(**r) for r in d.pop("signals")), **d)


def _policy(data: dict[str, Any]) -> AcquisitionPolicy:
    d = dict(data)
    return AcquisitionPolicy(schemas=tuple(d.pop("schemas")), **d)


def _seal(data: dict[str, Any]) -> Seal:
    d = dict(data)
    return Seal(training=Cohort(**d.pop("training")), holdout=Cohort(**d.pop("holdout")),
                train_ids=tuple(d.pop("train_ids")), holdout_ids=tuple(d.pop("holdout_ids")),
                purged_ids=tuple(d.pop("purged_ids")), **d)


def _claim(data: dict[str, Any], keys: dict[str, TrustKey]) -> tuple[Claim, TrustKey]:
    claim = Claim(**data)
    if claim.key_id not in keys:
        raise ValueError("claim key not pinned")
    return claim, keys[claim.key_id]


def _execute(mode: str, data: dict[str, Any], base: Path, keys: dict[str, TrustKey]) -> object:
    if mode == "inventory":
        from .apex_roster import inspect_sources

        _scope(data, {"files"})
        if not 1 <= len(data["files"]) <= 64:
            raise ValueError("source file count")
        files: list[SourceFile] = []
        total = 0
        for row in data["files"]:
            _scope(row, {"name", "path", "sha256"})
            relative = Path(row["path"])
            path = (base/relative).resolve()
            if (relative.is_absolute() or not path.is_relative_to(base.resolve())
                    or path.suffix != ".csv"):
                raise ValueError("source path scope")
            with path.open("rb") as stream:
                raw = stream.read(32_000_001)
            total += len(raw)
            if total > 96_000_000:
                raise ValueError("source aggregate size")
            files.append(SourceFile(row["name"], row["sha256"], raw))
        return inspect_sources(tuple(files))
    if mode == "admit":
        _scope(data, {"inventory", "decisions", "claim"})
        claim, key = _claim(data["claim"], keys)
        return admit_roster(_inventory(data["inventory"]),
                            tuple(Disposition(**r) for r in data["decisions"]), claim, key)
    if mode == "acquisition":
        _scope(data, {"plan", "bindings", "policy"})
        return plan_acquisition(_plan(data["plan"]),
                                tuple(InstrumentBinding(**r) for r in data["bindings"]),
                                _policy(data["policy"]))
    if mode == "budget":
        _scope(data, {"acquisition", "policy", "estimates", "now_ms"})
        a = dict(data["acquisition"])
        requests = tuple(Request(**dict(r, signals=tuple(r["signals"]))) for r in a.pop("requests"))
        acquisition = Acquisition(requests=requests, gaps=tuple(Gap(**r) for r in a.pop("gaps")), **a)
        return review_budget(acquisition, _policy(data["policy"]),
                             tuple(Estimate(**r) for r in data["estimates"]), data["now_ms"])
    if mode in ("train", "release"):
        common = {"seal", "seal_claim", "admission", "plan", "quotes", "windows", "frontier_policy",
                  "candidates", "lab_policy"}
        _scope(data, common if mode == "train" else common | {
            "training", "selection_claim", "release", "release_claim"})
        seal = _seal(data["seal"])
        claim, custodian = _claim(data["seal_claim"], keys)
        admission, plan = _admission(data["admission"]), _plan(data["plan"])
        tape = tuple(Quote(**r) for r in data["quotes"])
        windows = tuple(SessionWindow(**r) for r in data["windows"])
        fp = FrontierPolicy(**data["frontier_policy"])
        candidates = tuple(Candidate(**r) for r in data["candidates"])
        policy = LabPolicy(**data["lab_policy"])
        if mode == "train":
            return train_locked(seal, claim, custodian, admission, plan, tape, windows,
                                fp, candidates, policy)
        training_data = dict(data["training"])
        training = TrainingReceipt(training_sessions=tuple(training_data.pop("training_sessions")),
                                   **training_data)
        selection, researcher = _claim(data["selection_claim"], keys)
        release_data = dict(data["release"])
        release = Release(holdout=Cohort(**release_data.pop("holdout")), **release_data)
        release_claim, release_key = _claim(data["release_claim"], keys)
        if release_key != custodian:
            raise ValueError("release custodian mismatch")
        return evaluate_released(seal, claim, custodian, training, selection, researcher,
                                 release, release_claim, admission, plan, tape, windows,
                                 fp, candidates, policy)
    if mode == "paper":
        _scope(data, {"journal", "intents", "fills", "observer_claim", "rule", "rule_claim",
                      "intent_claim"})
        observer_claim, observer = _claim(data["observer_claim"], keys)
        rule_claim, reviewer = _claim(data["rule_claim"], keys)
        intent_claim, intent_key = _claim(data["intent_claim"], keys)
        if intent_key != reviewer:
            raise ValueError("intent reviewer mismatch")
        return qualify_paper(Journal(**data["journal"]), tuple(Intent(**r) for r in data["intents"]),
                             tuple(PaperFill(**r) for r in data["fills"]), observer_claim,
                             observer, AccountRule(**data["rule"]), rule_claim, intent_claim,
                             reviewer)
    if mode == "readiness":
        _scope(data, {"holdout", "paper", "policy", "holdout_claim", "paper_claim"})
        h = dict(data["holdout"])
        cells: list[LockedCell] = []
        for row in h.pop("cells"):
            item = dict(row)
            lower, upper = item.pop("clipped_lower"), item.pop("clipped_upper")
            cells.append(LockedCell(clipped_lower=ExactMean(**lower) if lower is not None else None,
                                    clipped_upper=ExactMean(**upper) if upper is not None else None,
                                    **item))
        holdout = LockedReport(cells=tuple(cells), **h)
        p = dict(data["paper"])
        paper = PaperQualification(rows=tuple(TradeAudit(**r) for r in p.pop("rows")),
                                   blockers=tuple(p.pop("blockers")), **p)
        holdout_claim, custodian = _claim(data["holdout_claim"], keys)
        paper_claim, observer = _claim(data["paper_claim"], keys)
        return assess_readiness(holdout, paper, ReadinessPolicy(**data["policy"]),
                                holdout_claim, custodian, paper_claim, observer)
    raise ValueError("mode")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("inventory", "admit", "acquisition", "budget",
                                        "train", "release", "paper", "readiness"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust", type=Path)
    parser.add_argument("--trust-sha256")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 128 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research scope")
    keys: dict[str, TrustKey] = {}
    if args.mode in ("admit", "train", "release", "paper", "readiness"):
        if args.trust is None or args.trust_sha256 is None:
            raise ValueError("separately pinned trust registry required")
        trust = _read(args.trust, args.trust_sha256, 64 << 10)
        _scope(trust, {"keys"})
        for row in trust["keys"]:
            key = TrustKey(**row)
            if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
                raise ValueError("duplicate trust key")
            keys[key.key_id] = key
    elif args.trust is not None or args.trust_sha256 is not None:
        raise ValueError("unexpected trust input")
    report = _execute(args.mode, data, args.input.parent, keys)
    payload = canonical_json(report)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(payload+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
