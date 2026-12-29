"""Supervised demo recovery: one durable action per fresh broker observation.

Never synthesize an opposite-side market order. A provider response is not a
postcondition. A crashed/ambiguous journal is frozen until operator reconciliation.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, verify
from .apex_demo_outbox import State
from .apex_futures import integer
from .apex_paper_lifecycle import GENESIS, _connect
from .apex_tradovate_transport import Response, TransportFailure
from .apex_venue_types import Policy, Probe, blockers
from .provenance import canonical_json, stable_hash

WORKING = frozenset(("Working", "Accepted", "PendingNew", "Suspended", "PartiallyFilled"))
MAX_ACTIONS = 8


@dataclass(frozen=True, slots=True)
class Owned:
    order_id: int
    role: str
    client_id: str | None

    def __post_init__(self) -> None:
        integer(self.order_id, 1, 2**63-1)
        if self.role not in ("ENTRY", "STOP", "TARGET"):
            raise ValueError("ownership role")


@dataclass(frozen=True, slots=True)
class Grant:
    policy_sha256: str
    outbox_head_sha256: str
    contract_id: int
    owned: tuple[Owned, ...]
    observed_ms: int
    deadline_ms: int
    expires_ms: int
    native_liquidation_evidence_sha256: str | None

    def __post_init__(self) -> None:
        digest(self.policy_sha256)
        digest(self.outbox_head_sha256)
        integer(self.contract_id, 1, 2**63-1)
        integer(self.observed_ms, 1, MAX_MS-1)
        integer(self.deadline_ms, self.observed_ms, MAX_MS-1)
        integer(self.expires_ms, self.deadline_ms+1, MAX_MS)
        if (not 1 <= len(self.owned) <= 3 or self.owned[0].role != "ENTRY"
                or len({x.role for x in self.owned}) != len(self.owned)
                or len({x.order_id for x in self.owned}) != len(self.owned)):
            raise ValueError("explicit unique owned roster")
        if self.native_liquidation_evidence_sha256 is not None:
            digest(self.native_liquidation_evidence_sha256)


@dataclass(frozen=True, slots=True)
class Decision:
    kind: str
    target: int | None
    reason: str
    observation_sha256: str
    grant_sha256: str
    authorizes_live_orders: bool = False


def validate(p: Policy, state: State, g: Grant, claim: Claim, reviewer: TrustKey) -> None:
    if (p.environment != "DEMO" or state.attempt is None
            or g.policy_sha256 != stable_hash(p) or state.head_sha256 != g.outbox_head_sha256
            or reviewer.key_id != p.reviewer_key
            or not state.attempt.started_ms <= g.observed_ms <= claim.signed_ms
            < g.expires_ms <= p.expires_ms):
        raise ValueError("recovery grant scope")
    ticket = state.attempt.ticket
    mapping = next((m for m in p.mappings if m.venue_symbol == ticket.order.venue_symbol), None)
    parent = g.owned[0]
    response_id = state.outcome.venue_order_id if state.outcome else None
    if (mapping is None or mapping.contract_id != g.contract_id
            or parent.client_id != ticket.order.client_id
            or (response_id is not None and parent.order_id != response_id)
            or (len(g.owned) > 1 and state.attempt.bracket is None)):
        raise ValueError("recovery grant parent identity")
    verify(claim, reviewer, "apex-demo-management-grant", "ACCOUNT_REVIEWER", stable_hash(g))


def decide(p: Policy, state: State, g: Grant, gc: Claim, reviewer: TrustKey,
           probe: Probe, pc: Claim, observer: TrustKey, now: int, *, halt: bool) -> Decision:
    validate(p, state, g, gc, reviewer)
    if observer.key_id != p.observer_key or observer.public_hex == reviewer.public_hex:
        raise ValueError("independent observation required")
    verify(pc, observer, "apex-venue-observation", "PAPER_OBSERVER", probe.report_sha256)
    if not (max(gc.signed_ms, g.observed_ms) <= probe.started_ms <= probe.observed_ms
            <= pc.signed_ms <= now):
        raise ValueError("management observation chronology")

    def result(kind: str, reason: str, target: int | None = None) -> Decision:
        return Decision(kind, target, reason, probe.report_sha256, stable_hash(g))

    if not now < g.expires_ms:
        return result("OPERATOR", "GRANT_EXPIRED")
    reasons = blockers(p, probe, now, flat=False)
    if reasons:
        return result("OPERATOR", ",".join(reasons))
    if state.attempt is None:
        raise ValueError("missing attempt")
    parent_side = state.attempt.ticket.order.side
    roster = {x.order_id: x for x in g.owned}
    visible = {x.order_id: x for x in probe.orders}
    for identity, owned in roster.items():
        row = visible.get(identity)
        if (row is None or row.contract_id != g.contract_id
                or row.side != (parent_side if owned.role == "ENTRY" else -parent_side)
                or row.client_id != owned.client_id):
            return result("OPERATOR", "OWNERSHIP_MISSING_OR_CONFLICTING")
    active = [x for x in probe.orders if not x.terminal]
    if any(x.order_id not in roster or x.state not in WORKING for x in active):
        return result("OPERATOR", "UNOWNED_OR_UNKNOWN_WORKING_ORDER")
    if any(x.net and x.contract_id != g.contract_id for x in probe.positions):
        return result("OPERATOR", "UNRELATED_OPEN_POSITION")
    net = next((x.net for x in probe.positions if x.contract_id == g.contract_id), 0)
    if net not in (0, parent_side):
        return result("OPERATOR", "POSITION_EXCEEDS_CANARY_SCOPE")
    if not halt and now < g.deadline_ms:
        return result("MONITOR", "BEFORE_RECOVERY_DEADLINE")
    if net:
        if g.native_liquidation_evidence_sha256 is None:
            return result("OPERATOR", "NATIVE_LIQUIDATION_NOT_INDEPENDENTLY_ADMITTED")
        # Do not remove protection before flattening. The dedicated demo account
        # must have demonstrated provider-side cancel-and-liquidate semantics.
        return result("LIQUIDATE", "HALT_OR_DEADLINE_OPEN_POSITION", g.contract_id)
    if active:
        # Parent first. A fresh state is mandatory after each request.
        target = next(x.order_id for x in g.owned if x.order_id in {a.order_id for a in active})
        return result("CANCEL", "HALT_OR_DEADLINE_FLAT_WORKING_ORDER", target)
    return result("FLAT_OBSERVED", "NO_VISIBLE_OPEN_POSITION_OR_WORKING_ORDER")


@dataclass(frozen=True, slots=True)
class Action:
    decision: Decision
    started_ms: int


@dataclass(frozen=True, slots=True)
class Receipt:
    outcome: str
    observed_ms: int
    response_sha256: str | None

    def __post_init__(self) -> None:
        if self.outcome not in ("RESPONSE_UNCONFIRMED", "AMBIGUOUS", "NOT_SENT_EXPIRED"):
            raise ValueError("recovery outcome")
        integer(self.observed_ms, 1, MAX_MS)
        if self.response_sha256 is not None:
            digest(self.response_sha256)
        if (self.outcome == "RESPONSE_UNCONFIRMED") != (self.response_sha256 is not None):
            raise ValueError("recovery response digest")


@dataclass(frozen=True, slots=True)
class History:
    head: str
    actions: tuple[Action, ...]
    receipts: tuple[Receipt, ...]


def initialize(path: Path, g: Grant) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE scope(pin TEXT NOT NULL)")
        db.execute("INSERT INTO scope VALUES (?)", (stable_hash(g),))
        db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY, payload TEXT, head TEXT)")
        db.execute("COMMIT")
    finally:
        db.close()


def _read(db: object, g: Grant) -> History:
    # sqlite connection is passed by the local transaction owner.
    import sqlite3
    if not isinstance(db, sqlite3.Connection):
        raise ValueError("management connection")
    if db.execute("SELECT pin FROM scope").fetchall() != [(stable_hash(g),)]:
        raise ValueError("management ledger scope")
    rows = db.execute("SELECT seq,payload,head FROM events ORDER BY seq LIMIT ?",
                      (2*MAX_ACTIONS+1,)).fetchall()
    if len(rows) > 2*MAX_ACTIONS:
        raise ValueError("management ledger bound")
    head = GENESIS
    actions: list[Action] = []
    receipts: list[Receipt] = []
    for i, (seq, raw, pinned) in enumerate(rows, 1):
        if seq != i or len(raw) > 8192:
            raise ValueError("management ledger sequence or row bound")
        obj = json.loads(raw)
        event: Action | Receipt
        if i % 2:
            d = Decision(**obj["decision"])
            event = Action(d, integer(obj["started_ms"], 1, MAX_MS))
            if (d.kind not in ("CANCEL", "LIQUIDATE") or d.authorizes_live_orders
                    or d.grant_sha256 != stable_hash(g)
                    or not g.observed_ms <= event.started_ms < g.expires_ms
                    or (d.kind == "CANCEL" and d.target not in {x.order_id for x in g.owned})
                    or (d.kind == "LIQUIDATE" and d.target != g.contract_id)
                    or any((a.decision.kind, a.decision.target) == (d.kind, d.target)
                           for a in actions)):
                raise ValueError("management action scope")
            digest(d.observation_sha256)
            actions.append(event)
        else:
            receipt = Receipt(**obj)
            if receipt.observed_ms < actions[-1].started_ms:
                raise ValueError("recovery receipt chronology")
            receipts.append(receipt)
            event = receipt
        if raw != canonical_json(event):
            raise ValueError("management ledger encoding")
        head = stable_hash(("apex-management-v1", head, i, event))
        if head != pinned:
            raise ValueError("management ledger integrity")
    return History(head, tuple(actions), tuple(receipts))


def inspect(path: Path, g: Grant, expected_head: str | None) -> History:
    db = _connect(path)
    try:
        db.execute("BEGIN")
        report = _read(db, g)
        if expected_head is not None and report.head != expected_head:
            raise ValueError("management checkpoint mismatch")
        return report
    finally:
        db.close()


def _append(db: object, h: History, event: Action | Receipt) -> str:
    import sqlite3
    if not isinstance(db, sqlite3.Connection):
        raise ValueError("management connection")
    seq = len(h.actions)+len(h.receipts)+1
    head = stable_hash(("apex-management-v1", h.head, seq, event))
    db.execute("INSERT INTO events VALUES (?,?,?)", (seq, canonical_json(event), head))
    return head


def dispatch(path: Path, p: Policy, state: State, g: Grant, gc: Claim, reviewer: TrustKey,
             probe: Probe, pc: Claim, observer: TrustKey, expected_head: str,
             clock: Callable[[], int], halt: bool, sender: Callable[[Decision], Response]
             ) -> tuple[Decision, History]:
    now = integer(clock(), 1, MAX_MS)
    decision = decide(p, state, g, gc, reviewer, probe, pc, observer, now, halt=halt)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        h = _read(db, g)
        if h.head != expected_head:
            raise ValueError("management checkpoint mismatch")
        if len(h.actions) != len(h.receipts):
            raise ValueError("crashed management send: operator reconciliation required")
        if h.receipts:
            previous = h.actions[-1].decision
            receipt = h.receipts[-1]
            if receipt.outcome != "RESPONSE_UNCONFIRMED" or probe.started_ms <= receipt.observed_ms:
                raise ValueError("fresh post-action evidence or operator reconciliation required")
            if previous.kind == "CANCEL":
                if not any(x.order_id == previous.target and x.terminal for x in probe.orders):
                    raise ValueError("cancellation not yet confirmed")
            elif any(x.net for x in probe.positions):
                raise ValueError("liquidation not yet confirmed")
        if decision.kind not in ("CANCEL", "LIQUIDATE"):
            return decision, h
        if len(h.actions) >= MAX_ACTIONS or any(
            (a.decision.kind, a.decision.target) == (decision.kind, decision.target)
            for a in h.actions
        ):
            raise ValueError("action already attempted; never retry")
        action = Action(decision, now)
        started = _append(db, h, action)
        db.execute("COMMIT")
    finally:
        db.close()
    after = integer(clock(), now, MAX_MS)
    if after >= g.expires_ms or blockers(p, probe, after, flat=False):
        receipt = Receipt("NOT_SENT_EXPIRED", after, None)
    else:
        try:
            response = sender(decision)
        except TransportFailure:
            receipt = Receipt("AMBIGUOUS", integer(clock(), after, MAX_MS), None)
        else:
            receipt = Receipt("RESPONSE_UNCONFIRMED", integer(clock(), after, MAX_MS),
                              response.sha256)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        h = _read(db, g)
        if h.head != started or len(h.actions) != len(h.receipts)+1:
            raise ValueError("management completion CAS")
        head = _append(db, h, receipt)
        db.execute("COMMIT")
        return decision, History(head, h.actions, (*h.receipts, receipt))
    finally:
        db.close()
