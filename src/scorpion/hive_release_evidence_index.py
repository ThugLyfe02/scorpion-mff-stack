"""Consolidate and independently replay the complete HIVE review evidence roster."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import cast

from . import hive_benchmark_review as benchmark
from . import hive_cross_order_modelcheck as cross_order
from . import hive_lifecycle_modelcheck as lifecycle
from . import hive_portfolio_conservation as portfolio
from . import hive_reliability_review as reliability
from . import hive_witness_archive as witness
from .hive_fastlane_bundle import canonical, digest, read_report, verify
from .hive_matched_benchmark import pin

BUNDLE = "hive-bundle.json"
MATCHED = "hive-matched-benchmark.json"
BENCHMARK = "hive-benchmark-review.json"
RELIABILITY = "hive-reliability-review.json"
LIFECYCLE = "hive-lifecycle-modelcheck.json"
CROSS_ORDER = "hive-cross-order-modelcheck.json"
WITNESS = "hive-witness-archive-review.json"
PORTFOLIO = "hive-portfolio-conservation.json"


def _same(actual: dict[str, object], expected: dict[str, object], name: str) -> str:
    if canonical(actual) != canonical(expected):
        raise ValueError(f"evidence reproduction differs: {name}")
    return digest(actual)


def build(
    directory: Path, revision: str, *, archive: Path | None = None,
    archive_head: str | None = None,
) -> dict[str, object]:
    """All reports are mandatory. Optional private archive is independently replayed.

    CI can establish a synthetic review result without the private archive;
    absence is explicit and never interpreted as the absence of failures.
    A supplied private archive must be nonempty, pinned and regression-free;
    this does not certify the historical declarations or any market results.
    """
    pin(revision)
    if (archive is None) != (archive_head is None):
        raise ValueError("archive and independently retained head must be supplied together")
    # Reproduce the existing five-report bundle, including its revision and
    # absolute budget checks. Use its hashes rather than reading those files twice.
    fresh_bundle = verify(directory, revision)
    hashes = dict(cast(dict[str, str], fresh_bundle["report_sha256"]))
    hashes[BUNDLE] = _same(read_report(directory / BUNDLE), fresh_bundle, BUNDLE)

    matched = read_report(directory / MATCHED)
    fresh_benchmark = benchmark.review(matched, revision)
    hashes[MATCHED] = digest(matched)
    hashes[BENCHMARK] = _same(read_report(directory / BENCHMARK), fresh_benchmark, BENCHMARK)

    single = lifecycle.run()
    cross = cross_order.run()
    if single["failed"] != 0 or cross["failed"] != 0:
        raise ValueError("fresh lifecycle qualification failed")
    hashes[LIFECYCLE] = _same(read_report(directory / LIFECYCLE), single, LIFECYCLE)
    hashes[CROSS_ORDER] = _same(read_report(directory / CROSS_ORDER), cross, CROSS_ORDER)
    hashes[RELIABILITY] = _same(
        read_report(directory / RELIABILITY), reliability.synthetic_review(), RELIABILITY,
    )
    fresh_witness = witness.synthetic_rehearsal()
    review = cast(dict[str, object], fresh_witness["review"])
    if review["entries"] != 1 or review["reproduced_failures"] != 0:
        raise ValueError("synthetic witness qualification failed")
    hashes[WITNESS] = _same(read_report(directory / WITNESS), fresh_witness, WITNESS)

    fresh_portfolio = portfolio.synthetic_review()
    if fresh_portfolio["failed"] != 0:
        raise ValueError("fresh portfolio conservation failed")
    hashes[PORTFOLIO] = _same(read_report(directory / PORTFOLIO), fresh_portfolio, PORTFOLIO)

    archived: dict[str, object] = {"status": "NOT_SUPPLIED"}
    if archive is not None and archive_head is not None:
        result = witness.qualify(archive, archive_head)
        if result["entries"] == 0 or result["reproduced_failures"] != 0:
            raise ValueError("private witness archive empty or regression reproduced")
        archived = {
            "status": "DECLARED_CASES_REQUALIFIED",
            "head": archive_head, "entries": result["entries"],
            "review_sha256": result["report_sha256"],
            "historical_failure_verified": False,
        }
    body = {
        "schema": "hive-release-evidence-index-v2",
        "authority": "SYNTHETIC_REVIEW_ONLY", "external_readiness": "NOT_TESTED",
        "revision_claim": revision,
        "result": "COMPLETE_SYNTHETIC_REVIEW",
        "report_count": len(hashes), "report_sha256": hashes,
        "single_order_cases": single["total"], "cross_order_cases": cross["total"],
        "portfolio_valid_interleavings": fresh_portfolio["valid_interleavings"],
        "portfolio_snapshot_mutations": fresh_portfolio["snapshot_mutations"],
        "benchmark_disposition": fresh_benchmark["disposition"],
        "measurement_origin_verified": False,
        "private_regression_archive": archived,
        "authorizes_orders": False, "authorizes_deployment": False,
        "authorizes_model_promotion": False, "source_revision_authenticated": False,
    }
    return {**body, "index_sha256": digest(body)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--archive-head")
    args = parser.parse_args()
    try:
        report = build(
            args.directory, args.revision, archive=args.archive, archive_head=args.archive_head,
        )
    except (ValueError, OSError, sqlite3.Error, RecursionError, RuntimeError):
        print("RELEASE_EVIDENCE_INDEX_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
