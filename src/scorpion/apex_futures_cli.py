"""Standalone offline CLI; inputs are private pinned normalized JSON, never raw feeds."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .apex_capture_admission import CaptureStream, Frame, admit_capture
from .apex_echo import EchoPolicy, analyze_echo
from .apex_entry_lab import EntryPlan, entry_diagnostics
from .apex_evidence_envelope import EnvelopePolicy, evaluate_envelope
from .apex_frontier import FrontierPolicy, analyze_frontier
from .apex_futures import Contract, Plan, Quote, Signal, evaluate
from .apex_gravity import GravityPolicy, analyze_gravity
from .apex_phantom import PhantomPolicy, analyze_phantom
from .apex_queue import QueuePolicy, TradeCoverage, TradePrint, analyze_queue
from .apex_revisions import Coverage, RevisionEvent, analyze_revisions
from .apex_strategy_lab import Candidate, LabPolicy, SessionWindow, analyze_lab
from .apex_titan import TitanPolicy, analyze_titan
from .apex_transfer import OptionObservation, TransferPolicy, analyze_transfer
from .provenance import canonical_json


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _read(path: Path, pin: str, bound: int) -> dict[str, Any]:
    with path.open("rb") as stream:
        raw = stream.read(bound + 1)
    if len(raw) > bound or hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("input size or SHA-256 mismatch")
    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("object required")
    return data


def _load(plan_path: Path, plan_pin: str, tape_path: Path, tape_pin: str) -> str:
    plan_data = _read(plan_path, plan_pin, 2 << 20)
    tape_data = _read(tape_path, tape_pin, 64 << 20)
    if (plan_data.pop("schema", None), plan_data.pop("authority", None)) != (
        "scorpion.apex-plan.v1", "RESEARCH_ONLY",
    ):
        raise ValueError("plan scope")
    tape_schema = tape_data.pop("schema", None)
    if tape_data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("tape scope")
    entry_gate = plan_data.pop("entry_gate", None)
    frontier_policy = plan_data.pop("frontier_policy", None)
    envelope_policy = plan_data.pop("envelope_policy", None)
    echo_policy = plan_data.pop("echo_policy", None)
    phantom_policy = plan_data.pop("phantom_policy", None)
    titan_policy = plan_data.pop("titan_policy", None)
    gravity_policy = plan_data.pop("gravity_policy", None)
    revision_data = plan_data.pop("revision_ledger", None)
    lab_data = plan_data.pop("strategy_lab", None)
    transfer_data = plan_data.pop("option_transfer", None)
    queue_data = plan_data.pop("queue_study", None)
    for obj, fields in (
        (lab_data, {"policy", "windows", "candidates"}),
        (transfer_data, {"policy", "observations"}),
        (queue_data, {"policy", "coverage", "prints"}),
    ):
        if obj is not None and (not isinstance(obj, dict) or set(obj) != fields):
            raise ValueError("wave IV input scope")
    if frontier_policy is None and any(p is not None for p in (
        envelope_policy, echo_policy, phantom_policy, titan_policy, gravity_policy,
        lab_data, transfer_data
    )):
        raise ValueError("additional diagnostics require frontier policy")
    if revision_data is not None and set(revision_data) != {"coverage", "events"}:
        raise ValueError("revision ledger scope")
    plan = Plan(
        signals=tuple(Signal(**r) for r in plan_data.pop("signals")),
        contracts=tuple(Contract(**r) for r in plan_data.pop("contracts")),
        delays_ms=tuple(plan_data.pop("delays_ms")),
        stress_ticks=tuple(plan_data.pop("stress_ticks")),
        **plan_data,
    )
    capture = None
    if tape_schema == "scorpion.apex-tape.v1" and set(tape_data) == {"quotes"}:
        tape = tuple(Quote(**r) for r in tape_data["quotes"])
    elif tape_schema == "scorpion.apex-capture.v1" and set(tape_data) == {"streams", "frames"}:
        capture = admit_capture(plan, tuple(CaptureStream(**r) for r in tape_data["streams"]),
                                tuple(Frame(**r) for r in tape_data["frames"]))
        if capture.quotes is None:
            # Return the digest-bound failure record, not a replay over cleaned quotes.
            return canonical_json({
                "source_plan_sha256": plan_pin, "source_tape_sha256": tape_pin,
                "capture_admission": capture, "report": None, "entry_report": None,
                "frontier_report": None, "evidence_envelope": None,
                "echo_report": None, "phantom_report": None, "titan_report": None,
                "revision_report": None, "gravity_report": None,
                "strategy_lab": None, "option_transfer": None, "queue_study": None,
            })
        tape = capture.quotes
    else:
        raise ValueError("tape scope")
    report = evaluate(plan, tape)
    entry_report = (entry_diagnostics(plan, tape, report, EntryPlan(**entry_gate))
                    if entry_gate is not None else None)
    fp = FrontierPolicy(**frontier_policy) if frontier_policy is not None else None
    frontier = analyze_frontier(plan, tape, fp) if fp is not None else None
    envelope = (evaluate_envelope(plan, frontier, EnvelopePolicy(**envelope_policy))
                if frontier is not None and envelope_policy is not None else None)
    echo = (analyze_echo(plan, frontier, EchoPolicy(**echo_policy))
            if frontier is not None and echo_policy is not None else None)
    phantom = None
    if fp is not None and phantom_policy is not None:
        phantom_args = dict(phantom_policy)
        offsets = tuple(phantom_args.pop("offsets_ms"))
        phantom = analyze_phantom(plan, tape, PhantomPolicy(offsets, **phantom_args), fp)
    titan = (analyze_titan(plan, tape, frontier, TitanPolicy(**titan_policy))
             if frontier is not None and titan_policy is not None else None)
    gravity = (analyze_gravity(plan, tape, frontier, GravityPolicy(**gravity_policy))
               if frontier is not None and gravity_policy is not None else None)
    revisions = (analyze_revisions(plan, tape,
                                  tuple(Coverage(**r) for r in revision_data["coverage"]),
                                  tuple(RevisionEvent(**r) for r in revision_data["events"]))
                 if revision_data is not None else None)
    lab = (analyze_lab(plan, tape, frontier, fp, report,
                       tuple(SessionWindow(**r) for r in lab_data["windows"]),
                       tuple(Candidate(**r) for r in lab_data["candidates"]),
                       LabPolicy(**lab_data["policy"]))
           if lab_data is not None and frontier is not None and fp is not None else None)
    transfer = (analyze_transfer(plan, frontier,
                                 tuple(OptionObservation(**r) for r in transfer_data["observations"]),
                                 TransferPolicy(**transfer_data["policy"]))
                if transfer_data is not None and frontier is not None else None)
    queue = (analyze_queue(plan, tape,
                           tuple(TradeCoverage(**r) for r in queue_data["coverage"]),
                           tuple(TradePrint(**r) for r in queue_data["prints"]),
                           QueuePolicy(**queue_data["policy"]))
             if queue_data is not None else None)
    return canonical_json({
        "source_plan_sha256": plan_pin, "source_tape_sha256": tape_pin, "report": report,
        "entry_report": entry_report,
        "frontier_report": frontier, "evidence_envelope": envelope,
        "capture_admission": capture, "echo_report": echo, "phantom_report": phantom,
        "titan_report": titan, "revision_report": revisions, "gravity_report": gravity,
        "strategy_lab": lab, "option_transfer": transfer, "queue_study": queue,
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("plan", "tape", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    for field in ("plan-sha256", "tape-sha256"):
        parser.add_argument("--" + field, required=True)
    args = parser.parse_args()
    payload = _load(args.plan, args.plan_sha256, args.tape, args.tape_sha256)
    # No overwrite; private output only. Partial files are not durable receipts.
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(payload + "\n")
        out.flush()
        os.fsync(out.fileno())


if __name__ == "__main__":
    main()
