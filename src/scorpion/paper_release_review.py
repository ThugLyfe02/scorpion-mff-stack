"""Join signed preflight, pinned CI responses, host rehearsal and opening checkpoint.

Review only; the existing independent operator activation remains mandatory.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .execution_meta_labels import _stamp
from .paper_artifact_io import publish_private_artifact
from .paper_campaign_stage import verify_stage
from .paper_checkpoint_witness import verify_receipt
from .paper_release_checks import (
    ci_blockers,
    contention_blockers,
    historical_blockers,
    object_json,
    read_pinned,
)
from .paper_venue import load_paper_risk_policy
from .paper_worker import load_worker_authorization
from .provenance import canonical_json


def review_release(
    *, trust: Path, trust_pin: str, receipt: Path, receipt_pin: str,
    artifacts: Path, revision: str, opening_head: str, checkpoint_key: bytes,
    ci_run: Path, ci_run_pin: str, ci_jobs: Path, ci_jobs_pin: str,
    benchmark: Path, now: datetime,
) -> dict[str, object]:
    stage = verify_stage(
        trust=trust, trust_pin=trust_pin, receipt=receipt, receipt_pin=receipt_pin,
        artifacts=artifacts, expected_revision=revision, expected_opening_head=opening_head,
        now=now,
    )
    envelope = object_json(read_pinned(receipt, receipt_pin, 16384))
    pins = envelope["payload"]["artifacts"]
    risk = load_paper_risk_policy(artifacts / "risk.json", pins["risk.json"])
    worker = load_worker_authorization(artifacts / "worker.json", pins["worker.json"])
    blockers: list[str] = []
    if (
        worker.risk_pin != pins["risk.json"] or worker.opening_head != opening_head
        or set(dict(worker.exit_limits)) != set(dict(risk.symbols_and_groups))
    ):
        blockers.append("worker_policy_scope")
    checkpoint = verify_receipt(
        read_pinned(artifacts / "opening-checkpoint.json", pins["opening-checkpoint.json"]),
        public_key=checkpoint_key, policy=risk,
    )
    if (
        checkpoint.head != opening_head or checkpoint.sequence != 1
        or checkpoint.accepted_at > stage.witnessed_at
    ):
        blockers.append("opening_checkpoint_scope")
    host = object_json(read_pinned(artifacts / "host.json", pins["host.json"]))
    if (
        host.get("schema") != "scorpion.paper-host-rehearsal.v1"
        or host.get("revision") != revision or host.get("authority") != "REVIEW_ONLY"
        or host.get("authorizes_orders") is not False or host.get("blockers") != []
        or not stage.witnessed_at - timedelta(hours=24)
        <= _stamp(host.get("started_at")) <= _stamp(host.get("completed_at"))
        <= stage.witnessed_at
    ):
        blockers.append("host_rehearsal_scope_or_failure")
    benchmark_report = object_json(read_pinned(benchmark, host["benchmark_sha256"]))
    blockers.extend(contention_blockers(benchmark_report))
    run = object_json(read_pinned(ci_run, ci_run_pin))
    jobs = object_json(read_pinned(ci_jobs, ci_jobs_pin))
    blockers.extend(ci_blockers(run, jobs, revision))
    history = object_json(read_pinned(artifacts / "historical-corpus.json",
                                      pins["historical-corpus.json"]))
    blockers.extend(historical_blockers(history))
    return {
        "schema": "scorpion.paper-release-review.v1",
        "authority": "REVIEW_ONLY",
        "status": "BLOCKED" if blockers else "QUALIFIED_FOR_OPERATOR_REVIEW",
        "revision": revision,
        "account_id": risk.account_id,
        "session_date": risk.session_date.isoformat(),
        "opening_head": opening_head,
        "reviewed_at": now,
        "preflight_sha256": receipt_pin,
        "checkpoint_sha256": checkpoint.receipt_sha256,
        "ci_run_sha256": ci_run_pin,
        "ci_jobs_sha256": ci_jobs_pin,
        "host_sha256": pins["host.json"],
        "benchmark_sha256": host["benchmark_sha256"],
        "blockers": sorted(set(blockers)),
        "manual_review_required": [
            "verify CI response origin and exact checkout",
            "verify deployment, storage and clock synchronization",
            "verify independent witness key custody and provider evidence origin",
            "review licensed-data rights, source clocks and historical data equivalence",
            "review risk limits, operator activation and capture-only session",
        ],
        "certifies_deployment": False,
        "certifies_independent_custody": False,
        "authorizes_orders": False,
        "authorizes_live_orders": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("trust", "receipt", "artifacts", "ci-run", "ci-jobs", "benchmark", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("trust-pin", "receipt-pin", "revision", "opening-head",
                 "checkpoint-public-key", "ci-run-pin", "ci-jobs-pin"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        key = bytes.fromhex(args.checkpoint_public_key)
        if len(key) != 32:
            raise ValueError("checkpoint key length")
        report = review_release(
            trust=args.trust, trust_pin=args.trust_pin, receipt=args.receipt,
            receipt_pin=args.receipt_pin, artifacts=args.artifacts, revision=args.revision,
            opening_head=args.opening_head, checkpoint_key=key, ci_run=args.ci_run,
            ci_run_pin=args.ci_run_pin, ci_jobs=args.ci_jobs, ci_jobs_pin=args.ci_jobs_pin,
            benchmark=args.benchmark, now=datetime.now(UTC),
        )
        publish_private_artifact(args.out, canonical_json(report).encode())
    except (OSError, ValueError, TypeError, KeyError):
        print('{"status":"BLOCKED","reason":"invalid_or_missing_evidence","authorizes_orders":false}')
        return 1
    print(canonical_json(report))
    return int(report["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
