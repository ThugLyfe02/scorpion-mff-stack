"""Standalone offline CLI; inputs are private pinned normalized JSON, never raw feeds."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .apex_capture_admission import CaptureStream, Frame, admit_capture
from .apex_entry_lab import EntryPlan, entry_diagnostics
from .apex_evidence_envelope import EnvelopePolicy, evaluate_envelope
from .apex_frontier import FrontierPolicy, analyze_frontier
from .apex_futures import Contract, Plan, Quote, Signal, evaluate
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
    if envelope_policy is not None and frontier_policy is None:
        raise ValueError("envelope requires frontier policy")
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
            })
        tape = capture.quotes
    else:
        raise ValueError("tape scope")
    report = evaluate(plan, tape)
    entry_report = (entry_diagnostics(plan, tape, report, EntryPlan(**entry_gate))
                    if entry_gate is not None else None)
    frontier = (analyze_frontier(plan, tape, FrontierPolicy(**frontier_policy))
                if frontier_policy is not None else None)
    envelope = (evaluate_envelope(plan, frontier, EnvelopePolicy(**envelope_policy))
                if frontier is not None and envelope_policy is not None else None)
    return canonical_json({
        "source_plan_sha256": plan_pin, "source_tape_sha256": tape_pin, "report": report,
        "entry_report": entry_report,
        "frontier_report": frontier, "evidence_envelope": envelope,
        "capture_admission": capture,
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
