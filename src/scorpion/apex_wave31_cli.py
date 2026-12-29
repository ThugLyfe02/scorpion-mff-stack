"""Protected paper-shadow enrollment, mandatory entry review and reservation."""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import apex_loss_memory as memory
from . import apex_online_drawdown as online
from .apex_attestation import Claim, TrustKey
from .apex_execution_gate import evaluate, scope
from .apex_futures import integer
from .apex_futures_cli import _read
from .apex_gate_types import PREFIX, Admission, Enrolled, Enrollment
from .apex_intraday_paper import BookMark, BrokerMark
from .apex_loss_reservation import consume_recovery
from .apex_paper_lifecycle import Audit, Checkpoint, Event, initialize
from .apex_wave5_cli import _scope
from .apex_wave9_cli import execute as journal_execute
from .apex_wave10_cli import _campaign
from .apex_wave29_cli import evaluate as recovery_review
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            archive: Path, journal: Path, clock_ms: Callable[[], int]) -> object:
    base = {"policy", "seal", "enrollment", "enrollment_claim"}
    extra = {"init": {"campaign", "approval"},
             "review": {"recovery_review", "review_ms", "event", "marks"},
             "reserve-shadow": {"recovery_review", "review_ms", "event", "marks",
                                "gate_review_claim", "gate_observer_claim",
                                "recovery_claim", "economic_claim",
                                "review_claim", "event_claim"}}[mode]
    _scope(data, base | extra)
    raw = dict(data["policy"])
    raw["campaign_sha256s"] = tuple(raw["campaign_sha256s"])
    raw["reduction_bps_by_loss"] = tuple(raw["reduction_bps_by_loss"])
    p = memory.Policy(**raw)
    seal = Claim(**data["seal"])
    e = Enrollment(**data["enrollment"])
    ec = Claim(**data["enrollment_claim"])
    if seal.key_id != ec.key_id:
        raise ValueError("gate and account custodian mismatch")
    enrolled = Enrolled(e, ec, keys[ec.key_id], keys[e.market_key_id])
    reviewer, observer = keys[p.account_reviewer], keys[p.paper_observer]
    pin = memory.binding(p, seal, keys)
    if ec.signed_ms > clock_ms():
        raise ValueError("future enrollment")
    with memory.locked_read(archive, p, seal, keys, e.archive_head_sha256) as m:
        if mode == "init":
            c = _campaign(data["campaign"])
            if clock_ms() >= c.starts_ms:
                raise ValueError("late protected enrollment")
            scope(enrolled, c, p, pin, m)
            initialize(journal, c, Claim(**data["approval"]), reviewer, observer,
                       enrollment=enrolled)
            return enrolled
        rr = data["recovery_review"]
        ja = rr["economic_review"]["paper_review"]["current"]["journal_audit"]
        c = _campaign(ja["campaign"])
        if (not c.identity.startswith(PREFIX)
                or ja["approval"]["key_id"] != reviewer.key_id
                or ja["observer_key"] != observer.key_id):
            raise ValueError("protected journal identity")
        enrolled.validate(campaign_pin=e.campaign_sha256, starts_ms=c.starts_ms,
                          reviewer=reviewer, observer=observer)
        scope(enrolled, c, p, pin, m)
        now = integer(data["review_ms"], 1, clock_ms())
        a = journal_execute("audit", ja, keys, journal)
        if not isinstance(a, Audit) or ja["checkpoint_claim"] is None:
            raise ValueError("checkpointed protected journal required")
        recovery, witness, dossier, verdict = recovery_review(rr, keys, journal, now)
        marks = data["marks"]
        _scope(marks, {"broker", "books", "broker_claim", "quote_claim"})
        report = online.evaluate(c, a, enrolled, m,
                                 tuple(BrokerMark(**x) for x in marks["broker"]),
                                 tuple(BookMark(**x) for x in marks["books"]),
                                 Claim(**marks["broker_claim"]), observer,
                                 Claim(**marks["quote_claim"]), enrolled.market, now)
        event = Event(**data["event"])
        review = evaluate(enrolled, c, p, pin, m, a, recovery, report, event)
        if mode == "review":
            return review
        if review.ticket is None or review.blockers:
            raise ValueError("protected gate veto")
        admission = Admission(review.ticket, Claim(**data["gate_review_claim"]),
                              Claim(**data["gate_observer_claim"]))
        return consume_recovery(journal, c, Claim(**ja["approval"]), reviewer, observer,
                                Checkpoint(**ja["checkpoint"]), Claim(**ja["checkpoint_claim"]),
                                dossier, verdict, witness, recovery,
                                Claim(**data["recovery_claim"]), Claim(**data["economic_claim"]),
                                Claim(**data["review_claim"]), event, Claim(**data["event_claim"]),
                                clock_ms, admission=admission)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "review", "reserve-shadow"))
    for name in ("input", "trust", "out", "archive", "journal"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    authority = "SUPERVISED_PAPER_SHADOW_ONLY" if args.mode == "reserve-shadow" else "RESEARCH_ONLY"
    if data.pop("authority", None) != authority:
        raise ValueError("command authority scope")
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
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        result = execute(args.mode, data, keys, args.archive, args.journal,
                         lambda: time.time_ns()//1_000_000)
        stream.write(canonical_json(result)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
