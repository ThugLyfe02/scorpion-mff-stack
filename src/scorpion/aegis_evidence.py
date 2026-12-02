"""Independently pinned immutable experiment receipts and searchable failure records.

An external retained head detects rollback. Local hashes alone are not signatures
or proof that all experiments were submitted. No execution authority.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import run_arena
from .execution_meta_labels import _bounded_bytes, _fields, _hex, _stamp, _text, _unique_json
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json

GENESIS = "0"*64


@dataclass(frozen=True, slots=True)
class ExperimentReceipt:
    previous_sha256: str
    plan_sha256: str
    tape_sha256: str
    report_sha256: str | None
    as_of: datetime
    status: str
    failure_codes: tuple[str, ...]
    authority: str = "RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def record_attempt(
    *, plan: Path, plan_pin: str, tape: Path, tape_pin: str, as_of: datetime,
    previous: str, output: Path,
) -> str:
    _hex(previous, 32)
    _hex(plan_pin, 32)
    _hex(tape_pin, 32)
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("receipt clock")
    try:
        report = run_arena(plan, plan_pin, tape, tape_pin, as_of)
        receipt = ExperimentReceipt(
            previous, plan_pin, tape_pin, report.report_sha256, as_of,
            "SIMULATION_COMPLETED",
            tuple(sorted({code for arm in report.results for code in arm.blockers})),
        )
    except (ValueError, OSError, TypeError, KeyError) as exc:
        receipt = ExperimentReceipt(
            previous, plan_pin, tape_pin, None, as_of,
            "ATTEMPT_FAILED", (type(exc).__name__,),
        )
    return publish_private_artifact(output, canonical_json(receipt).encode())


def search_attempts(
    paths: tuple[Path, ...], *, head: str, query: str,
) -> tuple[ExperimentReceipt, ...]:
    _hex(head, 32)
    if len(paths) > 10000 or len(query) > 128:
        raise ValueError("receipt search bound")
    prior = GENESIS
    results = []
    previous_time: datetime | None = None
    for path in paths:
        raw = _bounded_bytes(path, 65536)
        row = _unique_json(raw)
        _fields(row, {"previous_sha256", "plan_sha256", "tape_sha256", "report_sha256",
                      "as_of", "status", "failure_codes", "authority", "authorizes_orders",
                      "authorizes_promotion"})
        if (
            row["previous_sha256"] != prior or row["authority"] != "RESEARCH_ONLY"
            or row["authorizes_orders"] is not False or row["authorizes_promotion"] is not False
        ):
            raise ValueError("receipt lineage or authority")
        status = _text(row["status"])
        report = row["report_sha256"]
        if status == "SIMULATION_COMPLETED":
            report = _hex(report, 32).hex()
        elif status != "ATTEMPT_FAILED" or report is not None:
            raise ValueError("receipt status")
        stamp = _stamp(row["as_of"])
        if previous_time is not None and stamp < previous_time:
            raise ValueError("receipt chronology")
        previous_time = stamp
        if not isinstance(row["failure_codes"], list) or len(row["failure_codes"]) > 100:
            raise ValueError("receipt failure roster")
        receipt = ExperimentReceipt(
            prior, _hex(row["plan_sha256"], 32).hex(), _hex(row["tape_sha256"], 32).hex(),
            report if isinstance(report, str) else None, stamp, status,
            tuple(_text(v) for v in row["failure_codes"]),
        )
        if canonical_json(receipt).encode() != raw:
            raise ValueError("receipt canonical encoding")
        if query.casefold() in canonical_json(receipt).casefold():
            results.append(receipt)
        prior = hashlib.sha256(raw).hexdigest()
    if prior != head:
        raise ValueError("receipt retained head mismatch")
    return tuple(results)
