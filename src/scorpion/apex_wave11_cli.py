"""Private Wave XI empirical evidence diagnostics; no external network or execution."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_attestation import TrustKey
from .apex_capture_atlas import atlas
from .apex_challenger import Policy as ChallengerPolicy
from .apex_challenger import evaluate as challenge_review
from .apex_delay_decisions import Decision, Policy
from .apex_delay_decisions import evaluate as delay_review
from .apex_futures_cli import _read
from .apex_native import NativePolicy, NativeRecord, Segment, admit_native
from .apex_overlap_audit import OverlapPolicy, analyze
from .apex_path_integrity import review
from .apex_redundancy import Policy as RedundancyPolicy
from .apex_redundancy import evaluate as redundancy_review
from .apex_regime_transition import Policy as TransitionPolicy
from .apex_regime_transition import evaluate as transition_review
from .apex_repair_frontier import RepairPolicy, propose
from .apex_robustness import FragilityPolicy, Stratum, evaluate
from .apex_runner_native import RunnerPolicy, Session, run_paths
from .apex_wave5_cli import _claim, _plan, _scope
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey]) -> object:
    common = {"plan", "segments", "records", "capture_claim", "native_policy", "size"}
    extras = {"atlas": {"quantity"}, "repair": {"quantity", "repair"},
              "integrity": {"policies"},
              "fragility": {"policies", "fragility", "seal", "review"},
              "overlap": {"policies", "overlap", "seal", "review"},
              "delay": {"policies", "delay", "decisions", "observation", "seal", "review"},
              "redundancy": {"policies", "redundancy", "seal", "review"},
              "challenger": {"policies", "challenger", "seal", "review"},
              "transitions": {"policies", "transition", "seal", "review"}}
    _scope(data, common | extras[mode])
    plan = _plan(data["plan"])
    capture, reviewer = _claim(data["capture_claim"], keys)
    admitted = admit_native(plan.contracts, tuple(Segment(**row) for row in data["segments"]),
                            tuple(NativeRecord(**row) for row in data["records"]), capture, reviewer)
    native = NativePolicy(**data["native_policy"])
    if mode in ("atlas", "repair"):
        coverage = atlas(plan, admitted, native, data["size"], data["quantity"])
        return (coverage if mode == "atlas" else
                propose(plan, native, coverage, RepairPolicy(**data["repair"])))
    policies = tuple(RunnerPolicy(**row) for row in data["policies"])
    report = run_paths(plan, admitted, native, policies, data["size"])
    checked = review(plan, admitted, native, policies, data["size"], report)
    if mode == "integrity":
        return checked
    seal, custodian = _claim(data["seal"], keys)
    proof, researcher = _claim(data["review"], keys)
    if mode == "transitions":
        transition_raw = dict(data["transition"])
        transition = TransitionPolicy(
            sessions=tuple(Session(**dict(s, signals=tuple(s["signals"])))
                           for s in transition_raw.pop("sessions")),
            candidates=tuple(transition_raw.pop("candidates")), **transition_raw)
        return transition_review(plan, admitted, native, report, checked, transition,
                                 seal, custodian, proof, researcher)
    if mode == "challenger":
        raw_challenge = dict(data["challenger"])
        challenge = ChallengerPolicy(
            sessions=tuple(Session(**dict(s, signals=tuple(s["signals"])))
                           for s in raw_challenge.pop("sessions")),
            candidates=tuple(raw_challenge.pop("candidates")),
            block_sizes=tuple(raw_challenge.pop("block_sizes")), **raw_challenge)
        return challenge_review(plan, report, checked, challenge, seal, custodian, proof, researcher)
    if mode == "redundancy":
        d = dict(data["redundancy"])
        redund = RedundancyPolicy(sessions=tuple(Session(**dict(s, signals=tuple(s["signals"])))
                                                for s in d.pop("sessions")),
                                  arms=tuple(d.pop("arms")), **d)
        return redundancy_review(plan, report, checked, redund, seal, custodian, proof, researcher)
    if mode == "delay":
        d = dict(data["delay"])
        policy = Policy(sessions=tuple(Session(**dict(s, signals=tuple(s["signals"])))
                                       for s in d.pop("sessions")),
                        costs_cents_per_contract=tuple(d.pop("costs_cents_per_contract")), **d)
        obs, observer = _claim(data["observation"], keys)
        return delay_review(plan, report, checked, policy,
                            tuple(Decision(**r) for r in data["decisions"]),
                            seal, custodian, obs, observer, proof, researcher)
    if mode == "overlap":
        return analyze(plan, report, checked, OverlapPolicy(**data["overlap"]),
                       seal, custodian, proof, researcher)
    raw = dict(data["fragility"])
    family = FragilityPolicy(sessions=tuple(Session(**dict(s, signals=tuple(s["signals"])))
                                            for s in raw.pop("sessions")),
                             strata=tuple(Stratum(**r) for r in raw.pop("strata")),
                             candidates=tuple(raw.pop("candidates")), **raw)
    return evaluate(plan, report, checked, family, seal, custodian, proof, researcher)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("atlas", "integrity", "fragility",
                                        "overlap", "repair", "delay", "redundancy", "challenger",
                                        "transitions"))
    for option in ("input", "trust", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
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
    result = execute(args.mode, data, keys)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
