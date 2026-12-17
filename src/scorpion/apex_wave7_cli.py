"""Wave VII offline research and explicitly enabled metadata estimates."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .apex_acquisition import InstrumentBinding, plan_acquisition
from .apex_attestation import TrustKey
from .apex_crowding import CapacityPolicy, CohortArrival, capacity_stress
from .apex_equivalence import Exposure, MatchPolicy, PairedObservation, match_exposure
from .apex_futures import Contract
from .apex_futures_cli import _read
from .apex_native import NativePolicy, NativeRecord, Segment, admit_native
from .apex_runner_native import (
    AccountPolicy,
    RunnerPolicy,
    Session,
    account_survival,
    run_paths,
)
from .apex_vendor import MAX_CSV, normalize_csv, quote_metadata, sdk_metadata
from .apex_wave5_cli import _claim, _plan, _policy, _scope
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], directory: Path,
            keys: dict[str, TrustKey], metadata_enabled: bool = False) -> object:
    if mode == "csv":
        _scope(data, {"path", "export_sha256", "segment_id", "symbol", "publisher_id",
                      "instrument_id", "start_ns", "end_ns", "declared_count",
                      "definition_sha256"})
        d = dict(data)
        relative = Path(d.pop("path"))
        path = (directory/relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(directory.resolve()):
            raise ValueError("export path escaped input directory")
        with path.open("rb") as stream:
            raw = stream.read(MAX_CSV+1)
        return normalize_csv(raw, d.pop("export_sha256"), **d)
    if mode == "metadata":
        _scope(data, {"plan", "bindings", "policy", "max_requests"})
        if not metadata_enabled:
            raise ValueError("explicit metadata-only network opt-in required")
        policy = _policy(data["policy"])
        acquisition = plan_acquisition(_plan(data["plan"]),
                                       tuple(InstrumentBinding(**r) for r in data["bindings"]),
                                       policy)
        return quote_metadata(acquisition, policy, sdk_metadata(), data["max_requests"])
    if mode == "equivalence":
        _scope(data, {"exposure", "contract", "observations", "policy"})
        return match_exposure(Exposure(**data["exposure"]), Contract(**data["contract"]),
                              tuple(PairedObservation(**r) for r in data["observations"]),
                              MatchPolicy(**data["policy"]))
    if mode == "capacity":
        _scope(data, {"plan", "segments", "records", "claim", "native_policy", "cohorts",
                      "capacity_policy"})
        plan = _plan(data["plan"])
        claim, reviewer = _claim(data["claim"], keys)
        admission = admit_native(plan.contracts, tuple(Segment(**r) for r in data["segments"]),
                                 tuple(NativeRecord(**r) for r in data["records"]),
                                 claim, reviewer)
        return capacity_stress(plan, admission, NativePolicy(**data["native_policy"]),
                               tuple(CohortArrival(**r) for r in data["cohorts"]),
                               CapacityPolicy(**data["capacity_policy"]))
    common = {"plan", "segments", "records", "claim", "native_policy", "policies", "size"}
    _scope(data, common if mode == "runners" else common | {"sessions", "account_policy",
                                                           "arm", "delay", "stress"})
    if mode not in ("runners", "account"):
        raise ValueError("mode")
    plan = _plan(data["plan"])
    claim, reviewer = _claim(data["claim"], keys)
    admission = admit_native(plan.contracts, tuple(Segment(**r) for r in data["segments"]),
                             tuple(NativeRecord(**r) for r in data["records"]), claim, reviewer)
    report = run_paths(plan, admission, NativePolicy(**data["native_policy"]),
                       tuple(RunnerPolicy(**r) for r in data["policies"]), data["size"])
    if mode == "runners":
        return report
    return account_survival(report, tuple(Session(**dict(r, signals=tuple(r["signals"])))
                                          for r in data["sessions"]),
                            AccountPolicy(**data["account_policy"]), data["arm"],
                            data["delay"], data["stress"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("csv", "metadata", "equivalence", "runners", "account",
                                         "capacity"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--trust", type=Path)
    parser.add_argument("--trust-sha256")
    parser.add_argument("--allow-metadata-network", action="store_true")
    args = parser.parse_args()
    if args.allow_metadata_network != (args.mode == "metadata"):
        raise ValueError("metadata network flag must match mode")
    data = _read(args.input, args.input_sha256, 256 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research only")
    keys: dict[str, TrustKey] = {}
    if args.mode in ("runners", "account", "capacity"):
        if args.trust is None or args.trust_sha256 is None:
            raise ValueError("pinned trust required")
        trust = _read(args.trust, args.trust_sha256, 64 << 10)
        _scope(trust, {"keys"})
        for row in trust["keys"]:
            key = TrustKey(**row)
            if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
                raise ValueError("duplicate key")
            keys[key.key_id] = key
        if not 1 <= len(keys) <= 64:
            raise ValueError("trust registry bound")
    elif args.trust is not None or args.trust_sha256 is not None:
        raise ValueError("unexpected trust registry")
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        report = execute(args.mode, data, args.input.parent, keys, args.allow_metadata_network)
        stream.write(canonical_json(report)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
