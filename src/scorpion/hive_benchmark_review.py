"""Review a complete matched-benchmark artifact, without trusting derived fields."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import cast

from .hive_fastlane_bundle import canonical, read_report
from .hive_matched_benchmark import BASELINE, EXPECTED_MATRIX_SHA256, LIMIT_NS, PAIRS, pin

FIELDS = frozenset({
    "schema", "authority", "external_readiness", "baseline_revision",
    "candidate_revision", "workload_sha256", "python", "platform", "machine",
    "logical_cpu_count", "pair_order", "sample_limit_ns", "measurements",
    "statistical_significance_verified", "result", "report_sha256",
})


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _sample_list(value: object) -> list[int]:
    if not isinstance(value, list) or len(value) != PAIRS or any(
        type(item) is not int or not 0 < item <= LIMIT_NS for item in value
    ):
        raise ValueError("invalid measured sample roster")
    return cast(list[int], value)


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return (ordered[middle - 1] + ordered[middle]) // 2


def _derived(measurements: dict[str, object]) -> dict[str, object]:
    # Separate implementation: do not call the benchmark's summarize function.
    baseline = _sample_list(measurements.get("baseline_ns"))
    candidate = _sample_list(measurements.get("candidate_ns"))
    paired = sorted(Fraction(c, b) for b, c in zip(baseline, candidate, strict=True))
    middle = len(paired) // 2
    center = (paired[middle - 1] + paired[middle]) / 2
    slower = sum(4 * c > 5 * b for b, c in zip(baseline, candidate, strict=True))
    faster = sum(5 * c < 4 * b for b, c in zip(baseline, candidate, strict=True))
    if slower >= 6:
        disposition = "CONSISTENT_SLOWDOWN_REVIEW"
    elif faster >= 6:
        disposition = "CONSISTENT_SPEEDUP_REVIEW"
    else:
        disposition = "NO_CONSISTENT_25_PERCENT_RATIO_SHIFT"
    return {
        "baseline_ns": baseline, "candidate_ns": candidate,
        "baseline_median_ns": _median(baseline), "candidate_median_ns": _median(candidate),
        "baseline_max_ns": max(baseline), "candidate_max_ns": max(candidate),
        "median_paired_candidate_over_baseline": {
            "numerator": center.numerator, "denominator": center.denominator,
        },
        "slower_than_1_25_count": slower, "faster_than_0_8_count": faster,
        "disposition": disposition,
    }


def review(
    report: dict[str, object], revision: str, *, expected_report_sha256: str | None = None,
) -> dict[str, object]:
    """Validate a report against its declared raw samples and optional external pin.

    A matching external pin establishes identity relative to that pin, not
    independently authenticated measurement or a trustworthy runner.
    """
    pin(revision)
    if set(report) != FIELDS:
        raise ValueError("unexpected benchmark schema")
    fixed = {
        "schema": "hive-matched-benchmark-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED", "baseline_revision": BASELINE,
        "candidate_revision": revision, "workload_sha256": EXPECTED_MATRIX_SHA256,
        "sample_limit_ns": LIMIT_NS,
        "pair_order": ["AB", "BA"] * (PAIRS // 2),
        "statistical_significance_verified": False, "result": "MATCHED_SYNTHETIC_WORKLOAD",
    }
    for key, value in fixed.items():
        if canonical(report[key]) != canonical(value):
            raise ValueError("benchmark scope or protocol mismatch")
    for key in ("python", "platform", "machine"):
        value = report[key]
        if not isinstance(value, str) or not 0 < len(value) <= 128 or not value.isprintable():
            raise ValueError("invalid environment label")
    cpu = report["logical_cpu_count"]
    if cpu is not None and (type(cpu) is not int or not 0 < cpu <= 65536):
        raise ValueError("invalid CPU count")
    body = {key: value for key, value in report.items() if key != "report_sha256"}
    fingerprint = digest(body)
    if report["report_sha256"] != fingerprint:
        raise ValueError("benchmark report checksum mismatch")
    if expected_report_sha256 is not None and expected_report_sha256 != fingerprint:
        raise ValueError("external benchmark pin mismatch")
    values = report["measurements"]
    if not isinstance(values, dict):
        raise ValueError("missing measurements")
    derived = _derived(cast(dict[str, object], values))
    if canonical(values) != canonical(derived):
        raise ValueError("derived timing metrics do not match raw samples")
    result = {
        "schema": "hive-benchmark-review-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED", "candidate_revision": revision,
        "benchmark_report_sha256": fingerprint,
        "integrity": "PIN_MATCHED" if expected_report_sha256 is not None else "SELF_CONSISTENT",
        "measurement_origin_verified": False, "statistical_significance_verified": False,
        "disposition": derived["disposition"], "result": "RECOMPUTED",
    }
    return {**result, "review_sha256": digest(result)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--expected-report-sha256")
    args = parser.parse_args()
    try:
        result = review(
            read_report(args.report), args.revision,
            expected_report_sha256=args.expected_report_sha256,
        )
    except (ValueError, OSError, RecursionError):
        print("BENCHMARK_REVIEW_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
