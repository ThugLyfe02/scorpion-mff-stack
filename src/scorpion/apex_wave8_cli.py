"""Wave VIII signed evidence qualification and operator-authorized acquisition."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_acquisition import Estimate, InstrumentBinding, plan_acquisition
from .apex_attestation import TrustKey
from .apex_capacity_frontier import frontier
from .apex_cross_market import LagPolicy, measure
from .apex_crowding import CapacityPolicy, CohortArrival
from .apex_download import PurchaseApproval, acquire, sdk_historical
from .apex_futures import Contract
from .apex_futures_cli import _read
from .apex_native import NativePolicy, NativeRecord, Segment, admit_native
from .apex_native_attribution import FactorialPolicy, attribute
from .apex_native_readiness import ReadinessPolicy, review
from .apex_native_seal import (
    CandidateEvidence,
    Cell,
    Cohort,
    Config,
    Holdout,
    NativeRelease,
    NativeSeal,
    Training,
    release,
    train,
)
from .apex_paper_evidence import PaperQualification, TradeAudit
from .apex_portfolio_guard import (
    AccountLimit,
    AccountRisk,
    AccountState,
    Exposure,
    GuardPolicy,
    GuardReport,
    Shock,
    assess,
)
from .apex_runner_native import AccountPolicy, RunnerPolicy, Session, run_paths
from .apex_transfer import Rational
from .apex_wave5_cli import _admission, _claim, _plan, _policy, _scope
from .provenance import canonical_json


def _seal(raw: dict[str, Any]) -> NativeSeal:
    d = dict(raw)
    return NativeSeal(train=Cohort(**d.pop("train")), holdout=Cohort(**d.pop("holdout")),
                      train_ids=tuple(d.pop("train_ids")), holdout_ids=tuple(d.pop("holdout_ids")),
                      purged_ids=tuple(d.pop("purged_ids")), **d)


def _training(raw: dict[str, Any]) -> Training:
    d = dict(raw)
    candidates: list[CandidateEvidence] = []
    for row in d.pop("candidates"):
        v = dict(row)
        cells: list[Cell] = []
        for data in v.pop("cells"):
            c = dict(data)
            cells.append(Cell(lower=Rational(**c.pop("lower")), upper=Rational(**c.pop("upper")),
                              **c))
        candidates.append(CandidateEvidence(cells=tuple(cells), **v))
    return Training(candidates=tuple(candidates), **d)


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            purchase_root: Path | None = None) -> object:
    if mode == "download":
        _scope(data, {"plan", "bindings", "policy", "estimates", "approval", "quote_claim",
                      "approval_claim"})
        if purchase_root is None:
            raise ValueError("explicit authorized download directory required")
        policy = _policy(data["policy"])
        acquisition = plan_acquisition(_plan(data["plan"]),
                                       tuple(InstrumentBinding(**r) for r in data["bindings"]),
                                       policy)
        quote, reviewer = _claim(data["quote_claim"], keys)
        approval, custodian = _claim(data["approval_claim"], keys)
        return acquire(acquisition, policy, tuple(Estimate(**r) for r in data["estimates"]),
                       PurchaseApproval(**data["approval"]), quote, reviewer, approval, custodian,
                       sdk_historical(), purchase_root)
    if mode == "readiness":
        _scope(data, {"holdout", "paper", "risk", "policy", "holdout_claim", "paper_claim",
                      "risk_claim", "now_ms"})
        h = dict(data["holdout"])
        cells: list[Cell] = []
        for row in h.pop("cells"):
            cell = dict(row)
            cells.append(Cell(lower=Rational(**cell.pop("lower")),
                              upper=Rational(**cell.pop("upper")), **cell))
        p = dict(data["paper"])
        paper = PaperQualification(rows=tuple(TradeAudit(**r) for r in p.pop("rows")),
                                   blockers=tuple(p.pop("blockers")), **p)
        raw_risk = dict(data["risk"])
        accounts = tuple(AccountRisk(**dict(a, scenario_loss_cents=tuple(a["scenario_loss_cents"]),
                                           blockers=tuple(a["blockers"])))
                         for a in raw_risk.pop("accounts"))
        risk = GuardReport(accounts=accounts, blockers=tuple(raw_risk.pop("blockers")), **raw_risk)
        hc, custodian = _claim(data["holdout_claim"], keys)
        pc, observer = _claim(data["paper_claim"], keys)
        rc, reviewer = _claim(data["risk_claim"], keys)
        return review(Holdout(cells=tuple(cells), **h), paper, risk,
                      ReadinessPolicy(**data["policy"]), hc, custodian, pc, observer, rc,
                      reviewer, data["now_ms"])
    if mode == "portfolio":
        _scope(data, {"limits", "states", "actual", "proposed", "contracts", "shocks", "policy",
                      "rule_claim", "state_claim", "proposal_claim", "now_ms"})
        rule, reviewer = _claim(data["rule_claim"], keys)
        state, observer = _claim(data["state_claim"], keys)
        proposal, researcher = _claim(data["proposal_claim"], keys)
        return assess(tuple(AccountLimit(**r) for r in data["limits"]),
                      tuple(AccountState(**r) for r in data["states"]),
                      tuple(Exposure(**r) for r in data["actual"]),
                      tuple(Exposure(**r) for r in data["proposed"]),
                      tuple(Contract(**r) for r in data["contracts"]),
                      tuple(Shock(**r) for r in data["shocks"]), GuardPolicy(**data["policy"]),
                      rule, reviewer, state, observer, proposal, researcher, data["now_ms"])
    if mode in ("factorial", "lag", "capacity-frontier"):
        common_native = {"plan", "segments", "records", "capture_claim", "native_policy"}
        fields = {"factorial": {"policies", "size", "factorial_policy"},
                  "lag": {"lag_policy", "nq_symbol", "es_symbol"},
                  "capacity-frontier": {"cohorts", "capacity_policy", "scales",
                                        "minimum_allocation_bps"}}
        _scope(data, common_native | fields[mode])
        native_plan = _plan(data["plan"])
        native_claim, native_reviewer = _claim(data["capture_claim"], keys)
        native_capture = admit_native(
            native_plan.contracts, tuple(Segment(**r) for r in data["segments"]),
            tuple(NativeRecord(**r) for r in data["records"]), native_claim, native_reviewer)
        native_policy = NativePolicy(**data["native_policy"])
        if mode == "capacity-frontier":
            return frontier(native_plan, native_capture, native_policy,
                            tuple(CohortArrival(**r) for r in data["cohorts"]),
                            CapacityPolicy(**data["capacity_policy"]), tuple(data["scales"]),
                            data["minimum_allocation_bps"])
        if mode == "lag":
            return measure(native_plan, native_capture, native_policy,
                           LagPolicy(**data["lag_policy"]), data["nq_symbol"], data["es_symbol"])
        result = run_paths(native_plan, native_capture, native_policy,
                           tuple(RunnerPolicy(**r) for r in data["policies"]), data["size"])
        return attribute(native_plan, result, FactorialPolicy(**data["factorial_policy"]))
    common = {"seal", "seal_claim", "roster", "plan", "segments", "records", "capture_claim",
              "sessions", "config"}
    _scope(data, common if mode == "train" else common | {
        "training", "selection_claim", "release", "release_claim"})
    seal = _seal(data["seal"])
    seal_claim, custodian = _claim(data["seal_claim"], keys)
    roster, plan = _admission(data["roster"]), _plan(data["plan"])
    capture_claim, reviewer = _claim(data["capture_claim"], keys)
    capture = admit_native(plan.contracts, tuple(Segment(**r) for r in data["segments"]),
                           tuple(NativeRecord(**r) for r in data["records"]),
                           capture_claim, reviewer)
    sessions = tuple(Session(**dict(r, signals=tuple(r["signals"]))) for r in data["sessions"])
    raw = dict(data["config"])
    config = Config(native=NativePolicy(**raw.pop("native")),
                    policies=tuple(RunnerPolicy(**r) for r in raw.pop("policies")),
                    account=AccountPolicy(**raw.pop("account")), **raw)
    if mode == "train":
        return train(seal, seal_claim, custodian, roster, plan, capture, sessions, config)
    if mode != "release":
        raise ValueError("mode")
    selection, researcher = _claim(data["selection_claim"], keys)
    release_claim, release_key = _claim(data["release_claim"], keys)
    if release_key != custodian:
        raise ValueError("release custodian mismatch")
    r = dict(data["release"])
    return release(seal, seal_claim, custodian, _training(data["training"]), selection, researcher,
                   NativeRelease(holdout=Cohort(**r.pop("holdout")), **r), release_claim,
                   roster, plan, capture, sessions, config)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("download", "train", "release", "portfolio",
                                         "factorial", "lag", "capacity-frontier", "readiness"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust", type=Path, required=True)
    parser.add_argument("--trust-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--authorize-historical-download", type=Path)
    args = parser.parse_args()
    if (args.mode == "download") != (args.authorize_historical_download is not None):
        raise ValueError("explicit historical acquisition opt-in required")
    data = _read(args.input, args.input_sha256, 256 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research scope only")
    raw = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(raw, {"keys"})
    keys: dict[str, TrustKey] = {}
    for row in raw["keys"]:
        key = TrustKey(**row)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate trust key")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust key bound")
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        report = execute(args.mode, data, keys, args.authorize_historical_download)
        stream.write(canonical_json(report)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
