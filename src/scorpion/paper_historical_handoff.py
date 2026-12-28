"""Reconcile the complete historical handoff against a separately retained roster."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from zipfile import BadZipFile

from .aegis_history import audit_corpus
from .paper_artifact_io import publish_private_artifact
from .paper_release_checks import object_json, read_pinned
from .provenance import canonical_json


def admit_handoff(*, manifest: Path, manifest_pin: str,
                  archive_dir: Path) -> dict[str, object]:
    roster = object_json(read_pinned(manifest, manifest_pin))
    if (
        set(roster) != {"schema", "usage", "archives"}
        or roster["schema"] != "scorpion.historical-handoff.v1"
        or roster["usage"] != "HISTORICAL_DEVELOPMENT_ONLY"
    ):
        raise ValueError("historical handoff schema")
    archives = roster["archives"]
    if not isinstance(archives, dict) or not 1 <= len(archives) <= 32:
        raise ValueError("historical handoff archive count")
    pins: set[str] = set()
    sources: list[tuple[Path, str]] = []
    for name, pin in sorted(archives.items()):
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,180}\.zip", name)
            or not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin)
            or pin in pins
        ):
            raise ValueError("historical handoff archive identity")
        pins.add(pin)
        sources.append((archive_dir / name, pin))
    blockers: list[str] = []
    found = {p.name for p in archive_dir.iterdir() if p.suffix.lower() == ".zip"}
    if found != set(archives):
        blockers.append("historical_handoff_file_roster_mismatch")
    for source, _ in sources:
        if source.is_symlink() or not source.is_file():
            blockers.append("historical_handoff_missing_or_nonregular_file:" + source.name)
    corpus = None
    if not blockers:
        try:
            corpus = audit_corpus(tuple(sources))
        except (OSError, ValueError, BadZipFile):
            blockers.append("historical_archive_audit_failed")
    return {
        "schema": "scorpion.historical-handoff-review.v1",
        "manifest_sha256": manifest_pin,
        "status": "BLOCKED" if blockers else "DEVELOPMENT_INVENTORY_REVIEW_REQUIRED",
        "expected_archives": len(archives),
        "present_archives": len(found & set(archives)),
        "missing_names": sorted(set(archives) - found),
        "unexpected_names": sorted(found - set(archives)),
        "corpus": corpus,
        "blockers": blockers,
        "usage": "HISTORICAL_DEVELOPMENT_ONLY",
        "holdout_eligible": False,
        "rights_verified": False,
        "receipt_clocks_verified": False,
        "csv_parquet_equivalence_verified": False,
        "authorizes_orders": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "archive-dir", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--manifest-pin", required=True)
    args = parser.parse_args()
    try:
        result = admit_handoff(manifest=args.manifest, manifest_pin=args.manifest_pin,
                               archive_dir=args.archive_dir)
        publish_private_artifact(args.out, canonical_json(result).encode())
    except (OSError, ValueError, TypeError, KeyError):
        print('{"status":"BLOCKED","reason":"invalid_or_missing_evidence","authorizes_orders":false}')
        return 1
    print(canonical_json(result))
    return int(result["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
