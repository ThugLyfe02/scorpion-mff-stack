"""Prospective margin forecast comparison against independently reviewed declarations."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import institutional_integrity as integrity
from .execution_meta_labels import _fields
from .institutional_filings import MAX_NS
from .institutional_flow import symbol
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

PLAN = "scorpion.margin-calibration-plan.v1"
REPORT = "scorpion.margin-calibration-input.v1"


def register(plan: dict[str, Any], registry: Registry) -> int:
    _fields(plan, {"schema", "authority", "challenge_sha256", "model_revision_sha256",
                   "frozen_ns", "predicted_maintenance", "maximum_underestimate_microusd"})
    if (plan["schema"], plan["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("margin calibration scope")
    pin = digest(plan["challenge_sha256"])
    digest(plan["model_revision_sha256"])
    challenge = registry.broker_challenges.get(pin)
    if challenge is None or pin in registry.broker_evidence or pin in registry.margin_predictions:
        raise ValueError("margin challenge absent, observed or reused")
    clock = integer(plan["frozen_ns"], max(challenge["frozen_ns"], registry.last_clock),
                    challenge["expires_ns"]-1)
    integer(plan["maximum_underestimate_microusd"], 0, 10**20)
    rows = plan["predicted_maintenance"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        raise ValueError("margin forecast roster")
    roster = []
    for row in rows:
        _fields(row, {"instrument", "quantity", "multiplier", "maintenance_per_unit_microusd"})
        roster.append(symbol(row["instrument"]))
        if not integer(row["quantity"], -10**7, 10**7):
            raise ValueError("margin zero quantity")
        integer(row["multiplier"], 1, 10**6)
        integer(row["maintenance_per_unit_microusd"], 0, 10**20)
    if roster != sorted(set(roster)):
        raise ValueError("margin forecast canonical roster")
    return clock


def report(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    clock = integer(as_of_ns, registry.last_clock, MAX_NS)
    blocked = integrity.blocked(registry)
    rows = []
    for pin, plan in sorted(registry.margin_predictions.items()):
        evidence = registry.broker_evidence.get(pin)
        snapshot = registry.broker_evidence_positions.get(pin)
        flags = []
        cells = []
        if evidence is None or snapshot is None:
            flags.append("UNRESOLVED_CHALLENGE")
        elif (pin in blocked or stable_hash(plan) in blocked or evidence["report_sha256"] in blocked):
            flags.append("QUARANTINED")
        elif not evidence["solvency_report"]["reconciled_declared_snapshots"]:
            flags.append("UNRECONCILED_DECLARATIONS")
        elif snapshot["observed_ns"] <= plan["frozen_ns"]:
            flags.append("NOT_PROSPECTIVE")
        else:
            actual = snapshot["positions"]
            predicted = plan["predicted_maintenance"]
            keys = ("instrument", "quantity", "multiplier")
            if ([tuple(row[k] for k in keys) for row in actual]
                    != [tuple(row[k] for k in keys) for row in predicted]):
                flags.append("POSITION_ROSTER_MISMATCH")
            else:
                for expected, observed in zip(predicted, actual, strict=True):
                    qty = abs(expected["quantity"])
                    estimate = qty*expected["maintenance_per_unit_microusd"]
                    declared = qty*observed["maintenance_per_unit_microusd"]
                    cells.append({"instrument": expected["instrument"],
                                  "predicted_microusd": estimate, "declared_microusd": declared,
                                  "underestimate_microusd": max(0, declared-estimate)})
                if sum(row["underestimate_microusd"] for row in cells) > plan[
                        "maximum_underestimate_microusd"]:
                    flags.append("UNDER_ESTIMATION_LIMIT_MISSED")
        rows.append({"challenge_sha256": pin, "plan_sha256": stable_hash(plan),
                     "model_revision_sha256": plan["model_revision_sha256"], "cells": cells,
                     "flags": flags, "status": "REVIEW_REQUIRED" if flags else "DECLARATION_MATCH"})
    result = {"schema": "scorpion.margin-calibration-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": digest(head), "as_of_ns": clock, "rows": rows,
              "actual_broker_margin_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
