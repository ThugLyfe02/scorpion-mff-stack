"""Pinned, offline research dependency and challenge audit."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import Claim, TrustKey
from .apex_dependency_intelligence import Challenge, Hypothesis, Protocol, Report, analyze
from .apex_futures_cli import _read
from .apex_wave5_cli import _scope
from .apex_wave16_cli import bundle
from .provenance import canonical_json


def execute(data: dict[str, Any], keys: dict[str, TrustKey], now_ms: int) -> Report:
    _scope(data, {"protocol", "seal", "campaigns", "challenges"})
    raw = dict(data["protocol"])
    raw["hypotheses"] = tuple(Hypothesis(**dict(h, depends=tuple(h["depends"]),
                                             experiments=tuple(h["experiments"])))
                              for h in raw["hypotheses"])
    raw["campaign_sha256s"] = tuple(raw["campaign_sha256s"])
    raw["challenger_keys"] = tuple(raw["challenger_keys"])
    policy = Protocol(**raw)
    if (len(data["campaigns"]) > len(policy.campaign_sha256s)
            or len(data["challenges"]) > len(policy.hypotheses)*len(policy.challenger_keys)):
        raise ValueError("dependency input bound")
    seal = Claim(**data["seal"])
    challenges = []
    for row in data["challenges"]:
        _scope(row, {"challenge", "claim"})
        challenges.append((Challenge(**row["challenge"]), Claim(**row["claim"])))
    return analyze(policy, seal, keys[seal.key_id], tuple(bundle(b, keys) for b in data["campaigns"]),
                   tuple(challenges), keys, now_ms)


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
