"""Independently attested external demo fill history -> journal evidence proposal.

Provider historical visibility is account/permission dependent. The export is
a declared complete account slice, not automatically verified by a REST list.
No journal event is signed or appended by this module.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, verify
from .apex_demo_outbox import State
from .apex_futures import identifier, integer
from .apex_paper_lifecycle import Audit, Campaign, Event, _connect, _read
from .apex_venue_types import Policy
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Fill:
    identity: str
    order_id: int
    contract_id: int
    side: int
    quantity: int
    price_ticks: int
    fee_cents: int
    executed_ms: int
    received_ms: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        integer(self.order_id, 1, 2**63-1)
        integer(self.contract_id, 1, 2**63-1)
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("fill direction")
        integer(self.quantity, 1, 1000)
        integer(self.price_ticks, 1, 10_000_000)
        integer(self.fee_cents, 0, 100_000_000)
        integer(self.executed_ms, 1, MAX_MS)
        integer(self.received_ms, self.executed_ms, MAX_MS)


@dataclass(frozen=True, slots=True)
class Order:
    order_id: int
    contract_id: int
    client_id: str | None
    side: int
    quantity: int
    limit_ticks: int
    status: str
    observed_ms: int

    def __post_init__(self) -> None:
        integer(self.order_id, 1, 2**63-1)
        integer(self.contract_id, 1, 2**63-1)
        if self.client_id is not None:
            identifier(self.client_id)
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("historical order direction")
        integer(self.quantity, 1, 1000)
        integer(self.limit_ticks, 1, 10_000_000)
        integer(self.observed_ms, 1, MAX_MS)
        if self.status not in ("Working", "Filled", "Canceled", "Rejected", "Expired",
                               "Unknown"):
            raise ValueError("unsupported normalized order status")


@dataclass(frozen=True, slots=True)
class Export:
    account_id: int
    environment: str
    starts_ms: int
    observed_ms: int
    original_sha256: str
    complete: bool
    orders: tuple[Order, ...]
    fills: tuple[Fill, ...]

    def __post_init__(self) -> None:
        integer(self.account_id, 1, 2**63-1)
        if self.environment != "DEMO" or type(self.complete) is not bool:
            raise ValueError("declared demo export only")
        integer(self.starts_ms, 1, MAX_MS)
        integer(self.observed_ms, self.starts_ms, MAX_MS)
        digest(self.original_sha256)
        if (len(self.orders) > 10000 or len(self.fills) > 10000
                or len({x.order_id for x in self.orders}) != len(self.orders)
                or len({x.identity for x in self.fills}) != len(self.fills)):
            raise ValueError("history roster")
        if any(not self.starts_ms <= f.executed_ms <= f.received_ms <= self.observed_ms
               for f in self.fills) or any(not self.starts_ms <= o.observed_ms <= self.observed_ms
                                           for o in self.orders):
            raise ValueError("history clock coverage")
        ids = {x.order_id for x in self.orders}
        if any(f.order_id not in ids for f in self.fills):
            raise ValueError("orphan fill in export")


@dataclass(frozen=True, slots=True)
class Report:
    policy_sha256: str
    outbox_head_sha256: str
    journal_audit_sha256: str
    export_sha256: str
    matched_order_id: int | None
    declared_entry_quantity: int
    journal_entry_quantity: int
    pending_event: Event | None
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "OPERATOR_REVIEWED_DEMO_HISTORY_PROPOSAL_ONLY"
    establishes_complete_provider_history: bool = False
    authorizes_orders: bool = False
    authorizes_retry: bool = False


def verify_prefix(path: Path, c: Campaign, approval: Claim, reviewer: TrustKey,
                  observer: TrustKey, state: State, audit: Audit) -> None:
    """Prove the transported reservation is still in the actual journal chain."""
    if state.attempt is None:
        raise ValueError("no transported reservation")
    t = state.attempt.ticket
    db = _connect(path)
    try:
        db.execute("BEGIN")
        local, heads = _read(db, c, approval, reviewer, observer)
        if local.enrolled is None or local.head != audit.head_sha256:
            raise ValueError("protected journal changed")
        if t.journal_head_sha256 not in heads:
            raise ValueError("transported reservation fork")
        ordinal = heads.index(t.journal_head_sha256)
        row = db.execute("SELECT event FROM events WHERE seq=?", (ordinal,)).fetchone()
        if row is None or stable_hash(Event(**json.loads(row[0]))) != t.event_sha256:
            raise ValueError("transported journal event mismatch")
    finally:
        db.close()


def evaluate(p: Policy, c: Campaign, a: Audit, state: State, export: Export,
             proof: Claim, observer: TrustKey, now_ms: int) -> Report:
    if (p.environment != "DEMO" or state.attempt is None
            or export.account_id != p.account_id or observer.key_id != p.observer_key
            or p.campaign_sha256 != stable_hash(c) or a.campaign_sha256 != stable_hash(c)
            or export.starts_ms != c.starts_ms
            or not state.attempt.started_ms <= export.observed_ms <= proof.signed_ms <= now_ms):
        raise ValueError("history scope")
    verify(proof, observer, "apex-demo-account-history", "PAPER_OBSERVER",
           stable_hash((stable_hash(p), state.head_sha256, a.report_sha256, export)))
    fields = (a.campaign_sha256, a.sequence, a.head_sha256, a.orders, a.fills, a.frames,
              a.open_micro, a.reserved_entry_micro, a.peak_reserved_micro, a.frozen,
              a.status, a.checkpoint_verified)
    if a.report_sha256 != stable_hash(("apex-paper-audit-v1", fields)):
        raise ValueError("journal audit integrity")
    t = state.attempt.ticket
    m = next((m for m in p.mappings if m.venue_symbol == t.order.venue_symbol), None)
    if m is None:
        raise ValueError("history mapping missing")
    expected_id = state.outcome.venue_order_id if state.outcome else None
    candidates = [o for o in export.orders if o.client_id == t.order.client_id
                  or (expected_id is not None and o.order_id == expected_id)]
    reasons = set()
    if not export.complete:
        reasons.add("DECLARED_HISTORY_INCOMPLETE")
    if not a.checkpoint_verified:
        reasons.add("FRESH_JOURNAL_CHECKPOINT_REQUIRED")
    if a.frozen:
        reasons.add("JOURNAL_FROZEN_OPERATOR_RECONCILIATION")
    matched = None
    qty = recorded_qty = 0
    event = None
    if len(candidates) != 1:
        reasons.add("ORDER_IDENTITY_NOT_UNIQUELY_VISIBLE")
    else:
        o = candidates[0]
        if (o.side != t.order.side or o.quantity != 1 or o.contract_id != m.contract_id
                or o.limit_ticks != t.order.limit_ticks
                or (expected_id is not None and expected_id != o.order_id)
                or (o.client_id is not None and o.client_id != t.order.client_id)):
            reasons.add("DECLARED_ORDER_MISMATCH")
        else:
            matched = o.order_id
            fs = tuple(f for f in export.fills if f.order_id == o.order_id)
            qty = sum(f.quantity for f in fs)
            if (len(export.orders) != 1 or len(fs) != len(export.fills)):
                reasons.add("OTHER_ACCOUNT_ACTIVITY_REQUIRES_RECONCILIATION")
            if (qty > 1 or any(f.contract_id != m.contract_id or f.side != o.side
                               or f.executed_ms < state.attempt.started_ms
                               or o.side*(f.price_ticks-o.limit_ticks) > 0 for f in fs)):
                reasons.add("DECLARED_FILL_RISK_OR_LIMIT_VIOLATION")
            if (o.status == "Filled") != (qty == 1):
                reasons.add("FILL_COMPLETENESS_OR_ORDER_STATUS_MISMATCH")
            # The initial shadow reservation intentionally has no broker identity.
            # Only the exact protected order can become acknowledged.
            journal_orders = [x for x in a.orders if x.leg == "ENTRY" and (
                x.venue_order == str(o.order_id) or
                (x.state == "RESERVED" and x.venue_order is None))]
            if len(journal_orders) != 1 or len(a.orders) != 1:
                reasons.add("JOURNAL_ORDER_SCOPE_UNRESOLVED")
            else:
                jo = journal_orders[0]
                i = next(x for x in c.intents if x.identity == jo.intent)
                if (i.symbol != m.symbol or i.side != o.side or jo.quantity != 1
                        or jo.reserved_ms > state.attempt.started_ms):
                    reasons.add("JOURNAL_INTENT_MISMATCH")
                observed = tuple(f for f in a.fills if f.leg == "ENTRY" and f.intent == jo.intent)
                recorded_qty = sum(f.quantity for f in observed)
                fm = {f.identity: f for f in fs}
                for f in observed:
                    ext = fm.get(f.fill_id)
                    if (ext is None or (f.side, f.quantity, f.price_ticks, f.fee_cents,
                                       f.executed_ms, f.order_id) != (
                                           ext.side, ext.quantity, ext.price_ticks,
                                           ext.fee_cents, ext.executed_ms, str(ext.order_id))):
                        reasons.add("DECLARED_VERSUS_JOURNAL_FILL_MISMATCH")
                if not reasons:
                    base = (stable_hash(c), a.sequence+1, a.head_sha256)
                    # Never infer cancellation or rejection. Those require a
                    # separate operator-controlled recovery workflow.
                    if jo.state == "RESERVED" and o.status in ("Working", "Filled"):
                        event = Event(*base, "ACK", jo.identity, jo.intent, "ENTRY", 1,
                                      now_ms, venue_order=str(o.order_id))
                    elif jo.state == "ACKED" and qty == 1 and not recorded_qty:
                        external = fs[0]
                        event = Event(*base, "FILL", jo.identity, jo.intent, "ENTRY", 1,
                                      now_ms, str(o.order_id), external.identity,
                                      external.executed_ms, external.price_ticks, external.fee_cents)
                    elif o.status in ("Canceled", "Rejected", "Expired", "Unknown"):
                        reasons.add("OPERATOR_TERMINAL_OR_UNKNOWN_STATUS_REVIEW")
    disposition = ("PROPOSE_NEXT_SIGNED_OBSERVATION" if event else
                   "NO_AUTOMATIC_ACTION_RECONCILE_WITH_OPERATOR")
    raw = (stable_hash(p), state.head_sha256, a.report_sha256, stable_hash(export),
           matched, qty, recorded_qty, event, tuple(sorted(reasons)), disposition)
    return Report(*raw, stable_hash(("apex-demo-history-bridge-v1", raw)))
