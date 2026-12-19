"""Hash-pinned offline native decision reconstruction and forecast calibration."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_decision_accountability import Decision, Outcome, Protocol
from .apex_entry_verdict import Verdict
from .apex_futures_cli import _read
from .apex_native import NativePolicy, NativeRecord, Segment
from .apex_native_decision_audit import (
    Audit,
    Calibration,
    CalibrationProtocol,
    Capture,
    Forecast,
    Model,
    calibrate,
    reconstruct,
)
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .provenance import canonical_json


def _model(raw: dict[str, Any]) -> Model:
    _scope(raw, {"native", "stress_ticks"})
    return Model(NativePolicy(**raw["native"]), raw["stress_ticks"])


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            now_ms: int) -> Audit | Calibration:
    common = {"campaign", "protocol", "seal", "capture"}
    fields = {"reconstruct": {"reviewer", "observer", "model", "decisions", "outcomes"},
              "calibrate": {"forecaster", "forecasts"}}
    _scope(data, common | fields[mode])
    campaign = _campaign(data["campaign"])
    raw_capture = data["capture"]
    _scope(raw_capture, {"segments", "records", "claim"})
    capture = Capture(tuple(Segment(**s) for s in raw_capture["segments"]),
                      tuple(NativeRecord(**r) for r in raw_capture["records"]),
                      Claim(**raw_capture["claim"]))
    seal = Claim(**data["seal"])
    if mode == "calibrate":
        raw = dict(data["protocol"])
        raw["model"] = _model(raw["model"])
        if len(data["forecasts"]) > len(campaign.intents):
            raise ValueError("forecast roster bound")
        forecasts = []
        for row in data["forecasts"]:
            _scope(row, {"forecast", "claim"})
            forecasts.append((Forecast(**row["forecast"]), Claim(**row["claim"])))
        return calibrate(campaign, CalibrationProtocol(**raw), seal, keys[seal.key_id],
                         tuple(forecasts), keys[data["forecaster"]], capture,
                         keys[capture.claim.key_id], now_ms)
    if max(len(data["decisions"]), len(data["outcomes"])) > len(campaign.intents):
        raise ValueError("evidence roster bound")
    decisions = []
    for row in data["decisions"]:
        _scope(row, {"intent", "verdict", "claim"})
        raw = dict(row["verdict"])
        raw["blockers"] = tuple(raw["blockers"])
        decisions.append(Decision(row["intent"], Verdict(**raw), Claim(**row["claim"])))
    outcomes = []
    for row in data["outcomes"]:
        _scope(row, {"outcome", "claim"})
        outcomes.append((Outcome(**row["outcome"]), Claim(**row["claim"])))
    return reconstruct(campaign, Protocol(**data["protocol"]), seal, keys[seal.key_id],
                       tuple(decisions), keys[data["reviewer"]], tuple(outcomes),
                       keys[data["observer"]], _model(data["model"]), capture,
                       keys[capture.claim.key_id], now_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("reconstruct", "calibrate"))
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
    for row in trust["keys"]:
        key = TrustKey(**row)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate trust identity")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    result = execute(args.mode, data, keys, time.time_ns()//1_000_000)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
