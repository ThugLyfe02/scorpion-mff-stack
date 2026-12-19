"""One-attempt durable external demo outbox with ambiguous-send freeze.

Never automatically retransmit. A crash after the durable SENDING commit is
ambiguous even if no network request actually reached the venue.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, verify
from .apex_demo_admission import Ticket, parse_ticket, state_pin, validate_ticket
from .apex_demo_brackets import ApprovedBracket, Bracket
from .apex_futures import integer
from .apex_paper_lifecycle import GENESIS, _connect
from .apex_tradovate_transport import DemoOrder, Response, TransportFailure
from .apex_venue_types import Policy, Probe, binding, blockers
from .provenance import canonical_json, stable_hash


@dataclass(frozen=True, slots=True)
class Attempt:
    ticket: Ticket
    permit: Claim
    fresh_probe_sha256: str
    started_ms: int
    bracket: ApprovedBracket | None = None


@dataclass(frozen=True, slots=True)
class Outcome:
    attempt_sha256: str
    state: str
    observed_ms: int
    response_sha256: str | None
    venue_order_id: int | None

    def __post_init__(self) -> None:
        digest(self.attempt_sha256)
        integer(self.observed_ms, 1, MAX_MS)
        if self.state not in ("NOT_SENT_EXPIRED", "AMBIGUOUS", "RESPONSE_ORDER_ID_UNCONFIRMED"):
            raise ValueError("outbox state")
        if self.response_sha256 is not None:
            digest(self.response_sha256)
        if self.state == "RESPONSE_ORDER_ID_UNCONFIRMED":
            integer(self.venue_order_id, 1, 2**63-1)
            if self.response_sha256 is None:
                raise ValueError("missing response digest")
        elif self.venue_order_id is not None:
            raise ValueError("unexpected venue identity")


@dataclass(frozen=True, slots=True)
class State:
    binding_sha256: str
    head_sha256: str
    state: str
    attempt: Attempt | None
    outcome: Outcome | None
    authorizes_retry: bool = False
    authorizes_live_orders: bool = False


def initialize(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey]) -> None:
    if p.environment != "DEMO":
        raise ValueError("demo outbox only")
    pin = binding(p, seal, keys)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE header(binding TEXT NOT NULL)")
        db.execute("INSERT INTO header VALUES (?)", (pin,))
        db.execute("CREATE TABLE log(seq INTEGER PRIMARY KEY, payload TEXT NOT NULL,"
                   " head TEXT NOT NULL)")
        db.execute("COMMIT")
    finally:
        db.close()


def _attempt_payload(attempt: Attempt) -> dict[str, object]:
    data = asdict(attempt)
    if attempt.bracket is None:
        del data["bracket"]
    return data


def _attempt(raw: str) -> Attempt:
    obj = json.loads(raw)
    t = parse_ticket(canonical_json(obj["ticket"]))
    b = obj.get("bracket")
    bracket = ApprovedBracket(Bracket(**b["bracket"]), Claim(**b["claim"])) if b else None
    result = Attempt(t, Claim(**obj["permit"]), obj["fresh_probe_sha256"], obj["started_ms"],
                     bracket)
    if raw != canonical_json(_attempt_payload(result)):
        raise ValueError("outbox attempt encoding")
    return result


def _read_state(pin: str, p: Policy, reviewer: TrustKey, rows: list[tuple[int, str, str]]) -> State:
    if not rows:
        return State(pin, GENESIS, "EMPTY", None, None)
    if len(rows) > 2 or rows[0][0] != 1 or len(rows[0][1]) > 32768:
        raise ValueError("outbox row bound")
    attempt = _attempt(rows[0][1])
    validate_ticket(attempt.ticket, p, attempt.permit, reviewer, attempt.started_ms)
    if attempt.bracket is not None:
        attempt.bracket.validate(attempt.ticket, p, reviewer, attempt.started_ms)
    digest(attempt.fresh_probe_sha256)
    head = stable_hash(("apex-demo-outbox-attempt-v1", pin, _attempt_payload(attempt)))
    if head != rows[0][2]:
        raise ValueError("outbox attempt chain")
    if len(rows) == 1:
        return State(pin, head, "SENDING_UNKNOWN_NO_RETRY", attempt, None)
    if rows[1][0] != 2 or len(rows[1][1]) > 4096:
        raise ValueError("outbox outcome row")
    result = Outcome(**json.loads(rows[1][1]))
    if (rows[1][1] != canonical_json(result) or result.attempt_sha256 != head
            or result.observed_ms < attempt.started_ms):
        raise ValueError("outbox outcome scope")
    head = stable_hash(("apex-demo-outbox-outcome-v1", head, result))
    if head != rows[1][2]:
        raise ValueError("outbox outcome chain")
    return State(pin, head, result.state, attempt, result)


def read(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
         expected_head: str | None) -> State:
    pin = binding(p, seal, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN")
        if db.execute("SELECT binding FROM header").fetchall() != [(pin,)]:
            raise ValueError("outbox binding")
        result = _read_state(pin, p, keys[p.reviewer_key], db.execute(
            "SELECT seq,payload,head FROM log ORDER BY seq LIMIT 3").fetchall())
        if expected_head is not None and result.head_sha256 != expected_head:
            raise ValueError("independently retained outbox head mismatch")
        db.execute("COMMIT")
        return result
    finally:
        db.close()


def _start(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
           ticket: Ticket, permit: Claim, current: Probe, now_ms: int,
           expected_head: str, bracket: ApprovedBracket | None = None) -> State:
    pin = binding(p, seal, keys)
    reviewer = keys[p.reviewer_key]
    validate_ticket(ticket, p, permit, reviewer, now_ms)
    if (blockers(p, current, now_ms, flat=True)
            or state_pin(current) != ticket.broker_state_sha256
            or current.started_ms < permit.signed_ms):
        raise ValueError("fresh broker preflight changed or predates permit")
    if any(o.client_id == ticket.order.client_id for o in current.orders):
        raise ValueError("venue client ID already exists")
    if bracket is not None:
        bracket.validate(ticket, p, reviewer, now_ms)
        if current.started_ms < bracket.claim.signed_ms:
            raise ValueError("broker preflight predates bracket approval")
    attempt = Attempt(ticket, permit, current.report_sha256, now_ms, bracket)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT binding FROM header").fetchall() != [(pin,)]:
            raise ValueError("outbox binding")
        current_state = _read_state(pin, p, reviewer, db.execute(
            "SELECT seq,payload,head FROM log ORDER BY seq LIMIT 3").fetchall())
        if current_state.state != "EMPTY" or expected_head != GENESIS:
            raise ValueError("one-attempt outbox consumed; never retry")
        head = stable_hash(("apex-demo-outbox-attempt-v1", pin, _attempt_payload(attempt)))
        db.execute("INSERT INTO log VALUES (1,?,?)",
                   (canonical_json(_attempt_payload(attempt)), head))
        db.execute("COMMIT")
        return State(pin, head, "SENDING_UNKNOWN_NO_RETRY", attempt, None)
    finally:
        db.close()


def _finish(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
            previous: State, result: Outcome) -> State:
    pin = binding(p, seal, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT binding FROM header").fetchall() != [(pin,)]:
            raise ValueError("outbox binding")
        current = _read_state(pin, p, keys[p.reviewer_key], db.execute(
            "SELECT seq,payload,head FROM log ORDER BY seq LIMIT 3").fetchall())
        if (current != previous or current.state != "SENDING_UNKNOWN_NO_RETRY"
                or current.head_sha256 != result.attempt_sha256):
            raise ValueError("outbox completion CAS")
        head = stable_hash(("apex-demo-outbox-outcome-v1", current.head_sha256, result))
        db.execute("INSERT INTO log VALUES (2,?,?)", (canonical_json(result), head))
        db.execute("COMMIT")
        return State(pin, head, result.state, current.attempt, result)
    finally:
        db.close()


def dispatch(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
             ticket: Ticket, permit: Claim, fresh: Probe, expected_head: str,
             sender: Callable[[DemoOrder], Response],
             clock: Callable[[], int],
             *, bracket: ApprovedBracket | None = None) -> State:
    """One physical demo call at most per local durable outbox; no live route."""
    now = integer(clock(), 1, MAX_MS)
    prev = _start(path, p, seal, keys, ticket, permit, fresh, now, expected_head, bracket)
    after = integer(clock(), now, MAX_MS)
    if after >= ticket.expires_ms:
        return _finish(path, p, seal, keys, prev,
                       Outcome(prev.head_sha256, "NOT_SENT_EXPIRED", after, None, None))
    try:
        response = sender(ticket.order)
    except TransportFailure:
        # A timeout, HTTP failure or parsing failure never proves non-acceptance.
        result = Outcome(prev.head_sha256, "AMBIGUOUS", integer(clock(), after, MAX_MS),
                         None, None)
    else:
        payload = response.payload
        order_id = payload.get("orderId") if isinstance(payload, dict) else None
        reason = payload.get("failureReason") if isinstance(payload, dict) else None
        ok = (type(order_id) is int and 1 <= order_id <= 2**63-1
              and reason in (None, "Success"))
        result = Outcome(prev.head_sha256,
                         "RESPONSE_ORDER_ID_UNCONFIRMED" if ok else "AMBIGUOUS",
                         integer(clock(), after, MAX_MS), response.sha256,
                         order_id if ok else None)
    return _finish(path, p, seal, keys, prev, result)


@dataclass(frozen=True, slots=True)
class Reconciliation:
    outbox_head_sha256: str
    probe_sha256: str
    matched_order_id: int | None
    state: str
    blockers: tuple[str, ...]
    report_sha256: str
    establishes_fill_history: bool = False
    authorizes_retry: bool = False
    authorizes_live_orders: bool = False


def reconcile(p: Policy, state: State, probe: Probe, claim: Claim,
              observer: TrustKey, now_ms: int) -> Reconciliation:
    if state.attempt is None or observer.key_id != p.observer_key:
        raise ValueError("demo attempt and observer required")
    verify(claim, observer, "apex-venue-observation", "PAPER_OBSERVER", probe.report_sha256)
    if not (state.attempt.started_ms <= probe.started_ms <= probe.observed_ms
            <= claim.signed_ms <= now_ms):
        raise ValueError("post-attempt observation chronology")
    reasons = set(blockers(p, probe, now_ms, flat=False))
    t = state.attempt.ticket
    m = next((m for m in p.mappings if m.venue_symbol == t.order.venue_symbol), None)
    if m is None:
        raise ValueError("reconciliation mapping")
    oid = state.outcome.venue_order_id if state.outcome else None
    candidates = [r for r in probe.orders if r.client_id == t.order.client_id
                  or (oid is not None and r.order_id == oid)]
    matched = None
    if len(candidates) != 1:
        reasons.add("ORDER_IDENTITY_NOT_UNIQUELY_VISIBLE")
    else:
        r = candidates[0]
        if (r.contract_id != m.contract_id or r.side != t.order.side
                or (r.client_id is not None and r.client_id != t.order.client_id)
                or (oid is not None and oid != r.order_id)):
            reasons.add("ORDER_IDENTITY_CONFLICT")
        else:
            matched = r.order_id
            if not r.terminal:
                reasons.add("ORDER_STILL_WORKING_OR_STATUS_UNKNOWN")
    if any(x.net for x in probe.positions):
        reasons.add("OPERATOR_POSITION_RECONCILIATION_REQUIRED")
    if any(not x.terminal for x in probe.orders):
        reasons.add("OPERATOR_WORKING_ORDER_RECONCILIATION_REQUIRED")
    disposition = ("CURRENT_ORDER_VISIBLE_NO_FILL_HISTORY_CLAIM" if matched is not None
                   else "AMBIGUOUS_NEVER_RETRY")
    fields = (state.head_sha256, probe.report_sha256, matched, disposition,
              tuple(sorted(reasons)))
    return Reconciliation(*fields, stable_hash(("apex-demo-outbox-reconcile-v1", fields)))
