"""Bounded account stream and supervised demo recovery operations."""
from __future__ import annotations

import argparse
import asyncio
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import apex_demo_management as management
from . import apex_demo_outbox as outbox
from . import apex_tradovate_ws as ws
from . import apex_venue_types as venue
from .apex_attestation import Claim, TrustKey
from .apex_demo_admission import state_pin
from .apex_futures_cli import _read
from .apex_tradovate_transport import Response, TransportFailure, collect
from .apex_wave5_cli import _scope
from .apex_wave33_cli import _client, _policy, _probe
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            clock: Callable[[], int], *, path: Path | None = None,
            ledger: Path | None = None, halt: Path | None = None,
            token: str | None = None) -> object:
    common = {"policy", "seal"}
    grant_fields = {"outbox_head", "grant", "grant_claim"}
    observation = {"probe", "probe_claim"}
    fields = {
        "ws-monitor": {"user_id", "seconds"},
        "manage-init": grant_fields,
        "manage-inspect": grant_fields | {"expected_head"},
        "manage-recover-inspect": grant_fields,
        "manage-preview": grant_fields | observation,
        "manage-step": grant_fields | observation | {"expected_head"},
    }[mode]
    _scope(data, common | fields)
    p = _policy(data["policy"])
    seal = Claim(**data["seal"])
    venue.binding(p, seal, keys)
    now = clock()
    if mode == "ws-monitor":
        if not p.starts_ms <= now < p.expires_ms or token is None:
            raise ValueError("active policy and authorized read access required")
        result = asyncio.run(ws.capture(p, data["user_id"], token, data["seconds"], clock))
        probe = collect(p, _client(p, token), clock)
        return {"socket": result, "rest": probe,
                "disagreements": ws.compare(p, result, probe, clock())}
    if p.environment != "DEMO" or path is None:
        raise ValueError("actual demo outbox required")
    state = outbox.read(path, p, seal, keys, data["outbox_head"])
    raw = dict(data["grant"])
    raw["owned"] = tuple(management.Owned(**x) for x in raw["owned"])
    g = management.Grant(**raw)
    gc = Claim(**data["grant_claim"])
    reviewer, observer = keys[p.reviewer_key], keys[p.observer_key]
    management.validate(p, state, g, gc, reviewer)
    if mode == "manage-preview":
        if halt is None:
            raise ValueError("explicit halt path required")
        return management.decide(p, state, g, gc, reviewer, _probe(data["probe"]),
                                 Claim(**data["probe_claim"]), observer, now, halt=halt.exists())
    if ledger is None or ledger.resolve() == path.resolve():
        raise ValueError("distinct durable management ledger required")
    if mode == "manage-init":
        management.initialize(ledger, g)
        return management.inspect(ledger, g, "0"*64)
    if mode in ("manage-inspect", "manage-recover-inspect"):
        return management.inspect(ledger, g, data.get("expected_head"))
    if mode != "manage-step" or halt is None:
        raise ValueError("explicit recovery step and halt path required")
    probe = _probe(data["probe"])
    pc = Claim(**data["probe_claim"])
    client = _client(p, token)
    fresh = collect(p, client, clock)
    if (venue.blockers(p, fresh, clock(), flat=False)
            or state_pin(fresh) != state_pin(probe)
            or fresh.started_ms < pc.signed_ms):
        raise ValueError("fresh venue state changed after independent observation")

    def send(decision: management.Decision) -> Response:
        # Last-moment read: any drift is ambiguous conservatively and freezes the
        # durable recovery attempt, even when no POST was actually emitted.
        last = collect(p, client, clock)
        current = clock()
        if (venue.blockers(p, last, current, flat=False) or current >= g.expires_ms
                or state_pin(last) != state_pin(probe)):
            raise TransportFailure("recovery preflight changed; operator reconciliation")
        if decision.target is None:
            raise ValueError("missing recovery target")
        if decision.kind == "CANCEL":
            return client.cancel_demo(decision.target)
        if decision.kind == "LIQUIDATE":
            return client.liquidate_demo(p.account_id, decision.target)
        raise ValueError("unsupported recovery action")

    return management.dispatch(ledger, p, state, g, gc, reviewer, probe, pc, observer,
                               data["expected_head"], clock, halt.exists(), send)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("ws-monitor", "manage-init", "manage-inspect",
                                        "manage-recover-inspect", "manage-preview", "manage-step"))
    for name in ("input", "trust", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    for name in ("outbox", "ledger", "halt"):
        parser.add_argument("--"+name, type=Path)
    for name in ("input-sha256", "trust-sha256"):
        parser.add_argument("--"+name, required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    authority = ("SUPERVISED_DEMO_RECOVERY_ONLY" if args.mode == "manage-step"
                 else "RESEARCH_ONLY")
    if data.pop("authority", None) != authority:
        raise ValueError("command authority")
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
    token_var = {"DEMO": "SCORPION_TRADOVATE_DEMO_TOKEN",
                 "LIVE_READ_ONLY": "SCORPION_TRADOVATE_LIVE_READ_TOKEN"}.get(
                     data["policy"]["environment"])
    token = os.environ.get(token_var) if token_var and args.mode in (
        "ws-monitor", "manage-step") else None
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        result = execute(args.mode, data, keys, lambda: time.time_ns()//1_000_000,
                         path=args.outbox, ledger=args.ledger, halt=args.halt, token=token)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
