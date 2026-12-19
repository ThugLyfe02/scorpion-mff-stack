"""Offline loss accounting, randomized trial, forward challenger and rehabilitation."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from . import apex_forward_challenger as forward
from . import apex_loss_attribution as attribution
from . import apex_loss_experiment as experiment
from . import apex_loss_memory as memory
from . import apex_loss_surveillance as surveillance
from . import apex_rehabilitation as rehabilitation
from .apex_attestation import Claim, TrustKey
from .apex_futures_cli import _read
from .apex_paper_lifecycle import Audit, Campaign
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave21_cli import _model
from .apex_wave22_cli import _capture
from .apex_wave25_cli import execute as outcome_review
from .provenance import canonical_json, stable_hash


def _archive(data: dict[str, Any], keys: dict[str, TrustKey],
             archive: Path, now_ms: int) -> tuple[memory.Policy, Claim, memory.Memory,
                                                tuple[Campaign, ...]]:
    _scope(data, {"policy", "seal", "expected_head", "campaigns"})
    raw = dict(data["policy"])
    raw["campaign_sha256s"] = tuple(raw["campaign_sha256s"])
    raw["reduction_bps_by_loss"] = tuple(raw["reduction_bps_by_loss"])
    p = memory.Policy(**raw)
    seal = Claim(**data["seal"])
    m = memory.read(archive, p, seal, keys, data["expected_head"])
    cs = tuple(_campaign(c) for c in data["campaigns"])
    if (m.head_signed_ms > now_ms
            or tuple(stable_hash(c) for c in cs) != tuple(r.campaign_sha256 for r in m.records)):
        raise ValueError("actual archived campaign prefix required")
    return p, seal, m, cs


def _trial(data: dict[str, Any], keys: dict[str, TrustKey], p: memory.Policy,
           account_seal: Claim, m: memory.Memory, cs: tuple[Campaign, ...],
           now_ms: int) -> tuple[experiment.Design, experiment.Report]:
    _scope(data, {"design", "seal", "allocation", "allocation_claim"})
    raw = dict(data["design"])
    raw["pairs"] = tuple(experiment.Pair(**x) for x in raw["pairs"])
    design = experiment.Design(**raw)
    seal, ac = Claim(**data["seal"]), Claim(**data["allocation_claim"])
    if seal.key_id != account_seal.key_id:
        raise ValueError("trial account custodian")
    report = experiment.evaluate(design, seal, keys[seal.key_id],
                                 experiment.Allocation(**data["allocation"]), ac,
                                 keys[ac.key_id], m, cs, account_seal,
                                 keys[p.account_reviewer], keys[p.paper_observer], now_ms)
    return design, report


def _forward(data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int) -> forward.Report:
    _scope(data, {"policy", "seal", "bundles", "market_key"})
    raw = dict(data["policy"])
    raw["campaign_sha256s"] = tuple(raw["campaign_sha256s"])
    for name in ("baseline", "challenger"):
        x = dict(raw[name])
        x["model"] = _model(x["model"])
        raw[name] = forward.Arm(**x)
    policy = forward.Policy(**raw)
    seal = Claim(**data["seal"])
    bundles = tuple((_campaign(r["campaign"]), _capture(r["capture"])) for r in data["bundles"])
    return forward.evaluate(policy, seal, keys[seal.key_id], bundles, keys[data["market_key"]],
                            now_ms)


def _surveillance(data: dict[str, Any], keys: dict[str, TrustKey], account_seal: Claim,
                  m: memory.Memory, cs: tuple[Campaign, ...]) -> surveillance.Report:
    _scope(data, {"policy", "seal"})
    raw = dict(data["policy"])
    raw["strategy_sha256s"] = tuple(raw["strategy_sha256s"])
    seal = Claim(**data["seal"])
    if seal.key_id != account_seal.key_id:
        raise ValueError("surveillance account custodian")
    return surveillance.evaluate(surveillance.Policy(**raw), seal, keys[seal.key_id], m,
                                 tuple(c.strategy_sha256 for c in cs))


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int,
            archive: Path | None = None, journal: Path | None = None) -> object:
    if mode == "attribute":
        _scope(data, {"outcome_review", "policy", "seal"})
        if journal is None:
            raise ValueError("actual paper journal required")
        raw = data["outcome_review"]
        ja = raw["journal_audit"]
        before = journal_execute("audit", ja, keys, journal)
        outcome = outcome_review(raw, keys, journal, now_ms)
        a = journal_execute("audit", ja, keys, journal)
        if not isinstance(a, Audit) or a != before:
            raise ValueError("actual audit required")
        c = _campaign(ja["campaign"])
        seal = Claim(**data["seal"])
        if seal.key_id != Claim(**raw["policy_seal"]).key_id:
            raise ValueError("attribution custodian mismatch")
        capture = _capture(raw["capture"])
        return attribution.evaluate(c, a, outcome, attribution.Policy(**data["policy"]), seal,
                                    keys[seal.key_id], _model(raw["model"]), capture,
                                    keys[capture.claim.key_id])
    if mode == "forward":
        return _forward(data, keys, now_ms)
    if archive is None:
        raise ValueError("actual archive required")
    extra = {"trial": {"trial"}, "surveillance": {"surveillance"},
             "rehabilitate": {"trial", "forward", "surveillance", "policy", "seal"}}[mode]
    _scope(data, {"archive"} | extra)
    p, account_seal, m, cs = _archive(data["archive"], keys, archive, now_ms)
    if mode == "surveillance":
        return _surveillance(data["surveillance"], keys, account_seal, m, cs)
    design, trial = _trial(data["trial"], keys, p, account_seal, m, cs, now_ms)
    if mode == "trial":
        return trial
    f = _forward(data["forward"], keys, now_ms)
    s = _surveillance(data["surveillance"], keys, account_seal, m, cs)
    # Campaign identity alone is insufficient to exclude reuse.
    if {i.signal for c in cs for i in c.intents} & {r.signal for r in f.matches}:
        raise ValueError("forward and randomized trial share source signals")
    seal = Claim(**data["seal"])
    if seal.key_id != account_seal.key_id or seal.key_id != data["forward"]["seal"]["key_id"]:
        raise ValueError("rehabilitation custodian scope")
    return rehabilitation.evaluate(rehabilitation.Policy(**data["policy"]), seal,
                                   keys[seal.key_id], design, trial, f, s, cs[0].starts_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("attribute", "trial", "surveillance",
                                        "forward", "rehabilitate"))
    for name in ("input", "trust", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research only")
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
        result = execute(args.mode, data, keys, time.time_ns()//1_000_000,
                         archive=args.archive, journal=args.journal)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
