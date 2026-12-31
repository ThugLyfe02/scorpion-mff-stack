"""Replay local synthetic lifecycle evidence, using separately pinned artifacts."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import cast

from .hive_paper_audit import Action, Event, Intent, Observation, State, audit

MAX_BYTES = 16 * 1024 * 1024


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _constant(_: str) -> object:
    raise ValueError("nonfinite JSON constant")


def _decode(data: bytes, pin: str) -> object:
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("artifact size out of bounds")
    if len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
        raise ValueError("invalid expected SHA-256")
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), pin):
        raise ValueError("artifact digest mismatch")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant)


def _record(value: object, keys: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("unexpected record fields")
    return cast(dict[str, object], value)


def _rows(value: object, limit: int) -> list[object]:
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("invalid record list")
    return cast(list[object], value)


def _string(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("expected nonempty string")
    return value


def _integer(value: object) -> int:
    if type(value) is not int:
        raise ValueError("expected integer")
    return value


def review(
    transcript: bytes, transcript_sha256: str,
    snapshot: bytes, snapshot_sha256: str,
) -> dict[str, object]:
    """An independently supplied hash is an identity pin, not source authentication."""
    source = _record(_decode(transcript, transcript_sha256), {"schema", "intents", "events"})
    terminal = _record(_decode(snapshot, snapshot_sha256), {"schema", "observations"})
    if source["schema"] != "synthetic-transcript-v1" or (
        terminal["schema"] != "synthetic-snapshot-v1"
    ):
        raise ValueError("synthetic schema required")
    intents: list[Intent] = []
    for row in _rows(source["intents"], 10_000):
        fields = _record(row, {"order_id", "quantity"})
        intents.append(Intent(_string(fields["order_id"]), _integer(fields["quantity"])))
    events: list[Event] = []
    for row in _rows(source["events"], 100_000):
        fields = _record(row, {"sequence", "event_id", "order_id", "action", "quantity"})
        events.append(Event(
            _integer(fields["sequence"]), _string(fields["event_id"]),
            _string(fields["order_id"]), Action(_string(fields["action"])),
            _integer(fields["quantity"]),
        ))
    observations: list[Observation] = []
    for row in _rows(terminal["observations"], 10_000):
        fields = _record(row, {"order_id", "state", "filled"})
        observations.append(Observation(
            _string(fields["order_id"]), State(_string(fields["state"])),
            _integer(fields["filled"]),
        ))
    result = audit(tuple(intents), tuple(events), tuple(observations))
    return {
        "schema": "hive-offline-review-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "transcript_sha256": transcript_sha256,
        "snapshot_sha256": snapshot_sha256,
        "intent_count": len(intents),
        "event_count": len(events),
        "snapshot_count": len(observations),
        "audit": asdict(result),
    }


def canonical(report: dict[str, object]) -> bytes:
    return (json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("artifact size out of bounds")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", required=True, type=Path)
    parser.add_argument("--transcript-sha256", required=True)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--snapshot-sha256", required=True)
    parser.add_argument("--verify-report", type=Path)
    arguments = parser.parse_args()
    try:
        report = review(
            _read(arguments.transcript), arguments.transcript_sha256,
            _read(arguments.snapshot), arguments.snapshot_sha256,
        )
        encoded = canonical(report)
        if arguments.verify_report is not None and not hmac.compare_digest(
            encoded, _read(arguments.verify_report),
        ):
            raise ValueError("report does not reproduce")
    except (ValueError, OSError, RecursionError):
        # Avoid printing untrusted content or machine-specific paths into CI logs.
        print("OFFLINE_REVIEW_REFUSED", file=sys.stderr)
        raise SystemExit(2) from None
    sys.stdout.buffer.write(encoded)
    result = cast(dict[str, object], report["audit"])
    if result["disposition"] != "MATCHED_SYNTHETIC":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
