"""Signed, crash-consistent paper-order event journal; never transmits orders.

The ledger records human-supervised intent and independently normalized venue
observations. Reservation is not send permission. Ambiguity freezes new risk
for this campaign permanently; external reconciliation and a new campaign are
required to resume. A separately retained checkpoint detects local rollback.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import Contract, identifier, integer
from .apex_gate_types import PREFIX, Admission, Enrolled, parse_admission, parse_enrollment
from .apex_paper_evidence import Intent, PaperFill
from .provenance import canonical_json, stable_hash

GENESIS = "0"*64
MAX_EVENTS = 4096
KINDS = ("RESERVE", "ACK", "FILL", "CANCEL_REQUEST", "CANCELLED", "REJECTED", "AMBIGUOUS")


@dataclass(frozen=True, slots=True)
class Campaign:
    identity: str
    account: str
    venue: str
    environment: str
    seal_sha256: str
    strategy_sha256: str
    starts_ms: int
    expires_ms: int
    max_gross_micro: int
    contracts: tuple[Contract, ...]
    intents: tuple[Intent, ...]

    def __post_init__(self) -> None:
        for value in (self.identity, self.account, self.venue):
            identifier(value)
        if self.environment != "PAPER":
            raise ValueError("paper only")
        digest(self.seal_sha256)
        digest(self.strategy_sha256)
        integer(self.starts_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.starts_ms+1, MAX_MS)
        integer(self.max_gross_micro, 1, 10000)
        contracts = {c.symbol: c for c in self.contracts}
        if (not 1 <= len(self.intents) <= 512 or len(contracts) != len(self.contracts)
                or len({i.identity for i in self.intents}) != len(self.intents)
                or any(i.symbol not in contracts or contracts[i.symbol].root != i.root
                       or not contracts[i.symbol].start_ms <= i.created_ms < i.expires_ms
                       <= contracts[i.symbol].end_ms
                       or not self.starts_ms <= i.created_ms < i.expires_ms <= self.expires_ms
                       for i in self.intents)):
            raise ValueError("intent/contract lifecycle")


@dataclass(frozen=True, slots=True)
class Event:
    campaign_sha256: str
    sequence: int
    parent_sha256: str
    kind: str
    order: str
    intent: str
    leg: str
    quantity: int
    observed_ms: int
    venue_order: str | None = None
    fill_id: str | None = None
    executed_ms: int | None = None
    price_ticks: int | None = None
    fee_cents: int | None = None

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        digest(self.parent_sha256)
        integer(self.sequence, 1, MAX_EVENTS)
        if self.kind not in KINDS or self.leg not in ("ENTRY", "EXIT"):
            raise ValueError("event kind/leg")
        identifier(self.order)
        identifier(self.intent)
        integer(self.quantity, 1, 1000)
        integer(self.observed_ms, 1, MAX_MS)
        if self.venue_order is not None:
            identifier(self.venue_order)
        if self.kind == "FILL":
            if self.fill_id is None or self.venue_order is None:
                raise ValueError("fill identity")
            identifier(self.fill_id)
            integer(self.executed_ms, 1, self.observed_ms)
            integer(self.price_ticks, 1, 10_000_000)
            integer(self.fee_cents, 0, 100_000_000)
        elif any(v is not None for v in (self.fill_id, self.executed_ms,
                                          self.price_ticks, self.fee_cents)):
            raise ValueError("non-fill payload")


@dataclass(frozen=True, slots=True)
class Order:
    identity: str
    intent: str
    leg: str
    quantity: int
    filled: int
    state: str
    venue_order: str | None
    reserved_ms: int

    @property
    def working(self) -> int:
        return self.quantity-self.filled if self.state not in (
            "FILLED", "CANCELLED", "REJECTED") else 0


@dataclass(frozen=True, slots=True)
class Checkpoint:
    campaign_sha256: str
    sequence: int
    head_sha256: str

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        integer(self.sequence, 0, MAX_EVENTS)
        digest(self.head_sha256)


@dataclass(frozen=True, slots=True)
class Frame:
    observed_ms: int
    acknowledged_working: int
    unacknowledged: int


@dataclass(frozen=True, slots=True)
class Audit:
    campaign_sha256: str
    sequence: int
    head_sha256: str
    orders: tuple[Order, ...]
    fills: tuple[PaperFill, ...]
    frames: tuple[Frame, ...]
    open_micro: int
    reserved_entry_micro: int
    peak_reserved_micro: int
    frozen: bool
    status: str
    checkpoint_verified: bool
    report_sha256: str
    authority: str = "PAPER_SHADOW_JOURNAL_ONLY"
    verifies_venue_connection: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


class _State:
    def __init__(self, campaign: Campaign, approval_ms: int) -> None:
        self.campaign = campaign
        self.pin = stable_hash(campaign)
        self.orders: dict[str, Order] = {}
        self.intents = {i.identity: i for i in campaign.intents}
        self.fills: list[PaperFill] = []
        self.frames: list[Frame] = []
        self.fill_ids: set[str] = set()
        self.venue_ids: set[str] = set()
        self.entered = dict.fromkeys(self.intents, 0)
        self.exited = dict.fromkeys(self.intents, 0)
        self.last_execution = dict.fromkeys(self.intents, 0)
        self.frozen = False
        self.peak = 0
        self.last_ms = campaign.starts_ms
        self.last_signed_ms = approval_ms
        self.head = GENESIS
        self.sequence = 0
        self.enrolled: Enrolled | None = None

    def exposures(self) -> tuple[int, int]:
        factor = {i.identity: 1 if i.root.startswith("M") else 10
                  for i in self.campaign.intents}
        opened = sum((self.entered[i]-self.exited[i])*factor[i] for i in self.intents)
        reserved = sum(o.working*factor[o.intent] for o in self.orders.values()
                       if o.leg == "ENTRY")
        return opened, reserved

    def apply(self, e: Event, claim: Claim, reviewer: TrustKey, observer: TrustKey) -> None:
        if (e.campaign_sha256 != self.pin or e.sequence != self.sequence+1
                or e.parent_sha256 != self.head or e.intent not in self.intents
                or e.observed_ms < self.last_ms or claim.signed_ms < self.last_signed_ms
                or e.observed_ms > claim.signed_ms):
            raise ValueError("event chain, scope or chronology")
        role = reviewer if e.kind in ("RESERVE", "CANCEL_REQUEST") else observer
        verify(claim, role, "apex-paper-order-event", role.role, stable_hash(e))
        intent = self.intents[e.intent]
        old = self.orders.get(e.order)
        if e.kind == "RESERVE":
            contract = next(c for c in self.campaign.contracts if c.symbol == intent.symbol)
            if (old is not None or e.venue_order is not None
                    or not intent.created_ms <= e.observed_ms <= claim.signed_ms < contract.end_ms
                    or (e.leg == "ENTRY" and (self.frozen
                        or claim.signed_ms >= intent.expires_ms))):
                raise ValueError("reservation forbidden or expired")
            working = sum(o.working for o in self.orders.values()
                          if o.intent == e.intent and o.leg == e.leg)
            if e.leg == "ENTRY":
                if self.entered[e.intent]+working+e.quantity > intent.quantity:
                    raise ValueError("intent entry limit")
                opened, reserved = self.exposures()
                factor = 1 if intent.root.startswith("M") else 10
                if opened+reserved+e.quantity*factor > self.campaign.max_gross_micro:
                    raise ValueError("gross reservation limit")
            elif e.quantity+working > self.entered[e.intent]-self.exited[e.intent]:
                raise ValueError("exit would exceed filled position")
            self.orders[e.order] = Order(e.order, e.intent, e.leg, e.quantity, 0,
                                         "RESERVED", None, e.observed_ms)
        else:
            if old is None or (old.intent, old.leg) != (e.intent, e.leg) or not old.working:
                raise ValueError("unknown or terminal order")
            if e.kind != "FILL" and e.quantity != old.quantity:
                raise ValueError("order quantity mismatch")
            if e.kind == "ACK":
                if (old.state != "RESERVED" or e.venue_order is None
                        or e.venue_order in self.venue_ids):
                    raise ValueError("ambiguous acknowledgement")
                self.venue_ids.add(e.venue_order)
                self.orders[e.order] = replace(old, state="ACKED", venue_order=e.venue_order)
            elif e.kind == "AMBIGUOUS":
                if e.venue_order != old.venue_order:
                    raise ValueError("ambiguity identity mismatch")
                self.frozen = True
                # Preserve working quantity and existing order state; venue
                # acknowledgements and fills may still arrive after the freeze.
            elif e.kind == "CANCEL_REQUEST":
                if old.state != "ACKED" or e.venue_order != old.venue_order:
                    raise ValueError("cancel request state")
                self.orders[e.order] = replace(old, state="CANCEL_PENDING")
            elif e.kind == "CANCELLED":
                if old.state != "CANCEL_PENDING" or e.venue_order != old.venue_order:
                    raise ValueError("unconfirmed cancellation")
                self.orders[e.order] = replace(old, state="CANCELLED")
            elif e.kind == "REJECTED":
                if old.state != "RESERVED" or old.filled or e.venue_order is not None:
                    raise ValueError("rejection state")
                self.orders[e.order] = replace(old, state="REJECTED")
            elif e.kind == "FILL":
                if (old.state not in ("ACKED", "CANCEL_PENDING")
                        or e.venue_order != old.venue_order or e.quantity > old.working
                        or e.fill_id is None or e.fill_id in self.fill_ids
                        or e.executed_ms is None or e.executed_ms < old.reserved_ms
                        or e.executed_ms <= self.last_execution[e.intent]
                        or e.price_ticks is None or e.fee_cents is None
                        or e.venue_order is None):
                    raise ValueError("fill identity, state or size")
                if e.leg == "ENTRY":
                    self.entered[e.intent] += e.quantity
                else:
                    if self.exited[e.intent]+e.quantity > self.entered[e.intent]:
                        raise ValueError("exit would flip position")
                    self.exited[e.intent] += e.quantity
                self.last_execution[e.intent] = e.executed_ms
                self.fill_ids.add(e.fill_id)
                self.fills.append(PaperFill(e.fill_id, e.venue_order, e.intent, e.leg,
                                            intent.side if e.leg == "ENTRY" else -intent.side,
                                            e.quantity, e.price_ticks, e.fee_cents,
                                            e.executed_ms, e.observed_ms))
                total = old.filled+e.quantity
                self.orders[e.order] = replace(old, filled=total,
                                               state="FILLED" if total == old.quantity
                                               else old.state)
                if (e.executed_ms >= intent.expires_ms or e.executed_ms >=
                        self.campaign.expires_ms
                        or e.executed_ms >= next(c.end_ms for c in self.campaign.contracts
                                                 if c.symbol == intent.symbol)):
                    self.frozen = True
        opened, reserved = self.exposures()
        self.peak = max(self.peak, opened+reserved)
        if opened+reserved > self.campaign.max_gross_micro:
            raise ValueError("gross invariant")
        self.sequence = e.sequence
        self.head = stable_hash(("apex-paper-event-v1", e, claim))
        self.last_ms = e.observed_ms
        self.last_signed_ms = claim.signed_ms
        self.frames.append(Frame(e.observed_ms,
                                 sum(o.working > 0 and o.venue_order is not None
                                     for o in self.orders.values()),
                                 sum(o.working > 0 and o.venue_order is None
                                     for o in self.orders.values())))


def _connect(path: Path) -> sqlite3.Connection:
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077:
        raise ValueError("private regular journal required")
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def _binding(campaign: Campaign, approval: Claim, reviewer: TrustKey, observer: TrustKey) -> str:
    distinct_keys(reviewer, observer)
    if observer.role != "PAPER_OBSERVER" or approval.signed_ms > campaign.starts_ms:
        raise ValueError("paper observer/approval")
    verify(approval, reviewer, "apex-paper-campaign", "ACCOUNT_REVIEWER",
           stable_hash(campaign))
    return stable_hash((campaign, approval, reviewer, observer))


def initialize(path: Path, campaign: Campaign, approval: Claim,
               reviewer: TrustKey, observer: TrustKey, *,
               enrollment: Enrolled | None = None) -> None:
    binding = _binding(campaign, approval, reviewer, observer)
    if campaign.identity.startswith(PREFIX) != (enrollment is not None):
        raise ValueError("protected campaign requires signed gate enrollment")
    if enrollment is not None:
        enrollment.validate(stable_hash(campaign), campaign.starts_ms, reviewer, observer)
        binding = stable_hash(("apex-gated-header-v1", binding, enrollment))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE header(binding TEXT NOT NULL)")
        db.execute("INSERT INTO header VALUES (?)", (binding,))
        db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY, event TEXT NOT NULL,"
                   " claim TEXT NOT NULL, digest TEXT NOT NULL)")
        if enrollment is not None:
            db.execute("CREATE TABLE enrollment(payload TEXT NOT NULL)")
            db.execute("INSERT INTO enrollment VALUES (?)", (canonical_json(enrollment),))
            db.execute("CREATE TABLE admission(seq INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("COMMIT")
    finally:
        db.close()


def _apply_admission(state: _State, event: Event, claim: Claim, reviewer: TrustKey,
                     observer: TrustKey, proof: Admission | None) -> None:
    if state.enrolled is None or event.kind != "RESERVE" or event.leg != "ENTRY":
        if proof is not None:
            raise ValueError("proof outside protected entry")
        state.apply(event, claim, reviewer, observer)
        return
    if proof is None or event.intent not in state.intents:
        raise ValueError("mandatory entry gate proof missing")
    intent = state.intents[event.intent]
    micro = event.quantity*(1 if intent.root.startswith("M") else 10)
    proof.validate(state.enrolled, reviewer, observer, _report(state, True).report_sha256,
                   stable_hash(event), event.observed_ms, claim.signed_ms, micro)
    state.apply(event, claim, reviewer, observer)
    # Bind the proof into the checkpoint chain, not just an auxiliary table.
    state.head = stable_hash(("apex-protected-entry-v1", state.head, proof))


def _read(db: sqlite3.Connection, campaign: Campaign, approval: Claim,
          reviewer: TrustKey, observer: TrustKey) -> tuple[_State, tuple[str, ...]]:
    binding = _binding(campaign, approval, reviewer, observer)
    state = _State(campaign, approval.signed_ms)
    proofs: dict[int, Admission] = {}
    if campaign.identity.startswith(PREFIX):
        rows = db.execute("SELECT payload FROM enrollment LIMIT 2").fetchall()
        if len(rows) != 1 or len(rows[0][0]) > 16384:
            raise ValueError("protected enrollment missing or oversized")
        state.enrolled = parse_enrollment(rows[0][0])
        state.enrolled.validate(state.pin, campaign.starts_ms, reviewer, observer)
        binding = stable_hash(("apex-gated-header-v1", binding, state.enrolled))
        proof_rows = db.execute("SELECT seq,payload FROM admission LIMIT ?",
                                (MAX_EVENTS+1,)).fetchall()
        if len(proof_rows) > MAX_EVENTS:
            raise ValueError("admission count")
        for seq, payload in proof_rows:
            if len(payload) > 16384:
                raise ValueError("admission size")
            proofs[seq] = parse_admission(payload)
    if db.execute("SELECT binding FROM header").fetchall() != [(binding,)]:
        raise ValueError("journal binding")
    heads = [GENESIS]
    rows = db.execute("SELECT seq,event,claim,digest FROM events ORDER BY seq LIMIT ?",
                      (MAX_EVENTS+1,)).fetchall()
    if len(rows) > MAX_EVENTS:
        raise ValueError("event bound")
    for seq, raw_event, raw_claim, head in rows:
        if len(raw_event) > 4096 or len(raw_claim) > 4096:
            raise ValueError("event size bound")
        event = Event(**json.loads(raw_event))
        claim = Claim(**json.loads(raw_claim))
        _apply_admission(state, event, claim, reviewer, observer, proofs.pop(seq, None))
        if (seq != state.sequence or head != state.head or raw_event != canonical_json(event)
                or raw_claim != canonical_json(claim)):
            raise ValueError("journal tampering")
        heads.append(head)
    if proofs:
        raise ValueError("orphan admission")
    return state, tuple(heads)


def _checkpoint(state: _State, heads: tuple[str, ...], point: Checkpoint | None,
                point_claim: Claim | None, observer: TrustKey) -> bool:
    if point is None and point_claim is None:
        return False
    if point is None or point_claim is None or point.campaign_sha256 != state.pin:
        raise ValueError("checkpoint scope")
    verify(point_claim, observer, "apex-paper-order-checkpoint", "PAPER_OBSERVER",
           stable_hash(point))
    if point.sequence >= len(heads) or heads[point.sequence] != point.head_sha256:
        raise ValueError("checkpoint rollback or fork")
    if point.sequence == state.sequence and point_claim.signed_ms < state.last_signed_ms:
        raise ValueError("checkpoint chronology")
    return point.sequence == state.sequence


def _report(state: _State, checkpoint_verified: bool) -> Audit:
    opened, reserved = state.exposures()
    orders = tuple(sorted(state.orders.values(), key=lambda o: o.identity))
    if state.frozen:
        status = "FROZEN_RECONCILE"
    elif opened or any(o.working for o in orders):
        status = "OUTSTANDING_RISK"
    elif not state.fills:
        status = "NO_FILLS"
    else:
        status = "LOCALLY_FLAT_REQUIRES_VENUE_RECONCILIATION"
    values = (state.pin, state.sequence, state.head, orders, tuple(state.fills),
              tuple(state.frames), opened,
              reserved, state.peak, state.frozen, status, checkpoint_verified)
    return Audit(*values, stable_hash(("apex-paper-audit-v1", values)))


def audit(path: Path, campaign: Campaign, approval: Claim, reviewer: TrustKey,
          observer: TrustKey, point: Checkpoint | None = None,
          point_claim: Claim | None = None) -> Audit:
    db = _connect(path)
    try:
        db.execute("BEGIN")
        state, heads = _read(db, campaign, approval, reviewer, observer)
        checked = _checkpoint(state, heads, point, point_claim, observer)
        db.execute("COMMIT")
        return _report(state, checked)
    finally:
        db.close()


@dataclass(frozen=True, slots=True)
class EntryGuard:
    """Opt-in compare-and-swap for a reviewed shadow reservation."""
    audit_sha256: str
    expires_ms: int

    def __post_init__(self) -> None:
        digest(self.audit_sha256)
        integer(self.expires_ms, 1, MAX_MS)


def append(path: Path, campaign: Campaign, approval: Claim, reviewer: TrustKey,
           observer: TrustKey, event: Event, claim: Claim, now_ms: int,
           point: Checkpoint | None = None, point_claim: Claim | None = None, *,
           guard: EntryGuard | None = None, clock_ms: Callable[[], int] | None = None,
           admission: Admission | None = None) -> Audit:
    integer(now_ms, 1, MAX_MS)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        state, heads = _read(db, campaign, approval, reviewer, observer)
        checked = _checkpoint(state, heads, point, point_claim, observer)
        protected_entry = (state.enrolled is not None and event.kind == "RESERVE"
                           and event.leg == "ENTRY")
        if protected_entry:
            if admission is None or guard is None:
                raise ValueError("mandatory protected entry gate")
            if guard.expires_ms > admission.ticket.expires_ms:
                guard = EntryGuard(guard.audit_sha256, admission.ticket.expires_ms)
        elif admission is not None:
            raise ValueError("admission outside protected entry")
        if guard is not None:
            if clock_ms is None or event.kind != "RESERVE" or event.leg != "ENTRY":
                raise ValueError("review guard scope")
            actual_ms = integer(clock_ms(), now_ms, MAX_MS)
            if (not checked or _report(state, checked).report_sha256 != guard.audit_sha256
                    or event.sequence != state.sequence+1 or actual_ms >= guard.expires_ms):
                raise ValueError("stale reviewed reservation")
            now_ms = actual_ms
        elif clock_ms is not None:
            raise ValueError("clock requires review guard")
        if event.sequence <= state.sequence:
            existing = db.execute("SELECT event,claim FROM events WHERE seq=?",
                                  (event.sequence,)).fetchone()
            if existing != (canonical_json(event), canonical_json(claim)):
                raise ValueError("occupied event sequence")
        else:
            if event.intent not in state.intents:
                raise ValueError("unknown intent")
            intent = state.intents[event.intent]
            contract = next(c for c in campaign.contracts if c.symbol == intent.symbol)
            if claim.signed_ms > now_ms or (event.kind == "RESERVE" and (
                    now_ms >= contract.end_ms or (event.leg == "ENTRY" and
                    now_ms >= intent.expires_ms))):
                raise ValueError("event future or reservation expired")
            _apply_admission(state, event, claim, reviewer, observer, admission)
            if admission is not None:
                db.execute("INSERT INTO admission VALUES (?,?)",
                           (event.sequence, canonical_json(admission)))
            checked = False  # prior checkpoint cannot certify the new head
            db.execute("INSERT INTO events VALUES (?,?,?,?)",
                       (event.sequence, canonical_json(event), canonical_json(claim), state.head))
        if guard is not None and (
            clock_ms is None or integer(clock_ms(), now_ms, MAX_MS) >= guard.expires_ms
        ):
            raise ValueError("review expired before commit")
        db.execute("COMMIT")
        return _report(state, checked)
    finally:
        db.close()
