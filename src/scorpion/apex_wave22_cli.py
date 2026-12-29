"""Private multi-capture research challenge, with pinned local inputs."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_futures_cli import _read
from .apex_native import NativeRecord, Segment
from .apex_native_decision_audit import CalibrationProtocol, Capture, Forecast
from .apex_replication_audit import ChallengeProtocol, Report, challenge
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .apex_wave21_cli import _model
from .provenance import canonical_json


def _capture(raw: dict[str, Any]) -> Capture:
    _scope(raw, {"segments", "records", "claim"})
    return Capture(tuple(Segment(**s) for s in raw["segments"]),
                   tuple(NativeRecord(**r) for r in raw["records"]),
                   Claim(**raw["claim"]))


def execute(data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int) -> Report:
    _scope(data, {"campaign", "calibration", "calibration_seal", "challenge",
                  "challenge_seal", "forecaster", "forecasts", "primary", "secondary"})
    campaign = _campaign(data["campaign"])
    raw = dict(data["calibration"])
    raw["model"] = _model(raw["model"])
    cp = CalibrationProtocol(**raw)
    raw = dict(data["challenge"])
    raw["stress_ticks"] = tuple(raw["stress_ticks"])
    policy = ChallengeProtocol(**raw)
    seal = Claim(**data["calibration_seal"])
    cs = Claim(**data["challenge_seal"])
    if len(data["forecasts"]) > len(campaign.intents):
        raise ValueError("forecast roster bound")
    forecasts = []
    for row in data["forecasts"]:
        _scope(row, {"forecast", "claim"})
        forecasts.append((Forecast(**row["forecast"]), Claim(**row["claim"])))
    a, b = _capture(data["primary"]), _capture(data["secondary"])
    return challenge(campaign, cp, seal, policy, cs, keys[seal.key_id],
                     tuple(forecasts), keys[data["forecaster"]], a, keys[a.claim.key_id],
                     b, keys[b.claim.key_id], now_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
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
    result = execute(data, keys, time.time_ns()//1_000_000)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
