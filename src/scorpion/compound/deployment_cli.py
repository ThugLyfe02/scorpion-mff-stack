"""Operator CLI for read-only feeds, evidence campaign, signed exchange and recovery."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .broker_truth import admit as admit_broker_truth
from .broker_truth import read_statement
from .calibration_observatory import run_due as run_calibration
from .capacity_observatory import run_due as run_capacity
from .capital_preservation import run_due as run_capital_preservation
from .capture_exchange import consume_captures
from .certification import CampaignRequirements, certify_campaign
from .decision_attribution import run_due as run_decision_attribution
from .deployment import file_hash, publish_bundle, read_health, run_campaign_service, verify_bundle
from .direction_replication import run_due as run_direction_replication
from .evidence_room import publish_inventory
from .execution_truth import run_due as run_execution_truth
from .failure_replay import run_due as run_failure_replay
from .forward_exchange import consume_forward
from .ledger import Lake, digest
from .live_quotes import QuoteFeedPolicy, run_databento
from .predictive_health import run_due as run_predictive_health
from .predictive_trials import emit_pending
from .regime_memory import run_due as run_regime_memory
from .registered import register, settle, settle_due
from .research_admission import inventory as admission_inventory
from .research_admission import marginal_priority
from .research_admission import relevant as admission_relevant
from .research_admission import run_due as run_admission
from .research_frontier import budget_plan
from .research_frontier import inventory as research_inventory
from .research_frontier import run_due as run_frontier
from .research_lineage import run_due as run_lineage
from .runtime_feed import RuntimeFeedPolicy, RuntimeSignalFeed
from .spool import consume_pending
from .supervisor import ResearchPolicy
from .wire import key_from_env
from .witness import read_public
from .yield_exchange import consume as consume_yield


def code_fingerprint() -> str:
    """Fingerprint actual installed Python source, independently of branch names."""
    root = Path(__file__).resolve().parents[1]
    return digest(
        [(str(p.relative_to(root)), file_hash(p)) for p in sorted(root.rglob("*.py")) if p.is_file()]
    )


@dataclass(frozen=True, slots=True)
class DeploymentConfig:
    pipeline: str
    research: ResearchPolicy
    runtime: RuntimeFeedPolicy
    quotes: QuoteFeedPolicy
    requirements: CampaignRequirements

    @classmethod
    def read(cls, path: Path) -> DeploymentConfig:
        x = json.loads(path.read_text(encoding="utf8"))
        if set(x) != {"pipeline", "research", "runtime", "quotes", "requirements"}:
            raise ValueError("invalid campaign config fields")
        obj = cls(
            x["pipeline"],
            ResearchPolicy(**x["research"]),
            RuntimeFeedPolicy(**x["runtime"]),
            QuoteFeedPolicy(**x["quotes"]),
            CampaignRequirements(**x["requirements"]),
        )
        obj.check()
        return obj

    def check(self) -> None:
        if not self.pipeline or len(self.pipeline) > 100:
            raise ValueError("invalid pipeline identity")
        self.requirements.checked()
        self.research.checked()
        runtime = self.runtime.checked()
        contracts = self.quotes.contracts()
        if (
            self.research.code_hash != code_fingerprint()
            or self.runtime.source != self.research.signal_source
            or self.quotes.source != self.research.quote_source
            or set(runtime["contracts"]) != set(contracts.values())
            or self.runtime.max_age_seconds > self.research.max_signal_age_seconds
        ):
            raise ValueError("code, source or exact contract scope differs from approved campaign")


def _anchor(args: argparse.Namespace) -> tuple[int, str] | None:
    if (args.anchor_seq is None) != (args.anchor_hash is None):
        raise ValueError("provide both independent anchor fields")
    return (args.anchor_seq, args.anchor_hash) if args.anchor_seq is not None else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("code-fingerprint")
    for name in ("preflight", "run", "quotes", "certify"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--config", type=Path, required=True)
        cmd.add_argument("--lake", type=Path, required=True)
        if name in {"run", "preflight"}:
            cmd.add_argument("--runtime-db", type=Path, required=True)
        if name in {"run", "quotes"}:
            cmd.add_argument("--stop-file", type=Path, required=True)
        if name == "run":
            cmd.add_argument("--heartbeat", type=Path, required=True)
            cmd.add_argument("--worker", required=True)
            cmd.add_argument("--iterations", type=int, default=1)
            cmd.add_argument("--interval", type=float, default=0.25)
        if name == "quotes":
            cmd.add_argument(
                "--connect",
                action="store_true",
                help="explicitly authorize network connection using entitled vendor credentials",
            )
            cmd.add_argument("--max-records", type=int, default=0)
        if name == "certify":
            cmd.add_argument("--start", required=True, type=datetime.fromisoformat)
            cmd.add_argument("--end", required=True, type=datetime.fromisoformat)
            cmd.add_argument("--through", type=int)
    registration = sub.add_parser("register")
    registration.add_argument("--config", type=Path, required=True)
    registration.add_argument("--lake", type=Path, required=True)
    registration.add_argument("--start", required=True, type=datetime.fromisoformat)
    registration.add_argument("--end", required=True, type=datetime.fromisoformat)
    registration.add_argument("--calendar", type=Path, required=True)
    registration.add_argument("--max-pulse-gap", type=int, default=90)
    registration.add_argument("--processing-grace", type=int, default=120)
    for name in ("settle", "settle-due"):
        settle_cmd = sub.add_parser(name)
        settle_cmd.add_argument("--lake", type=Path, required=True)
        if name == "settle":
            settle_cmd.add_argument("--registration", required=True)
        else:
            settle_cmd.add_argument("--limit", type=int, default=10)
    trials = sub.add_parser("execution-trials")
    trials.add_argument("--lake", type=Path, required=True)
    trials.add_argument("--limit", type=int, default=10)
    genome = sub.add_parser("execution-genome")
    genome.add_argument("--lake", type=Path, required=True)
    genome.add_argument("--limit", type=int, default=10)
    truth = sub.add_parser("execution-truth")
    truth.add_argument("--lake", type=Path, required=True)
    truth.add_argument("--limit", type=int, default=10)
    calibration = sub.add_parser("calibration-observatory")
    calibration.add_argument("--lake", type=Path, required=True)
    calibration.add_argument("--limit", type=int, default=10)
    broker_truth = sub.add_parser("broker-truth")
    broker_truth.add_argument("--lake", type=Path, required=True)
    broker_truth.add_argument("--account-hash", required=True)
    for name in ("journal-statement", "broker-statement", "journal-public", "broker-public"):
        broker_truth.add_argument("--" + name, type=Path, required=True)
    for name in (
        "capacity-observatory",
        "research-frontier",
        "regime-memory",
        "failure-replay",
        "research-lineage",
        "research-admission",
        "direction-replication",
    ):
        command = sub.add_parser(name)
        command.add_argument("--lake", type=Path, required=True)
        command.add_argument("--limit", type=int, default=10)
    budget = sub.add_parser("research-budget")
    budget.add_argument("--lake", type=Path, required=True)
    budget.add_argument("--cost-estimates", type=Path, required=True)
    budget.add_argument("--budget-cents", type=int, required=True)
    budget.add_argument("--family-cap-cents", type=int, required=True)
    novelty = sub.add_parser("research-novelty-budget")
    novelty.add_argument("--lake", type=Path, required=True)
    novelty.add_argument("--proposals", type=Path, required=True)
    novelty.add_argument("--budget-cents", type=int, required=True)
    predictions = sub.add_parser("predictive-trials")
    predictions.add_argument("--lake", type=Path, required=True)
    predictions.add_argument("--limit", type=int, default=10)
    preservation = sub.add_parser("capital-preservation")
    preservation.add_argument("--lake", type=Path, required=True)
    preservation.add_argument("--limit", type=int, default=10)
    attribution = sub.add_parser("decision-attribution")
    attribution.add_argument("--lake", type=Path, required=True)
    attribution.add_argument("--limit", type=int, default=10)
    health_monitor = sub.add_parser("predictive-health")
    health_monitor.add_argument("--lake", type=Path, required=True)
    health_monitor.add_argument("--limit", type=int, default=10)
    worker = sub.add_parser("prediction-worker")
    worker.add_argument("--lake", type=Path, required=True)
    worker.add_argument("--stop-file", type=Path, required=True)
    worker.add_argument("--iterations", type=int, default=1)
    worker.add_argument("--interval", type=float, default=0.1)
    worker.add_argument("--limit", type=int, default=32)
    for name in ("backup", "verify-backup", "evidence-room"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--destination", type=Path, required=True)
        cmd.add_argument("--anchor-seq", type=int)
        cmd.add_argument("--anchor-hash")
        if name in {"backup", "evidence-room"}:
            cmd.add_argument("--lake", required=True, type=Path)
    health = sub.add_parser("health")
    health.add_argument("--heartbeat", type=Path, required=True)
    health.add_argument("--max-age", type=float, default=10)
    spool = sub.add_parser("stock-poll")
    spool.add_argument("--lake", type=Path, required=True)
    spool.add_argument("--spool", type=Path, required=True)
    spool.add_argument("--stream", required=True)
    spool.add_argument("--stop-file", type=Path, required=True)
    spool.add_argument("--iterations", type=int, default=1)
    spool.add_argument("--interval", type=float, default=30)
    spool.add_argument("--capture-receipts", action="store_true")
    spool.add_argument("--forward-certificates", action="store_true")
    spool.add_argument("--yield-certificates", action="store_true")
    args = parser.parse_args()
    result: dict[str, Any]
    if args.command == "code-fingerprint":
        result = {"code_hash": code_fingerprint()}
    elif args.command == "register":
        cfg = DeploymentConfig.read(args.config)
        windows = json.loads(args.calendar.read_text(encoding="utf8"))
        result = {
            "registration_id": register(
                Lake(args.lake),
                cfg.pipeline,
                cfg.research,
                cfg.requirements,
                start=args.start,
                end=args.end,
                coverage_windows=[
                    (datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in windows
                ],
                runtime_policy_hash=digest(cfg.runtime.checked()),
                subscription_hash=digest(cfg.quotes.contracts()),
                max_pulse_gap_seconds=args.max_pulse_gap,
                processing_grace_seconds=args.processing_grace,
            ),
            "execution_authority": False,
        }
    elif args.command == "settle":
        result = settle(Lake(args.lake), args.registration)
    elif args.command == "settle-due":
        result = settle_due(Lake(args.lake), limit=args.limit)
    elif args.command == "execution-trials":
        result = run_admission(Lake(args.lake), family="execution", limit=args.limit)
    elif args.command == "execution-genome":
        result = run_admission(Lake(args.lake), family="genome", limit=args.limit)
    elif args.command == "execution-truth":
        result = run_execution_truth(Lake(args.lake), limit=args.limit)
    elif args.command == "calibration-observatory":
        result = run_calibration(Lake(args.lake), limit=args.limit)
    elif args.command == "broker-truth":
        result = admit_broker_truth(
            Lake(args.lake),
            read_statement(args.journal_statement),
            read_statement(args.broker_statement),
            read_public(args.journal_public),
            read_public(args.broker_public),
            account_hash=args.account_hash,
        )
    elif args.command == "capacity-observatory":
        result = run_capacity(Lake(args.lake), limit=args.limit)
    elif args.command == "research-frontier":
        result = run_frontier(Lake(args.lake), limit=args.limit)
    elif args.command == "regime-memory":
        result = run_regime_memory(Lake(args.lake), limit=args.limit)
    elif args.command == "failure-replay":
        result = run_failure_replay(Lake(args.lake), limit=args.limit)
    elif args.command == "research-lineage":
        result = run_lineage(Lake(args.lake), limit=args.limit)
    elif args.command == "direction-replication":
        result = run_direction_replication(Lake(args.lake), limit=args.limit)
    elif args.command == "research-admission":
        result = run_admission(Lake(args.lake), limit=args.limit)
    elif args.command == "research-novelty-budget":
        lake = Lake(args.lake)
        anchor = lake.verify()
        records = [r for r in lake.records(through=anchor[0]) if admission_relevant(r)]
        result = marginal_priority(
            admission_inventory(records),
            json.loads(args.proposals.read_text()),
            budget_cents=args.budget_cents,
        )
    elif args.command == "research-budget":
        lake = Lake(args.lake)
        anchor = lake.verify()
        frontier = research_inventory(list(lake.records(kind="RESEARCH", through=anchor[0])))
        result = budget_plan(
            frontier,
            read_statement(args.cost_estimates),
            args.budget_cents,
            family_cap_cents=args.family_cap_cents,
        )
    elif args.command == "predictive-trials":
        result = run_admission(Lake(args.lake), family="prediction", limit=args.limit)
    elif args.command == "capital-preservation":
        result = run_capital_preservation(Lake(args.lake), limit=args.limit)
        # Detailed campaign reports are durable in the evidence room, not timer logs.
        result.pop("assessments")
        result.pop("graph_frontier")
    elif args.command == "decision-attribution":
        result = run_decision_attribution(Lake(args.lake), limit=args.limit)
    elif args.command == "predictive-health":
        result = run_predictive_health(Lake(args.lake), limit=args.limit)
    elif args.command == "prediction-worker":
        if args.iterations < 0 or not 0.05 <= args.interval <= 10:
            parser.error("invalid shadow prediction worker bounds")
        lake = Lake(args.lake)
        lake.verify()
        count = 0
        while (args.iterations == 0 or count < args.iterations) and not args.stop_file.exists():
            pulse = emit_pending(lake, limit=args.limit)
            if pulse["processed"]:
                print(json.dumps(pulse), flush=True)
            count += 1
            if not pulse["processed"] or pulse["processed"] < args.limit:
                time.sleep(args.interval)
        return 0
    elif args.command == "verify-backup":
        result = verify_bundle(args.destination, retained_anchor=_anchor(args))
    elif args.command == "health":
        result = read_health(args.heartbeat, max_age_seconds=args.max_age)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["healthy"] else 1
    elif args.command == "evidence-room":
        result = publish_inventory(Lake(args.lake), args.destination, retained_anchor=_anchor(args))
    elif args.command == "backup":
        result = publish_bundle(Lake(args.lake), args.destination, retained_anchor=_anchor(args))
    elif args.command == "stock-poll":
        if args.iterations < 0 or not 1 <= args.interval <= 3600:
            parser.error("invalid service bounds")
        lake = Lake(args.lake)
        lake.verify()
        key = key_from_env()
        count = 0
        while (args.iterations == 0 or count < args.iterations) and not args.stop_file.exists():
            print(
                json.dumps(consume_pending(lake, args.spool, stream=args.stream, key=key)), flush=True
            )
            if args.capture_receipts:
                print(
                    json.dumps(consume_captures(lake, args.spool, stream=args.stream, key=key)),
                    flush=True,
                )
            if args.forward_certificates:
                print(
                    json.dumps(consume_forward(lake, args.spool, stream=args.stream, key=key)),
                    flush=True,
                )
            if args.yield_certificates:
                print(
                    json.dumps(consume_yield(lake, args.spool, stream=args.stream, key=key)),
                    flush=True,
                )
            count += 1
            if args.iterations == 0 or count < args.iterations:
                time.sleep(args.interval)
        return 0
    else:
        cfg = DeploymentConfig.read(args.config)
        lake = Lake(args.lake)
        if args.command == "preflight":
            feed = RuntimeSignalFeed(lake, args.runtime_db, cfg.runtime)
            # Verify schema without arming cursor or writing to runtime.
            import sqlite3

            with sqlite3.connect(feed.runtime.as_uri() + "?mode=ro", uri=True) as db:
                db.execute("PRAGMA query_only=ON")
                db.execute(
                    "SELECT event_id,kind,contract_key,payload_json FROM signal_events LIMIT 0"
                )
            result = {
                "ledger": lake.verify(),
                "code_hash": code_fingerprint(),
                "contracts": len(cfg.quotes.contracts()),
                "config_valid": True,
                "sdk_installed": importlib.util.find_spec("databento") is not None,
                "vendor_secret_present": bool(os.environ.get("DATABENTO_API_KEY")),
                "provider_authenticated": False,
                "execution_authority": False,
            }
        elif args.command == "run":
            result = run_campaign_service(
                lake,
                RuntimeSignalFeed(lake, args.runtime_db, cfg.runtime),
                cfg.pipeline,
                cfg.research,
                worker=args.worker,
                stop_file=args.stop_file,
                heartbeat=args.heartbeat,
                iterations=args.iterations,
                interval_seconds=args.interval,
            )
        elif args.command == "quotes":
            if not args.connect:
                parser.error("quote adapter requires explicit --connect authorization")
            lake.verify()
            result = run_databento(
                lake, cfg.quotes, stop_file=args.stop_file, max_records=args.max_records
            )
        else:
            result = certify_campaign(
                lake,
                cfg.pipeline,
                cfg.research,
                cfg.requirements,
                start=args.start,
                end=args.end,
                through=args.through,
            )
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
