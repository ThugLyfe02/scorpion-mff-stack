"""Authenticated read-only futures preflight and explicitly supervised demo canary."""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import apex_demo_admission as admission
from . import apex_demo_history as history
from . import apex_demo_outbox as outbox
from . import apex_live_readiness as readiness
from . import apex_venue_types as venue
from .apex_attestation import Claim, TrustKey
from .apex_demo_brackets import ApprovedBracket, Bracket
from .apex_futures import Quote, integer
from .apex_futures_cli import _read
from .apex_paper_lifecycle import Audit, Checkpoint
from .apex_tradovate_transport import Client, DemoOrder, Response, TransportFailure, collect
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave32_cli import _archive
from .provenance import canonical_json


def _policy(raw: dict[str, Any]) -> venue.Policy:
    d = dict(raw)
    d["mappings"] = tuple(venue.Mapping(**m) for m in d["mappings"])
    return venue.Policy(**d)


def _probe(raw: dict[str, Any]) -> venue.Probe:
    d = dict(raw)
    d["reads"] = tuple(venue.Read(**x) for x in d["reads"])
    d["mappings"] = tuple(venue.Mapping(**x) for x in d["mappings"])
    d["positions"] = tuple(venue.Position(**x) for x in d["positions"])
    d["orders"] = tuple(venue.Order(**x) for x in d["orders"])
    return venue.Probe(**d)


def _client(p: venue.Policy, token: str | None) -> Client:
    if token is None:
        raise ValueError("authorized venue access token required via environment")
    return Client(p.environment, token)


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            clock: Callable[[], int], *, path: Path | None = None, journal: Path | None = None,
            archive: Path | None = None, halt: Path | None = None,
            token: str | None = None) -> object:
    common = {"policy", "seal"}
    prepare_fields = {"journal_audit", "probe", "probe_claim", "quote", "quote_claim",
                      "limit_ticks", "prepared_ms"}
    extra = {"probe": set(), "init": set(), "inspect": {"expected_head"},
             "recover-inspect": set(),
             "prepare": prepare_fields, "dispatch-demo": prepare_fields | {
                 "permit", "expected_head"},
             "dispatch-bracket": prepare_fields | {"permit", "expected_head", "bracket"},
             "reconcile": {"expected_head", "probe", "probe_claim"},
             "history-bridge": {"expected_head", "journal_audit", "export", "export_claim"},
             "live-readiness": {"readiness_policy", "readiness_seal", "probe", "probe_claim",
                                "paper_archive", "evidence"}}[mode]
    _scope(data, common | extra)
    p = _policy(data["policy"])
    seal = Claim(**data["seal"])
    venue.binding(p, seal, keys)
    now = integer(clock(), 1, 4_102_444_800_000)
    if not p.starts_ms <= now < p.expires_ms:
        raise ValueError("venue policy outside active window")
    if mode == "probe":
        probe = collect(p, _client(p, token), clock)
        return {"probe": probe, "entry_blockers": venue.blockers(p, probe, clock(), flat=True)}
    if mode == "live-readiness":
        if archive is None:
            raise ValueError("actual paper archive required")
        _, _, m, cs = _archive(data["paper_archive"], keys, archive, now)
        rs = Claim(**data["readiness_seal"])
        if rs.key_id != seal.key_id:
            raise ValueError("readiness custodian mismatch")
        return readiness.evaluate(readiness.Policy(**data["readiness_policy"]), rs, p,
                                  _probe(data["probe"]), Claim(**data["probe_claim"]), m,
                                  tuple(c.strategy_sha256 for c in cs),
                                  tuple((readiness.Evidence(**r["evidence"]), Claim(**r["claim"]))
                                        for r in data["evidence"]), keys, now)
    if p.environment != "DEMO":
        raise ValueError("live write and demo commands on live origin denied")
    if mode in ("init", "inspect", "recover-inspect", "reconcile", "dispatch-demo",
                "history-bridge", "dispatch-bracket") and path is None:
        raise ValueError("durable demo outbox required")
    if mode == "init" and path is not None:
        outbox.initialize(path, p, seal, keys)
        return outbox.read(path, p, seal, keys, "0"*64)
    if mode in ("inspect", "recover-inspect", "reconcile") and path is not None:
        state = outbox.read(path, p, seal, keys,
                            None if mode == "recover-inspect" else data["expected_head"])
        if mode != "reconcile":
            return state
        return outbox.reconcile(p, state, _probe(data["probe"]), Claim(**data["probe_claim"]),
                                keys[p.observer_key], now)
    if mode == "history-bridge":
        if path is None or journal is None:
            raise ValueError("actual outbox and paper journal required")
        state = outbox.read(path, p, seal, keys, data["expected_head"])
        ja = data["journal_audit"]
        if (ja["approval"]["key_id"], ja["observer_key"]) != (p.reviewer_key, p.observer_key):
            raise ValueError("history account key scope")
        audit = journal_execute("audit", ja, keys, journal)
        if not isinstance(audit, Audit):
            raise ValueError("actual paper audit required")
        c = _campaign(ja["campaign"])
        history.verify_prefix(journal, c, Claim(**ja["approval"]), keys[p.reviewer_key],
                              keys[p.observer_key], state, audit)
        raw = dict(data["export"])
        raw["orders"] = tuple(history.Order(**x) for x in raw["orders"])
        raw["fills"] = tuple(history.Fill(**x) for x in raw["fills"])
        return history.evaluate(p, c, audit, state, history.Export(**raw),
                                Claim(**data["export_claim"]), keys[p.observer_key], now)
    if journal is None:
        raise ValueError("actual protected journal required")
    ja = data["journal_audit"]
    _scope(ja, {"campaign", "approval", "observer_key", "checkpoint", "checkpoint_claim"})
    c = _campaign(ja["campaign"])
    approval = Claim(**ja["approval"])
    if (approval.key_id, ja["observer_key"]) != (p.reviewer_key, p.observer_key):
        raise ValueError("venue and protected journal identity mismatch")
    r, o, md = keys[p.reviewer_key], keys[p.observer_key], keys[p.market_key]
    prepared = integer(data["prepared_ms"], 1, now)
    cp, cc = Checkpoint(**ja["checkpoint"]), Claim(**ja["checkpoint_claim"])
    probe = _probe(data["probe"])
    quote = Quote(**data["quote"])
    pc, qc = Claim(**data["probe_claim"]), Claim(**data["quote_claim"])

    def ticket(res: admission.Reservation) -> admission.Ticket:
        return admission.prepare(p, c, res, probe, pc, quote, qc, r, o, md,
                                 data["limit_ticks"], prepared)

    if mode == "prepare":
        return ticket(admission.reservation(journal, c, approval, r, o, cp, cc))
    if mode not in ("dispatch-demo", "dispatch-bracket") or path is None or halt is None:
        raise ValueError("demo dispatch requires explicit local halt path")
    if halt.exists():
        raise ValueError("operator halt is present")
    permit = Claim(**data["permit"])
    client = _client(p, token)
    # Read-only refresh first; never hold the journal lock across multiple GETs.
    fresh = collect(p, client, clock)
    with admission.locked_reservation(journal, c, approval, r, o, cp, cc) as res:
        t = ticket(res)
        bracket = None
        if mode == "dispatch-bracket":
            b = data["bracket"]
            bracket = ApprovedBracket(Bracket(**b["bracket"]), Claim(**b["claim"]))
            bracket.check_reservation(res)
        if halt.exists():
            raise ValueError("operator halt is present")

        def send(order: DemoOrder) -> Response:
            if halt.exists():
                raise TransportFailure("operator halt; no retry")
            if bracket is not None:
                return client.place_demo_bracket(order, bracket.bracket.stop_ticks,
                                                 bracket.bracket.target_ticks)
            return client.place_demo(order)

        return outbox.dispatch(path, p, seal, keys, t, permit, fresh, data["expected_head"],
                               send, clock, bracket=bracket)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "init", "inspect", "recover-inspect",
                                        "prepare", "dispatch-demo", "dispatch-bracket", "reconcile",
                                        "history-bridge",
                                        "live-readiness"))
    for name in ("input", "trust", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    for name in ("outbox", "journal", "archive", "halt"):
        parser.add_argument("--"+name, type=Path)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    authority = ("SUPERVISED_DEMO_CANARY_ONLY"
                 if args.mode in ("dispatch-demo", "dispatch-bracket") else "RESEARCH_ONLY")
    if data.pop("authority", None) != authority:
        raise ValueError("command authority")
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
    # Never accept a token in an input document, argument, report, or log.
    environment = data["policy"]["environment"]
    token_var = {"DEMO": "SCORPION_TRADOVATE_DEMO_TOKEN",
                 "LIVE_READ_ONLY": "SCORPION_TRADOVATE_LIVE_READ_TOKEN"}.get(environment)
    # Secrets are loaded only for modes that actually contact an external venue.
    token = os.environ.get(token_var) if token_var and args.mode in (
        "probe", "dispatch-demo", "dispatch-bracket") else None
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        result = execute(args.mode, data, keys, lambda: time.time_ns()//1_000_000,
                         path=args.outbox, journal=args.journal, archive=args.archive,
                         halt=args.halt, token=token)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
