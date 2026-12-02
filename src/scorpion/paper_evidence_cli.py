"""Explicit collection and offline evidence closeout commands."""
from __future__ import annotations

import argparse
import asyncio
import csv
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from .execution_meta_labels import PaperOutcomeAdmission, _bounded_bytes, _stamp
from .paper_account_closeout import (
    RoundTripDraftInputs,
    prepare_round_trip_draft,
    verify_round_trip_draft,
)
from .paper_raw_evidence import (
    collect_account_activity_artifact,
    collect_activity_revision_artifact,
    collect_market_receipts,
    collect_opening_artifact,
    prepare_cost_source,
)
from .provenance import canonical_json


def _admission_arguments(parser: argparse.ArgumentParser) -> None:
    for name in ("journal", "trust", "export", "source-artifact", "collector-signature",
                 "reviewer-signature", "outcome-draft"):
        parser.add_argument("--"+name, type=Path, required=True)
    for name in ("trust-sha256", "outcome-draft-sha256", "as-of"):
        parser.add_argument("--"+name, required=True)


def register_evidence_commands(sub: Any) -> None:
    opening = sub.add_parser("paper-collect-opening")
    activities = sub.add_parser("paper-collect-account-activity")
    revision = sub.add_parser("paper-collect-activity-revision")
    for command in (opening, activities, revision):
        command.add_argument("--account-id", required=True)
        command.add_argument("--session-date", required=True)
        command.add_argument("--out", type=Path, required=True)
        command.add_argument("--authorize-paper-api", action="store_true", required=True)
    activities.add_argument("--cutoff", required=True)
    revision.add_argument("--cutoff", required=True)
    compare = sub.add_parser("paper-compare-account-activity")
    for name in ("previous-source", "current-source", "out"):
        compare.add_argument("--"+name, type=Path, required=True)
    for name in ("previous-source-sha256", "current-source-sha256", "account-id", "session-date",
                 "as-of"):
        compare.add_argument("--"+name, required=True)
    market = sub.add_parser("paper-collect-market")
    market.add_argument("--source-id", required=True)
    market.add_argument("--session-date", required=True)
    market.add_argument("--tickers", required=True,
                        help="comma-separated independently scoped symbols")
    market.add_argument("--out", type=Path, required=True)
    market.add_argument("--authorize-subscription", action="store_true", required=True)
    normalize = sub.add_parser("paper-prepare-cost-source")
    prepare = sub.add_parser("paper-prepare-account-closeout")
    verify = sub.add_parser("paper-verify-reviewed-account-closeout")
    for command in (normalize, prepare, verify):
        _admission_arguments(command)
        command.add_argument("--fee-source", type=Path, required=True)
        command.add_argument("--fee-source-sha256", required=True)
    for command in (normalize, prepare):
        command.add_argument("--collected-at", required=True)
        command.add_argument("--out", type=Path, required=True)
    normalize.add_argument("--cost-policy", type=Path, required=True)
    normalize.add_argument("--cost-policy-sha256", required=True)
    normalize.add_argument("--quote-source", type=Path, required=True)
    normalize.add_argument("--quote-source-sha256", required=True)
    normalize.add_argument("--coverage-source", type=Path)
    normalize.add_argument("--coverage-source-sha256")
    for command in (prepare, verify):
        for name in ("audit", "worker-config", "risk-policy", "ledger", "opening-source",
                     "activity-source"):
            command.add_argument("--"+name, type=Path, required=True)
        for name in ("worker-sha256", "ledger-head", "opening-source-sha256",
                     "activity-source-sha256"):
            command.add_argument("--"+name, required=True)
    prepare.add_argument("--source-out", type=Path, required=True)
    for name in ("round-trip-source", "round-trip-draft", "round-trip-export",
                 "round-trip-collector-signature", "round-trip-reviewer-signature"):
        verify.add_argument("--"+name, type=Path, required=True)
    for name in ("round-trip-source-sha256", "round-trip-draft-sha256"):
        verify.add_argument("--"+name, required=True)


def _admission(args: argparse.Namespace) -> PaperOutcomeAdmission:
    return PaperOutcomeAdmission(
        args.journal, args.trust, args.trust_sha256, args.export, args.source_artifact,
        _signature(args.collector_signature), _signature(args.reviewer_signature),
        _stamp(args.as_of),
    )


def _signature(path: Path) -> str:
    return _bounded_bytes(path, 256).decode("ascii").strip()


def run_evidence_command(args: argparse.Namespace) -> int | None:
    if args.command not in {
        "paper-collect-opening", "paper-collect-account-activity", "paper-collect-market",
        "paper-collect-activity-revision", "paper-compare-account-activity",
        "paper-prepare-cost-source", "paper-prepare-account-closeout",
        "paper-verify-reviewed-account-closeout",
    }:
        return None
    try:
        result: object
        if args.command == "paper-collect-opening":
            result = collect_opening_artifact(account_id=args.account_id,
                                              session_date=date.fromisoformat(args.session_date),
                                              output=args.out)
        elif args.command in {"paper-collect-account-activity", "paper-collect-activity-revision"}:
            collector = (collect_account_activity_artifact
                         if args.command == "paper-collect-account-activity"
                         else collect_activity_revision_artifact)
            result = collector(
                account_id=args.account_id, session_date=date.fromisoformat(args.session_date),
                cutoff=_stamp(args.cutoff), output=args.out,
            )
        elif args.command == "paper-compare-account-activity":
            from .paper_activity_revision import prepare_account_activity_revision

            result = prepare_account_activity_revision(
                previous=args.previous_source, previous_pin=args.previous_source_sha256,
                current=args.current_source, current_pin=args.current_source_sha256,
                account_id=args.account_id, session_date=date.fromisoformat(args.session_date),
                as_of=_stamp(args.as_of), output=args.out,
            )
        elif args.command == "paper-collect-market":
            result = asyncio.run(collect_market_receipts(
                source_id=args.source_id, session_date=date.fromisoformat(args.session_date),
                tickers=tuple(args.tickers.split(",")), output=args.out,
            ))
        elif args.command == "paper-prepare-cost-source":
            result = prepare_cost_source(
                _admission(args), outcome_draft=args.outcome_draft,
                outcome_draft_pin=args.outcome_draft_sha256, cost_policy=args.cost_policy,
                cost_policy_pin=args.cost_policy_sha256, fee_source=args.fee_source,
                fee_pin=args.fee_source_sha256, quote_source=args.quote_source,
                quote_pin=args.quote_source_sha256, collected=_stamp(args.collected_at),
                output=args.out,
                coverage_source=args.coverage_source, coverage_pin=args.coverage_source_sha256,
            )
        else:
            inputs = RoundTripDraftInputs(
                _admission(args), args.outcome_draft, args.outcome_draft_sha256,
                args.audit, args.worker_config, args.worker_sha256, args.risk_policy,
                args.ledger, args.ledger_head, args.opening_source, args.opening_source_sha256,
                args.activity_source, args.activity_source_sha256, args.fee_source,
                args.fee_source_sha256,
            )
            if args.command == "paper-prepare-account-closeout":
                result = prepare_round_trip_draft(inputs, collected=_stamp(args.collected_at),
                                                  source_output=args.source_out, output=args.out)
            else:
                result = verify_round_trip_draft(
                    inputs, source=args.round_trip_source, source_pin=args.round_trip_source_sha256,
                    draft=args.round_trip_draft, draft_pin=args.round_trip_draft_sha256,
                    reviewed=args.round_trip_export,
                    collector_signature=_signature(args.round_trip_collector_signature),
                    reviewer_signature=_signature(args.round_trip_reviewer_signature),
                )
        print(canonical_json(result))
        return 1 if getattr(result, "blockers", ()) else 0
    except (OSError, ValueError, ImportError, sqlite3.Error, csv.Error, RuntimeError) as exc:
        # Raw captures can contain account data. Do not echo broker errors or paths.
        print(canonical_json({"ok": False, "reason": type(exc).__name__,
                              "authority": "RESEARCH_ONLY", "authorizes_orders": False}))
        return 1
