"""Cross-check synthetic evidence artefacts against a fresh local reproduction."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from statistics import median
from typing import cast

from .hive_path_risk import run_synthetic as risk
from .hive_qualification import run_qualification
from .hive_release_review import manifest, performance_budget
from .hive_replay_matrix import run_matrix
from .hive_research_review import run_synthetic as research

MAX_BYTES = 8 * 1024 * 1024
FIXED_NAMES = (
    "hive-fastlane-report.json", "hive-replay-matrix.json",
    "hive-research-review.json", "hive-path-risk.json",
)
RELEASE = "hive-release-review.json"


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def read_report(path: Path) -> dict[str, object]:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("artifact size out of bounds")
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(result, dict):
        raise ValueError("expected JSON object")
    return cast(dict[str, object], result)


def normalize_release(report: dict[str, object]) -> dict[str, object]:
    """Check reported timing measurements, then remove only their nondeterministic fields."""
    body = dict(report)
    pin = body.pop("manifest_sha256", None)
    if pin != digest(body):
        raise ValueError("release manifest digest mismatch")
    raw = body.pop("matrix_runs_ns", None)
    if not isinstance(raw, list) or any(type(item) is not int for item in raw):
        raise ValueError("invalid timing measurements")
    timings = tuple(cast(list[int], raw))
    if body.pop("matrix_median_ns", None) != median(timings):
        raise ValueError("timing median mismatch")
    if body.get("matrix_limit_ns") != 5_000_000_000 or not performance_budget(
        timings, 5_000_000_000,
    ):
        raise ValueError("timing budget refused")
    return body


def verify(directory: Path, revision: str) -> dict[str, object]:
    """Require all five reports, exact semantic replay and mutually consistent revision."""
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise ValueError("expected pinned revision label")
    expected = (run_qualification(), run_matrix(), research(), risk())
    if (
        expected[0]["failed"] != 0 or expected[1]["failed"] != 0
        or expected[2]["passed"] is not True or expected[3]["passed"] is not True
    ):
        raise ValueError("fresh qualification refused")
    fingerprints: dict[str, str] = {}
    for name, result in zip(FIXED_NAMES, expected, strict=True):
        actual = read_report(directory / name)
        if canonical(actual) != canonical(result):
            raise ValueError("deterministic report mismatch")
        fingerprints[name] = digest(actual)
    actual = read_report(directory / RELEASE)
    fresh = manifest(revision)
    if fresh["result"] != "READY_FOR_REVIEW" or (
        canonical(normalize_release(actual)) != canonical(normalize_release(fresh))
    ):
        raise ValueError("release semantic replay mismatch")
    fingerprints[RELEASE] = digest(actual)
    body = {
        "schema": "hive-fastlane-bundle-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "revision_claim": revision,
        "report_sha256": fingerprints,
        "result": "REPRODUCED_SYNTHETIC",
    }
    return {**body, "bundle_sha256": digest(body)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        report = verify(args.directory, args.revision)
    except (ValueError, OSError, RecursionError, RuntimeError):
        print("FASTLANE_BUNDLE_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
