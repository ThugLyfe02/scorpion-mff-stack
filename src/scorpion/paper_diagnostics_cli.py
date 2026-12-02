"""Thin CLI for fixed-plan, original-evidence research diagnostics."""
from __future__ import annotations

import argparse
from datetime import datetime
from decimal import InvalidOperation
from pathlib import Path

from .paper_evidence_acquisition import build_paper_evidence_acquisition_plan
from .paper_research_diagnostics import build_paper_research_diagnostics
from .provenance import canonical_json
from .session_calendar import CalendarNotCovered
from .session_service import JournalError


def register_diagnostics_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for command, description in (
        ("paper-research-diagnostics", "Rebuild fixed-plan paper research diagnostics"),
        ("paper-evidence-acquisition-plan", "Rank evidence repairs from verified original inputs"),
    ):
        parser = sub.add_parser(command, help=description)
        parser.add_argument("--plan", type=Path, required=True)
        parser.add_argument("--plan-sha256", required=True)
        parser.add_argument("--cohort", type=Path, required=True)
        parser.add_argument("--inputs", type=Path, required=True)
        parser.add_argument("--trust", type=Path, required=True)
        parser.add_argument("--cost-policy", type=Path, required=True)
        parser.add_argument("--as-of", type=datetime.fromisoformat, required=True)
        parser.add_argument("--economic-inputs", type=Path)
        parser.add_argument("--raw-inputs", type=Path)
        parser.add_argument("--raw-inputs-sha256")


def run_diagnostics(args: argparse.Namespace) -> int:
    try:
        builder = (build_paper_evidence_acquisition_plan
                   if args.command == "paper-evidence-acquisition-plan"
                   else build_paper_research_diagnostics)
        report = builder(
            plan_path=args.plan, expected_plan_sha256=args.plan_sha256,
            cohort_path=args.cohort, inputs_path=args.inputs, trust_path=args.trust,
            cost_policy_path=args.cost_policy, as_of=args.as_of,
            economic_inputs_path=args.economic_inputs,
            raw_inputs_path=args.raw_inputs, expected_raw_inputs_sha256=args.raw_inputs_sha256,
        )
    except (OSError, ValueError, InvalidOperation, ImportError, JournalError,
            CalendarNotCovered, KeyError, TypeError) as exc:
        print(canonical_json({"ok": False, "reason": type(exc).__name__,
                              "authority": "RESEARCH_ONLY", "authorizes_orders": False}))
        return 1
    print(canonical_json(report))
    if args.command == "paper-evidence-acquisition-plan":
        # A successfully constructed repair plan is useful even with open work.
        return 0
    return int(bool(getattr(report, "blockers", ())))
