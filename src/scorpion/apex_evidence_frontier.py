"""Whole-roster receipt review and MBP-1 acquisition coverage diagnostics.

Never invent document links, instrument identities, purchase approval, or receipt
clocks. Coverage is request geometry only, not proof of delivered market data.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .apex_acquisition import Acquisition, AcquisitionPolicy, InstrumentBinding, plan_acquisition
from .apex_futures import TICK_CENTS, Plan
from .apex_receipt_bridge import BridgeReport
from .apex_roster import Inventory
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ReceiptQueue:
    inventory_sha256: str
    bridge_sha256: str | None
    candidates: int
    correlated_rows: int
    groups: tuple[tuple[str, int], ...]
    proposed_review: int
    admitted: int
    report_sha256: str
    authority: str = "RECEIPT_REVIEW_QUEUE_ONLY"


def receipt_queue(inventory: Inventory, bridge: BridgeReport | None = None) -> ReceiptQueue:
    raw = (inventory.files, inventory.total_rows, inventory.out_of_scope,
           inventory.candidates, inventory.correlated_groups, inventory.correlated_rows,
           inventory.counts)
    if inventory.report_sha256 != stable_hash(("apex-inventory-v1", raw)):
        raise ValueError("inventory binding")
    ids = {r.identity for r in inventory.candidates}
    if len(ids) != len(inventory.candidates):
        raise ValueError("duplicate inventory row")
    groups: Counter[str] = Counter()
    proposed = 0
    if bridge is None:
        groups["MISSING_SIGNED_BRIDGE"] = len(ids)
    else:
        material = (bridge.inventory_sha256, bridge.source_claim_sha256,
                    bridge.observer_claim_sha256, bridge.policy_sha256,
                    bridge.rows, bridge.proposed_inclusions)
        if (bridge.inventory_sha256 != inventory.report_sha256
                or bridge.report_sha256 != stable_hash(("apex-receipt-bridge-v1", material))
                or {r.row for r in bridge.rows} != ids or len(bridge.rows) != len(ids)):
            raise ValueError("bridge roster binding")
        groups.update(r.status for r in bridge.rows)
        possible = {r.row for r in bridge.rows if r.status == "CORROBORATED_FOR_REVIEW"}
        inclusions = {d.row for d in bridge.proposed_inclusions if d.action == "INCLUDE"}
        if (possible != inclusions or len(inclusions) != len(bridge.proposed_inclusions)):
            raise ValueError("bridge inclusion roster")
        proposed = len(possible)
    values = (inventory.report_sha256, bridge.report_sha256 if bridge else None,
              len(ids), inventory.correlated_rows, tuple(sorted(groups.items())), proposed, 0)
    return ReceiptQueue(*values, stable_hash(("apex-receipt-queue-v1", values)))


@dataclass(frozen=True, slots=True)
class CoverageRow:
    signal: str
    roots: tuple[str, ...]
    missing_roots: tuple[str, ...]
    status: str


@dataclass(frozen=True, slots=True)
class Coverage:
    acquisition_sha256: str
    rows: tuple[CoverageRow, ...]
    complete_four_root: int
    requested_quote_windows: int
    requested_quote_symbol_ms: int
    report_sha256: str
    authority: str = "QUOTE_REQUEST_GEOMETRY_ONLY"
    authorizes_purchase: bool = False
    verifies_quote_delivery: bool = False


def quote_coverage(plan: Plan, bindings: tuple[InstrumentBinding, ...],
                   policy: AcquisitionPolicy, acquisition: Acquisition) -> Coverage:
    # Recompute instead of trusting a self-hashed arbitrary request list.
    if acquisition != plan_acquisition(plan, bindings, policy):
        raise ValueError("acquisition recomputation mismatch")
    roots = tuple(sorted(TICK_CENTS))
    contracts = {c.symbol: c for c in plan.contracts}
    quote_requests = tuple(r for r in acquisition.requests if r.schema == "mbp-1")
    by_signal: dict[str, list[tuple[str, int, int]]] = {}
    for r in quote_requests:
        for identity in r.signals:
            by_signal.setdefault(identity, []).append((contracts[r.symbol].root,
                                                       r.start_ms, r.end_ms))
    rows = []
    for s in plan.signals:
        start = min(s.event_ms, s.received_ms-policy.lookback_ms)
        end = (s.received_ms+max(plan.delays_ms)+2*plan.max_wait_ms+
               plan.horizon_ms+plan.max_gap_ms+1)
        covered = {root for root, lo, hi in by_signal.get(s.identity, [])
                   if lo <= start and hi >= end}
        missing = tuple(root for root in roots if root not in covered)
        state = ("NON_DIRECTIONAL" if s.kind != "DIRECTIONAL" else
                 "FOUR_ROOT_REQUEST_COVERAGE" if not missing else "INCOMPLETE_PEER_COVERAGE")
        rows.append(CoverageRow(s.identity, tuple(sorted(covered)), missing, state))
    values = (acquisition.report_sha256, tuple(rows),
              sum(r.status == "FOUR_ROOT_REQUEST_COVERAGE" for r in rows),
              len(quote_requests), sum(r.end_ms-r.start_ms for r in quote_requests))
    return Coverage(*values, stable_hash(("apex-quote-request-coverage-v1", values)))
