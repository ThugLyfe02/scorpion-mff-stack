"""Pinned historical opportunity tournament."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_campaign_dossier import Dossier
from .apex_entry_verdict import Qualification
from .apex_futures_cli import _read
from .apex_native import NativePolicy, NativeRecord, Segment
from .apex_native_decision_audit import Capture
from .apex_opportunity_admission import Admission, Policy, assess
from .apex_opportunity_tournament import (
    Alternative,
    Burden,
    Estimate,
    Forecast,
    Protocol,
    Report,
    Window,
    evaluate,
)
from .apex_portfolio_guard import Shock
from .apex_wave5_cli import _scope
from .apex_wave10_cli import _campaign
from .provenance import canonical_json


def _protocol(raw: dict[str, Any]) -> Protocol:
    p = dict(raw)
    p["native"] = NativePolicy(**p["native"])
    p["windows"] = tuple(Window(**dict(w, intents=tuple(w["intents"]))) for w in p["windows"])
    p["shocks"] = tuple(Shock(**s) for s in p["shocks"])
    for name in ("delays_ms", "stress_ticks", "extra_fee_cents"):
        p[name] = tuple(p[name])
    return Protocol(**p)


def execute(data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int) -> Report:
    _scope(data, {"campaign", "protocol", "seal", "qualification", "qualification_claim",
                  "forecasts", "burdens", "capture"})
    c = _campaign(data["campaign"])
    protocol = _protocol(data["protocol"])
    if max(len(data["forecasts"]), len(data["burdens"])) > len(protocol.windows):
        raise ValueError("window evidence bound")
    forecasts = []
    for row in data["forecasts"]:
        _scope(row, {"forecast", "claim"})
        f = dict(row["forecast"])
        f["estimates"] = tuple(Estimate(Alternative(**e["alternative"]),
                                        e["baseline_net_lower_cents"]) for e in f["estimates"])
        forecasts.append((Forecast(**f), Claim(**row["claim"])))
    burdens = []
    for row in data["burdens"]:
        _scope(row, {"burden", "claim"})
        b = dict(row["burden"])
        b["shock_loss_cents"] = tuple(b["shock_loss_cents"])
        burdens.append((Burden(**b), Claim(**row["claim"])))
    cap = data["capture"]
    _scope(cap, {"segments", "records", "claim"})
    capture = Capture(tuple(Segment(**s) for s in cap["segments"]),
                      tuple(NativeRecord(**r) for r in cap["records"]), Claim(**cap["claim"]))
    return evaluate(c, protocol, Claim(**data["seal"]), Qualification(**data["qualification"]),
                    Claim(**data["qualification_claim"]), tuple(forecasts), tuple(burdens),
                    capture, keys, now_ms)



def admission(data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int) -> Admission:
    _scope(data, {"tournament", "prior_campaign", "paper_dossier", "policy", "seal",
                  "research_review", "paper_review"})
    tournament = data["tournament"]
    report = execute(tournament, keys, now_ms)
    raw = dict(data["paper_dossier"])
    raw["blockers"] = tuple(raw["blockers"])
    return assess(_campaign(tournament["campaign"]), _protocol(tournament["protocol"]),
                  report, _campaign(data["prior_campaign"]), Dossier(**raw),
                  Policy(**data["policy"]), Claim(**data["seal"]),
                  Claim(**data["research_review"]), Claim(**data["paper_review"]), keys, now_ms)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("tournament", "admission"))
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
    now = time.time_ns()//1_000_000
    result = execute(data, keys, now) if args.mode == "tournament" else admission(data, keys, now)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
