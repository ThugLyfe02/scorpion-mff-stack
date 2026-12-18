"""Private, hash-pinned offline Wave X research and account-review commands."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_acquisition import InstrumentBinding, plan_acquisition
from .apex_attestation import TrustKey
from .apex_disk_admission import validate
from .apex_download import DownloadReport, DownloadRow, PurchaseApproval
from .apex_execution_fingerprint import Policy as FingerprintPolicy
from .apex_execution_fingerprint import evaluate as fingerprint_review
from .apex_execution_gap import compare as execution_gap
from .apex_execution_markout import MarkoutPolicy, MarkoutReport, analyze
from .apex_futures import Contract
from .apex_futures_cli import _read
from .apex_historical_lineage import Conversion
from .apex_historical_lineage import reconcile as lineage
from .apex_intraday_paper import BookMark
from .apex_marginal_risk import attribute
from .apex_native import NativePolicy, NativeRecord, Segment, admit_native
from .apex_paper_bridge import IntegratedPaper
from .apex_paper_evidence import Intent, PaperFill
from .apex_paper_lifecycle import Audit, Campaign
from .apex_portfolio_guard import AccountLimit, AccountState, Exposure, GuardPolicy, Shock, assess
from .apex_provider_reconcile import Position, Snapshot, Working, compare
from .apex_regime_stress import RegimePolicy, Scenario, stress
from .apex_retirement import Retirement, Review, decide
from .apex_runner_native import AccountPolicy, RunnerPolicy, Session, run_paths
from .apex_surveillance import (
    Pair,
    SessionEvidence,
    SessionRoster,
    SignedSession,
    SurveillancePolicy,
    monitor,
)
from .apex_wave5_cli import _claim, _plan, _policy, _scope
from .apex_wave9_cli import execute as journal_execute
from .provenance import canonical_json


def _campaign(raw: dict[str, Any]) -> Campaign:
    d = dict(raw)
    return Campaign(contracts=tuple(Contract(**r) for r in d.pop("contracts")),
                    intents=tuple(Intent(**r) for r in d.pop("intents")), **d)


def execute(mode: str, d: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path | None = None, artifacts: Path | None = None) -> object:
    if artifacts is not None and mode != "lineage":
        raise ValueError("artifact root only used for lineage")
    if mode == "snapshot":
        _scope(d, {"journal_audit", "snapshot", "claim", "audit_claim", "now_ms", "max_age_ms"})
        if journal is None:
            raise ValueError("actual local shadow journal required")
        a = journal_execute("audit", d["journal_audit"], keys, journal)
        if not isinstance(a, Audit):
            raise ValueError("journal audit required")
        raw = dict(d["snapshot"])
        snapshot = Snapshot(positions=tuple(Position(**r) for r in raw.pop("positions")),
                            working=tuple(Working(**r) for r in raw.pop("working")),
                            fills=tuple(PaperFill(**r) for r in raw.pop("fills")), **raw)
        claim, observer = _claim(d["claim"], keys)
        audit_claim, reviewer = _claim(d["audit_claim"], keys)
        return compare(_campaign(d["journal_audit"]["campaign"]), a, snapshot, claim, observer,
                       audit_claim, reviewer, d["now_ms"], d["max_age_ms"])
    if mode == "gap":
        _scope(d, {"journal_reconcile", "plan", "segments", "records", "capture_claim",
                   "native_policy", "policies", "size", "arm", "delay", "stress_ticks",
                   "model_claim", "paper_claim"})
        if journal is None:
            raise ValueError("actual local shadow journal required")
        paper = journal_execute("reconcile", d["journal_reconcile"], keys, journal)
        if not isinstance(paper, IntegratedPaper):
            raise ValueError("integrated paper evidence required")
        plan = _plan(d["plan"])
        cc, data_reviewer = _claim(d["capture_claim"], keys)
        admission = admit_native(plan.contracts, tuple(Segment(**r) for r in d["segments"]),
                                 tuple(NativeRecord(**r) for r in d["records"]), cc, data_reviewer)
        report = run_paths(plan, admission, NativePolicy(**d["native_policy"]),
                           tuple(RunnerPolicy(**r) for r in d["policies"]), d["size"])
        model_proof, model_researcher = _claim(d["model_claim"], keys)
        pc, observer = _claim(d["paper_claim"], keys)
        return execution_gap(_campaign(d["journal_reconcile"]["campaign"]), paper, plan, report,
                             d["arm"], d["delay"], d["stress_ticks"], model_proof, model_researcher,
                             pc, observer)
    if journal is not None:
        raise ValueError("journal only used for snapshot or gap")
    if mode == "fingerprint":
        _scope(d, {"markout", "policy", "seal", "review"})
        source = d["markout"]
        markout_result = execute("markout", source, keys)
        if not isinstance(markout_result, MarkoutReport):
            raise ValueError("recomputed markout required")
        seal, custodian = _claim(d["seal"], keys)
        proof, researcher = _claim(d["review"], keys)
        fc, _ = _claim(source["fill_claim"], keys)
        qc, _ = _claim(source["quote_claim"], keys)
        if proof.signed_ms < max(fc.signed_ms, qc.signed_ms):
            raise ValueError("fingerprint review precedes source evidence")
        p = dict(d["policy"])
        fingerprint_policy = FingerprintPolicy(
            latency_boundaries_ms=tuple(p.pop("latency_boundaries_ms")),
                                   **p)
        return fingerprint_review(_campaign(source["campaign"]),
                                  tuple(PaperFill(**r) for r in source["fills"]),
                                  markout_result, fingerprint_policy, seal, custodian,
                                  proof, researcher)
    if mode == "markout":
        _scope(d, {"campaign", "fills", "books", "policy", "fill_claim", "quote_claim"})
        fc, observer = _claim(d["fill_claim"], keys)
        qc, reviewer = _claim(d["quote_claim"], keys)
        p = dict(d["policy"])
        policy = MarkoutPolicy(horizons_ms=tuple(p.pop("horizons_ms")), **p)
        return analyze(_campaign(d["campaign"]), tuple(PaperFill(**r) for r in d["fills"]),
                       tuple(BookMark(**r) for r in d["books"]), policy, fc, observer,
                       qc, reviewer)
    if mode in ("regimes", "lineage"):
        common = {"plan", "segments", "records", "capture_claim"}
        fields = ({"native_policy", "policies", "size", "regime", "seal", "review"}
                  if mode == "regimes" else {"bindings", "acquisition_policy", "approval",
                  "download", "conversions", "receipt_claim", "lineage_claim"})
        _scope(d, common | fields)
        plan = _plan(d["plan"])
        cc, data_reviewer = _claim(d["capture_claim"], keys)
        admission = admit_native(plan.contracts, tuple(Segment(**r) for r in d["segments"]),
                                 tuple(NativeRecord(**r) for r in d["records"]), cc, data_reviewer)
        if mode == "lineage":
            acquisition = plan_acquisition(plan,
                                           tuple(InstrumentBinding(**r) for r in d["bindings"]),
                                           _policy(d["acquisition_policy"]))
            raw = dict(d["download"])
            download = DownloadReport(rows=tuple(DownloadRow(**r) for r in raw.pop("rows")), **raw)
            receipt, custodian = _claim(d["receipt_claim"], keys)
            lc, reviewer = _claim(d["lineage_claim"], keys)
            approval = PurchaseApproval(**d["approval"])
            conversions = tuple(Conversion(**r) for r in d["conversions"])
            result = lineage(acquisition, approval, download, admission, conversions,
                             receipt, custodian, lc, reviewer)
            if artifacts is not None:
                return validate(artifacts, result, approval, download, admission, conversions,
                                tuple(NativeRecord(**r) for r in d["records"]))
            return result
        report = run_paths(plan, admission, NativePolicy(**d["native_policy"]),
                           tuple(RunnerPolicy(**r) for r in d["policies"]), d["size"])
        v = dict(d["regime"])
        policy2 = RegimePolicy(sessions=tuple(Session(**dict(s, signals=tuple(s["signals"])))
                                             for s in v.pop("sessions")),
                               arms=tuple(v.pop("arms")), account=AccountPolicy(**v.pop("account")),
                               scenarios=tuple(Scenario(**dict(s, session_order=tuple(
                                   s["session_order"]))) for s in v.pop("scenarios")), **v)
        seal, custodian = _claim(d["seal"], keys)
        rc, researcher = _claim(d["review"], keys)
        return stress(report, policy2, seal, custodian, rc, researcher)
    if mode == "marginal":
        _scope(d, {"limits", "states", "actual", "proposed", "contracts", "shocks", "policy",
                   "rule_claim", "state_claim", "proposal_claim", "now_ms", "claim",
                   "guard_claim"})
        limits = tuple(AccountLimit(**r) for r in d["limits"])
        states = tuple(AccountState(**r) for r in d["states"])
        actual = tuple(Exposure(**r) for r in d["actual"])
        proposed = tuple(Exposure(**r) for r in d["proposed"])
        shocks = tuple(Shock(**r) for r in d["shocks"])
        gp = GuardPolicy(**d["policy"])
        rule, reviewer = _claim(d["rule_claim"], keys)
        state, observer = _claim(d["state_claim"], keys)
        proposal, researcher = _claim(d["proposal_claim"], keys)
        guard = assess(limits, states, actual, proposed,
                       tuple(Contract(**r) for r in d["contracts"]), shocks, gp, rule, reviewer,
                       state, observer, proposal, researcher, d["now_ms"])
        claim, rk = _claim(d["claim"], keys)
        gc, ak = _claim(d["guard_claim"], keys)
        if rk != researcher or ak != reviewer:
            raise ValueError("guard reviewers must match")
        return attribute(guard, limits, states, actual, proposed, shocks, gp, claim, rk, gc, ak)
    if mode == "retirement":
        _scope(d, {"roster", "policy", "seal", "sessions", "observer_key", "now_ms",
                   "review", "prior", "monitoring_claim", "decision_claim"})
        sp = SurveillancePolicy(**d["policy"])
        roster = tuple(SessionRoster(**dict(r, signal_ids=tuple(r["signal_ids"])))
                       for r in d["roster"])
        seal, custodian = _claim(d["seal"], keys)
        observer = keys[d["observer_key"]]
        entries = []
        for row in d["sessions"]:
            ev = dict(row["evidence"])
            evidence = SessionEvidence(pairs=tuple(Pair(**p) for p in ev.pop("pairs")), **ev)
            sc, signer = _claim(row["claim"], keys)
            if signer != observer:
                raise ValueError("session observer mismatch")
            entries.append(SignedSession(evidence, sc))
        m = monitor(roster, sp, seal, custodian, tuple(entries), observer, d["now_ms"])
        review = Review(**d["review"])
        if review.strategy_sha256 != sp.strategy_sha256:
            raise ValueError("strategy binding")
        mc, ok = _claim(d["monitoring_claim"], keys)
        dc, reviewer = _claim(d["decision_claim"], keys)
        if ok != observer:
            raise ValueError("retirement observer mismatch")
        return decide(review, m, Retirement(**d["prior"]) if d["prior"] else None,
                      mc, ok, dc, reviewer)
    raise ValueError("unknown Wave X mode")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "markout", "regimes", "lineage",
                                         "marginal", "retirement", "gap", "fingerprint"))
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--artifacts", type=Path)
    for option in ("input", "trust", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research only")
    raw = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(raw, {"keys"})
    keys: dict[str, TrustKey] = {}
    for row in raw["keys"]:
        k = TrustKey(**row)
        if k.key_id in keys or any(v.public_hex == k.public_hex for v in keys.values()):
            raise ValueError("duplicate trust key")
        keys[k.key_id] = k
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    result = execute(args.mode, data, keys, args.journal, args.artifacts)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(canonical_json(result)+"\n")
        out.flush()
        os.fsync(out.fileno())


if __name__ == "__main__":
    main()
