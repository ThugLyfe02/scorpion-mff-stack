"""Foundry: bounded exhaustive combined-fault checks on the real stream gate.

Synthetic local observations only. No venue connection or credentials.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from .delivery import PaperVenueOrder
from .paper_trade_updates import PaperStreamGate, PaperTradeUpdate
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class FoundryCase:
    faults: tuple[str, ...]
    expected_ready: bool
    actual_ready: bool
    passed: bool


@dataclass(frozen=True, slots=True)
class FoundryReport:
    cases: tuple[FoundryCase, ...]
    minimal_failures: tuple[tuple[str, ...], ...]
    passed: bool
    report_sha256: str
    authority: str = "OFFLINE_REHEARSAL_ONLY"
    authorizes_orders: bool = False
    certifies_deployment: bool = False


def run_foundry() -> FoundryReport:
    now = datetime(2026, 11, 24, 15, tzinfo=UTC)
    order = PaperVenueOrder(
        "synthetic", "00000000-0000-0000-0000-000000000002", "XYZ", "buy",
        6, Decimal("10"), 0, None, "WORKING", now, now,
    )
    partial = replace(order, filled=3, average=Decimal("9.90"), state="PARTIAL",
                      updated=now+timedelta(seconds=1))
    names = (
        "fill_race", "disconnect", "stale_snapshot", "missing_order", "rest_uncertain",
        "previously_ready", "duplicate_snapshot",
    )
    cases = []
    for bits in itertools.product((False, True), repeat=len(names)):
        faults = tuple(name for name, present in zip(names, bits, strict=True) if present)
        race, disconnect, stale, missing, uncertain, prior_ready, duplicate = bits
        gate = PaperStreamGate()
        gate.subscribed()
        gate.accept(PaperTradeUpdate(
            "partial_fill", partial, stable_hash(partial), stable_hash(partial), partial.updated,
        ))
        token = gate.reconciliation_token()
        if prior_ready:
            if not gate.reconciled(token, clear=True, observations=(partial,)):
                raise ValueError("foundry clean setup failed")
        if race:
            later = replace(partial, filled=4, updated=now+timedelta(seconds=2))
            gate.accept(PaperTradeUpdate(
                "partial_fill", later, stable_hash(later), stable_hash(later), later.updated,
            ))
        if disconnect:
            gate.disconnected()
            gate.subscribed()
        observations = () if missing else (order if stale else partial,)
        if duplicate and not missing:
            observations = (*observations, *observations)
        admitted = gate.reconciled(token, clear=not uncertain, observations=observations)
        expected = not any((race, disconnect, stale, missing, uncertain, duplicate))
        cases.append(FoundryCase(faults, expected, gate.state.ready,
                                 admitted == expected and gate.state.ready == expected))
    failures = [set(c.faults) for c in cases if not c.passed]
    minimal = tuple(sorted(tuple(sorted(f)) for f in failures
                           if not any(other < f for other in failures)))
    rows = tuple(cases)
    return FoundryReport(rows, minimal, all(c.passed for c in rows),
                         stable_hash(("foundry-v2", rows, minimal)))
