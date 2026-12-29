"""Portable, pinned synthetic release evidence and bounded longitudinal retention.

Integrity is not authenticity. Full semantic reproduction requires the matching
review checkout; a chain alone proves neither chronology nor improvement.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from . import hive_release_evidence_index as index
from .hive_fastlane_bundle import FIXED_NAMES, RELEASE, canonical, digest, read_report
from .hive_matched_benchmark import pin

INDEX = "hive-release-evidence-index.json"
NAMES = frozenset((*FIXED_NAMES, RELEASE, index.BUNDLE, index.MATCHED, index.BENCHMARK,
                   index.RELIABILITY, index.LIFECYCLE, index.CROSS_ORDER, index.WITNESS,
                   index.PORTFOLIO))
MAX_CAPSULE_BYTES = 8 * 1024 * 1024
MAX_HISTORY = 256
GENESIS = "0" * 64
CAPSULE = "hive-release-capsule-v1"
HISTORY = "hive-release-history-v1"


def _hex(value: object) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(
        c not in "0123456789abcdef" for c in value
    ):
        raise ValueError("invalid SHA-256 pin")
    return value


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
        raise ValueError("expected object")
    return cast(dict[str, object], value)


def _index(reports: dict[str, object], revision: str, expected: str) -> dict[str, object]:
    """Check the exact named roster and all nested digests; no semantic claim."""
    pin(revision)
    _hex(expected)
    if set(reports) != NAMES | {INDEX}:
        raise ValueError("incomplete or unexpected report roster")
    report = _object(reports[INDEX])
    body = {k: v for k, v in report.items() if k != "index_sha256"}
    if report.get("index_sha256") != expected or digest(body) != expected:
        raise ValueError("release index pin mismatch")
    if (report.get("schema") != "hive-release-evidence-index-v2"
            or report.get("revision_claim") != revision
            or report.get("result") != "COMPLETE_SYNTHETIC_REVIEW"
            or report.get("authority") != "SYNTHETIC_REVIEW_ONLY"
            or report.get("external_readiness") != "NOT_TESTED"
            or type(report.get("report_count")) is not int
            or report["report_count"] != len(NAMES)
            or report.get("private_regression_archive") != {"status": "NOT_SUPPLIED"}
            or any(report.get(k) is not False for k in (
                "authorizes_orders", "authorizes_deployment", "authorizes_model_promotion",
                "measurement_origin_verified", "source_revision_authenticated",
            ))):
        raise ValueError("unsupported, private or authority-bearing index")
    fingerprints = _object(report.get("report_sha256"))
    if set(fingerprints) != NAMES:
        raise ValueError("unexpected index roster")
    for name in NAMES:
        if digest(_object(reports[name])) != _hex(fingerprints[name]):
            raise ValueError("report pin mismatch")
    return report


def seal(directory: Path, revision: str, expected_index: str) -> dict[str, object]:
    """Package only the 13 public synthetic reports and their release index."""
    reports: dict[str, object] = {name: read_report(directory / name)
                                  for name in sorted(NAMES | {INDEX})}
    _index(reports, revision, expected_index)
    result: dict[str, object] = {
        "schema": CAPSULE, "authority": "SYNTHETIC_REVIEW_ONLY",
        "revision_claim": revision, "index_sha256": expected_index,
        "reports": reports, "authorizes_orders": False,
    }
    if len(canonical(result)) >= MAX_CAPSULE_BYTES:
        raise ValueError("capsule too large")
    return result


def inspect(capsule: dict[str, object], expected: str) -> dict[str, object]:
    """Integrity review against an externally retained capsule pin."""
    _hex(expected)
    encoded = canonical(capsule)
    if len(encoded) >= MAX_CAPSULE_BYTES or digest(capsule) != expected:
        raise ValueError("capsule size or pin mismatch")
    revision = capsule.get("revision_claim")
    if (set(capsule) != {"schema", "authority", "revision_claim", "index_sha256",
                         "reports", "authorizes_orders"}
            or capsule["schema"] != CAPSULE
            or capsule["authority"] != "SYNTHETIC_REVIEW_ONLY"
            or capsule["authorizes_orders"] is not False
            or not isinstance(revision, str)):
        raise ValueError("invalid capsule")
    report = _index(_object(capsule["reports"]), revision, _hex(capsule["index_sha256"]))
    return {
        "capsule_sha256": expected, "revision_claim": revision,
        "index_sha256": report["index_sha256"], "report_count": report["report_count"],
        "integrity_verified": True, "semantic_replay_verified": False,
        "source_revision_authenticated": False, "authorizes_orders": False,
    }


def replay(capsule: dict[str, object], expected: str) -> dict[str, object]:
    """Rebuild the index from capsule contents using this checkout's reviewer."""
    receipt = inspect(capsule, expected)
    reports = _object(capsule["reports"])
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for name in sorted(NAMES):
            (directory / name).write_bytes(canonical(reports[name]))
        reproduced = index.build(directory, cast(str, receipt["revision_claim"]))
    if canonical(reproduced) != canonical(reports[INDEX]):
        raise ValueError("capsule semantic reproduction differs")
    return {**receipt, "semantic_replay_verified": True}


def empty_history() -> dict[str, object]:
    return {"schema": HISTORY, "entries": [], "head": GENESIS}


def _entries(history: dict[str, object], expected: str) -> list[dict[str, object]]:
    _hex(expected)
    raw_entries = history.get("entries")
    if (set(history) != {"schema", "entries", "head"} or history["schema"] != HISTORY
            or history["head"] != expected or not isinstance(raw_entries, list)
            or len(raw_entries) > MAX_HISTORY):
        raise ValueError("invalid or unpinned history")
    entries = [_object(v) for v in raw_entries]
    parent = GENESIS
    seen: set[str] = set()
    for seq, entry in enumerate(entries, 1):
        revision = entry.get("revision_claim")
        if (set(entry) != {"sequence", "parent", "capsule_sha256", "revision_claim",
                           "index_sha256", "link_sha256"}
                or type(entry["sequence"]) is not int or entry["sequence"] != seq
                or entry["parent"] != parent or not isinstance(revision, str)):
            raise ValueError("invalid history link")
        pin(revision)
        key = _hex(entry["capsule_sha256"])
        _hex(entry["index_sha256"])
        if key in seen:
            raise ValueError("duplicate capsule")
        seen.add(key)
        parent = digest({k: v for k, v in entry.items() if k != "link_sha256"})
        if entry["link_sha256"] != parent:
            raise ValueError("history link mismatch")
    if parent != expected:
        raise ValueError("history head mismatch")
    return entries


def append(history: dict[str, object], expected_head: str,
           capsule: dict[str, object], expected_capsule: str) -> dict[str, object]:
    """Return a new history, without modifying the input; operator retains the new head."""
    prior = _entries(history, expected_head)
    receipt = inspect(capsule, expected_capsule)
    if len(prior) == MAX_HISTORY or any(e["capsule_sha256"] == expected_capsule for e in prior):
        raise ValueError("history full or capsule already retained")
    body = {
        "sequence": len(prior) + 1, "parent": expected_head, "capsule_sha256": expected_capsule,
        "revision_claim": receipt["revision_claim"], "index_sha256": receipt["index_sha256"],
    }
    head = digest(body)
    return {"schema": HISTORY, "entries": [*prior, {**body, "link_sha256": head}], "head": head}


def audit_history(history: dict[str, object], expected_head: str,
                  directory: Path) -> dict[str, object]:
    """Require every retained capsule by content-derived filename, refusing omissions."""
    entries = _entries(history, expected_head)
    dispositions: list[dict[str, object]] = []
    for entry in entries:
        expected = _hex(entry["capsule_sha256"])
        capsule = read_report(directory / (expected + ".json"))
        receipt = inspect(capsule, expected)
        if (receipt["revision_claim"] != entry["revision_claim"]
                or receipt["index_sha256"] != entry["index_sha256"]):
            raise ValueError("history capsule binding mismatch")
        report = _object(_object(capsule["reports"])[INDEX])
        dispositions.append({
            "sequence": entry["sequence"], "revision_claim": receipt["revision_claim"],
            "index_sha256": receipt["index_sha256"],
            "benchmark_disposition": report.get("benchmark_disposition"),
        })
    return {
        "schema": "hive-release-history-audit-v1", "head": expected_head,
        "entries": len(entries), "integrity_verified": True,
        "semantic_replay_verified": False, "chronology_authenticated": False,
        "performance_improvement_verified": False, "authorizes_orders": False,
        "observations": dispositions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    s = subs.add_parser("seal")
    s.add_argument("--directory", type=Path, required=True)
    s.add_argument("--revision", required=True)
    s.add_argument("--index-pin", required=True)
    v = subs.add_parser("verify")
    v.add_argument("--capsule", type=Path, required=True)
    v.add_argument("--capsule-pin", required=True)
    subs.add_parser("empty")
    a = subs.add_parser("append")
    a.add_argument("--history", type=Path, required=True)
    a.add_argument("--head", required=True)
    a.add_argument("--capsule", type=Path, required=True)
    a.add_argument("--capsule-pin", required=True)
    h = subs.add_parser("audit")
    h.add_argument("--history", type=Path, required=True)
    h.add_argument("--head", required=True)
    h.add_argument("--directory", type=Path, required=True)
    try:
        args = parser.parse_args()
        if args.command == "seal":
            result = seal(args.directory, args.revision, args.index_pin)
        elif args.command == "verify":
            result = replay(read_report(args.capsule), args.capsule_pin)
        elif args.command == "empty":
            result = empty_history()
        elif args.command == "append":
            result = append(read_report(args.history), args.head,
                            read_report(args.capsule), args.capsule_pin)
        else:
            result = audit_history(read_report(args.history), args.head, args.directory)
        # Compact canonical encoding, including for content-addressed capsules.
        sys.stdout.buffer.write(canonical(result) + b"\n")
    except (ValueError, OSError, RecursionError, RuntimeError):
        print("RELEASE_CAPSULE_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
