"""One-command offline evidence capture, verification and sealing."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from .catalog import product_manifest, register_dataset
from .exchange import cursor, import_delta
from .immune import run_immune_regressions
from .learning import learn_execution
from .ledger import Lake, utc
from .observer import stream_observations
from .operations import (
    capture_runtime,
    chaos_drills,
    import_exchange,
    report,
    seal_report,
    write_json,
)
from .supervisor import ResearchPolicy, campaign_health, run_supervised


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lake", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--anchor-seq", type=int)
    verify.add_argument("--anchor-hash")
    sub.add_parser("report")
    capture = sub.add_parser("capture")
    capture.add_argument("--runtime", type=Path, required=True)
    capture.add_argument("--namespace", required=True)
    bridge = sub.add_parser("import-stock")
    bridge.add_argument("--exchange", type=Path, required=True)
    delta = sub.add_parser("import-stock-delta")
    delta.add_argument("--exchange", type=Path, required=True)
    delta.add_argument("--stream", required=True)
    position = sub.add_parser("stock-cursor")
    position.add_argument("--stream", required=True)
    supervisor = sub.add_parser("supervise")
    supervisor.add_argument("--pipeline", required=True)
    supervisor.add_argument("--worker", required=True)
    supervisor.add_argument("--policy", type=Path, required=True)
    supervisor.add_argument("--stop-file", type=Path, required=True)
    supervisor.add_argument("--iterations", type=int, default=1)
    supervisor.add_argument("--interval", type=float, default=0.25)
    observer = sub.add_parser("observe")
    observer.add_argument("--source", required=True)
    observer.add_argument("--kind", choices=("SIGNAL", "QUOTE"), required=True)
    health = sub.add_parser("campaign-health")
    health.add_argument("--pipeline", required=True)
    seal = sub.add_parser("seal")
    seal.add_argument("--session", required=True)
    seal.add_argument("--code-hash", required=True)
    seal.add_argument("--policy-hash", required=True)
    seal.add_argument("--assumptions-hash", required=True)
    seal.add_argument("--output", type=Path, required=True)
    backup = sub.add_parser("backup")
    backup.add_argument("--target", type=Path, required=True)
    sub.add_parser("chaos")
    immune = sub.add_parser("immune-regressions")
    immune.add_argument("--campaign-id", required=True)
    dataset = sub.add_parser("register-dataset")
    dataset.add_argument("--title", required=True)
    dataset.add_argument("--version", required=True)
    dataset.add_argument(
        "--members", type=Path, required=True, help="JSON array of verified event IDs"
    )
    dataset.add_argument("--cutoff", required=True)
    dataset.add_argument(
        "--purpose", choices=("OBSERVED_ONLY", "HISTORICAL_RESEARCH", "SYNTHETIC_TEST"), required=True
    )
    dataset.add_argument("--code-hash", required=True)
    dataset.add_argument("--policy-hash", required=True)
    dataset.add_argument("--assumptions-hash", required=True)
    pack = sub.add_parser("product-manifest")
    pack.add_argument("--product", required=True)
    pack.add_argument("--output", type=Path, required=True)
    learn = sub.add_parser("learn")
    learn.add_argument("--code-hash", required=True)
    learn.add_argument("--policy-hash", required=True)
    learn.add_argument("--fee-bps", type=float, required=True)
    cycle = sub.add_parser("cycle")
    cycle.add_argument("--runtime", type=Path, required=True)
    cycle.add_argument("--namespace", required=True)
    cycle.add_argument("--seconds", type=int, default=60)
    cycle.add_argument("--iterations", type=int, default=1)
    cycle.add_argument("--code-hash")
    cycle.add_argument("--policy-hash")
    cycle.add_argument("--fee-bps", type=float)
    args = parser.parse_args()
    lake = Lake(args.lake)
    if args.command == "verify":
        if (args.anchor_seq is None) != (args.anchor_hash is None):
            parser.error("both anchor fields required")
        anchor = (args.anchor_seq, args.anchor_hash) if args.anchor_seq is not None else None
        output: object = lake.verify(anchor)
    elif args.command == "report":
        output = report(lake)
    elif args.command == "capture":
        lake.verify()
        output = capture_runtime(lake, args.runtime, namespace=args.namespace)
    elif args.command == "import-stock":
        output = {"imported": import_exchange(lake, args.exchange)}
    elif args.command == "import-stock-delta":
        lake.verify()
        output = import_delta(lake, args.exchange, stream=args.stream)
    elif args.command == "stock-cursor":
        lake.verify()
        output = {"cursor": cursor(lake, args.stream)}
    elif args.command == "supervise":
        policy = ResearchPolicy(**json.loads(args.policy.read_text(encoding="utf-8")))
        output = run_supervised(
            lake,
            args.pipeline,
            policy,
            args.worker,
            stop_path=args.stop_file,
            iterations=args.iterations,
            interval_seconds=args.interval,
        )
    elif args.command == "observe":
        lake.verify()
        output = {
            "observed_frames": stream_observations(
                lake,
                sys.stdin.buffer,
                source=args.source,
                kind=args.kind,
            )
        }
    elif args.command == "campaign-health":
        output = campaign_health(lake, args.pipeline)
    elif args.command == "seal":
        output = seal_report(
            lake,
            session=args.session,
            code_hash=args.code_hash,
            policy_hash=args.policy_hash,
            assumptions_hash=args.assumptions_hash,
        )
        write_json(args.output, output)
    elif args.command == "backup":
        output = lake.backup(args.target)
    elif args.command == "register-dataset":
        from dataclasses import asdict

        members = json.loads(args.members.read_text(encoding="utf-8"))
        if not isinstance(members, list) or any(not isinstance(m, str) for m in members):
            parser.error("members must be JSON string array")
        output = asdict(
            register_dataset(
                lake,
                title=args.title,
                version=args.version,
                member_ids=tuple(members),
                cutoff=args.cutoff,
                purpose=args.purpose,
                code_hash=args.code_hash,
                policy_hash=args.policy_hash,
                assumptions_hash=args.assumptions_hash,
            )
        )
    elif args.command == "product-manifest":
        # Local CLI operator access only; remote services must supply real authorization.
        output = product_manifest(
            lake, product=args.product, permitted_products=frozenset({args.product})
        )
        write_json(args.output, output)
    elif args.command == "immune-regressions":
        output = run_immune_regressions(lake, campaign_id=args.campaign_id)
        print(json.dumps(output, sort_keys=True))
        return 0 if output["passed"] else 1
    elif args.command == "learn":
        output = {
            "execution_assets": learn_execution(
                lake, code_hash=args.code_hash, policy_hash=args.policy_hash, fee_bps=args.fee_bps
            )
        }
    elif args.command == "chaos":
        drills = chaos_drills()
        output = drills
        print(json.dumps(output, sort_keys=True))
        return 0 if all(drills.values()) else 1
    else:
        if args.seconds < 1 or args.iterations < 1:
            parser.error("positive interval and iteration limit required")
        learning = (args.code_hash, args.policy_hash, args.fee_bps)
        if any(v is not None for v in learning) and any(v is None for v in learning):
            parser.error("learning requires all three code/policy/fee options")
        for i in range(args.iterations):
            lake.verify()
            counts = capture_runtime(lake, args.runtime, namespace=args.namespace)
            if all(v is not None for v in learning):
                counts["execution_assets"] = learn_execution(
                    lake, code_hash=args.code_hash, policy_hash=args.policy_hash, fee_bps=args.fee_bps
                )
            print(
                json.dumps(
                    {"at": utc(datetime.now(UTC)), "captured": counts, "report": report(lake)},
                    sort_keys=True,
                ),
                flush=True,
            )
            if i < args.iterations - 1:
                time.sleep(args.seconds)
        return 0
    print(json.dumps(output, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
