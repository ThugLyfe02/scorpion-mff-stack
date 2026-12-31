"""Operator-controlled offline campaign. No market-data network or broker imports."""
from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
import time
from pathlib import Path

from institutional.evidence import canonical
from .admission import read_capture, load_json
from .contracts import exact_keys, identifier
from .dependencies import dependency_graph
from .examiner import examine
from .registry import Registry, compile_bundle, public_health
from .risk import Position, Scenario, stress_portfolio
from .tournament import Candidate, Protocol, decay_observatory, tournament


def private_directory(path):
    p = Path(path).resolve(strict=True)
    st = p.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("campaign directory must be operator-owned mode 0700")
    if any((a / ".git").exists() for a in (p, *p.parents)):
        raise PermissionError("campaign directory must be outside Git working trees")
    return p


def private_write(path, report):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(canonical(report)+"\n")
        f.flush()
        os.fsync(f.fileno())


def scope_file(root, name):
    # filenames, never path traversal; symlink resolution must remain inside private scope
    identifier(name)
    p = root / name
    if p.is_symlink() or p.resolve().parent != root:
        raise PermissionError("file escapes campaign scope")
    return p


def execute(root, plan, key, *, now_ns=None, verify_gs=False, native_delay_ns=None, authority=None):
    root = private_directory(root)
    exact_keys(plan, {"grant", "capture", "normalized", "raw", "definitions", "protocol",
                      "candidates", "stream", "dependency_streams", "positions", "scenarios"})
    now_ns = time.time_ns() if now_ns is None else now_ns
    rows, admission = read_capture(
        normalized=scope_file(root, plan["normalized"]), raw=scope_file(root, plan["raw"]),
        definitions=scope_file(root, plan["definitions"]), grant_envelope=load_json(scope_file(root, plan["grant"])),
        capture_envelope=load_json(scope_file(root, plan["capture"])), key=key, now_ns=now_ns, native_delay_ns=native_delay_ns)
    protocol = Protocol(**plan["protocol"]).validate()
    if not admission["start_ns"] <= protocol.start_ns < protocol.end_ns <= admission["end_ns"]:
        raise ValueError("protocol outside admitted capture scope")
    candidates = tuple(Candidate(**c).validate() for c in plan["candidates"])
    stream = tuple(plan["stream"])
    streams = tuple(tuple(s) for s in plan["dependency_streams"])
    observed = {r.stream for r in rows}
    if stream not in observed or not set(streams) <= observed:
        raise ValueError("unobserved research stream")
    if (not 1 <= len(candidates) <= protocol.max_trials
            or len({c.name for c in candidates}) != len(candidates)
            or len({(c.family,c.lookback,c.threshold_bps) for c in candidates}) != len(candidates)
            or any(c.family in {"always_long", "abstain"} for c in candidates)):
        raise ValueError("invalid or duplicate registered candidates")
    # Risk twin accepts an independent, operator-supplied research portfolio;
    # does not infer a broker position from quotes.
    risk = stress_portfolio([Position(**p) for p in plan["positions"]],
                            [Scenario(**s) for s in plan["scenarios"]])
    # Registry is a private durable local authority. Holdout is consumed before scoring.
    path = root / "research-registry.sqlite"
    if path.is_symlink():
        raise PermissionError("registry symlink")
    old = os.umask(0o077)
    try:
        registry = Registry(path)
    finally:
        os.umask(old)
    if admission["dataset"] != "SYNTHETIC" and authority is None:
        raise PermissionError("historical campaigns require independently controlled enrollment authority")
    ticket = authority.reserve(admission, stream, protocol, candidates) if authority else None
    enrollment = registry.reserve(admission, stream, protocol, candidates)
    board, outcomes = tournament(rows, stream, candidates, protocol)
    grid = tuple(range(protocol.start_ns, protocol.split_ns, protocol.grid_ns))
    dependency = dependency_graph(rows, streams, grid, max_age_ns=protocol.max_age_ns) if len(streams) >= 2 else None
    # Falsification on training only; no selection or mutation from holdout.
    selected = next((c for c in candidates if c.name == board["selected"]), candidates[0])
    examination = examine(rows, stream, selected, protocol)
    decay = decay_observatory(outcomes, block=3)
    gs_check = None
    if verify_gs:
        from .gs_validation import verify_training
        gs_check = verify_training(rows, stream, protocol)
    from .frontier import counterfactual_atlas,interaction_observatory,market_panel,seal
    # Freeze all diagnostic inputs to the training partition. No reselection.
    diagnostics = seal({"atlas":counterfactual_atlas(rows,stream,selected,protocol) if board["selected"] else None,
                        "interactions":interaction_observatory(rows,stream,candidates,protocol),
                        "regime_liquidity":market_panel(rows,streams or (stream,),grid,max_age_ns=protocol.max_age_ns)
                            if grid and len(grid)*max(1,len(streams))<=100000 else None})
    bundle = compile_bundle(enrollment=enrollment, admission=admission, tournament=board,
                            dependency=dependency, risk=risk, decay=decay, examiner=examination, gs_check=gs_check, frontier=diagnostics)
    if ticket:
        from institutional.evidence import digest
        bundle["independent_enrollment_ticket"] = ticket
        bundle["receipt"] = digest({k:v for k,v in bundle.items() if k!="receipt"})
        completion = authority.complete(ticket,bundle)
        private_write(root/(enrollment+".authority.json"),completion)
    registry.complete(enrollment, bundle)
    private_write(root / (enrollment+".json"), bundle)
    return public_health(bundle)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--directory", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--key-file", required=True)
    p.add_argument("--verify-gs", action="store_true")
    p.add_argument("--native-delay-ns",type=int)
    p.add_argument("--authority-config")
    p.add_argument("--health-key-file")
    p.add_argument("--health-out")
    args = p.parse_args()
    root = private_directory(args.directory)
    k = scope_file(root, args.key_file)
    if k.stat().st_mode & 0o077:
        raise PermissionError("key file must be private")
    from .contracts import file_bytes
    key = file_bytes(k, 4096)
    if bool(args.health_key_file) != bool(args.health_out):
        raise ValueError("health key and output must be specified together")
    transport_key = None
    if args.health_key_file:
        from .health_contract import private_file, seal
        transport_key = private_file(scope_file(root,args.health_key_file),4096)
        if transport_key == key or len(transport_key)<32:
            raise PermissionError("use a separate transport credential")
        health_path = scope_file(root,args.health_out)
        if health_path.exists():
            raise FileExistsError("health output already exists")
    # Output is limited to aggregate research health. Detailed bundle stays on disk.
    authority=None
    if args.authority_config:
        from .custody import client_from_config
        authority=client_from_config(root,load_json(scope_file(root,args.authority_config)))
    health = execute(root, load_json(scope_file(root, args.plan)), key, verify_gs=args.verify_gs,
                     native_delay_ns=args.native_delay_ns,authority=authority)
    if transport_key is not None:
        private_write(health_path,seal(health,transport_key,time.time_ns()))
    print(json.dumps(health, indent=2))


if __name__ == "__main__":
    main()
