"""Join one protected shadow reservation to an explicit demo transport permit."""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import Quote, integer
from .apex_gate_types import Admission, parse_admission
from .apex_paper_lifecycle import (
    Audit,
    Campaign,
    Checkpoint,
    Event,
    _checkpoint,
    _connect,
    _read,
    _report,
)
from .apex_tradovate_transport import DemoOrder
from .apex_venue_types import Policy, Probe, blockers
from .provenance import canonical_json, stable_hash


@dataclass(frozen=True, slots=True)
class Reservation:
    audit: Audit
    event: Event
    event_claim: Claim
    admission: Admission
    checkpoint: Checkpoint
    checkpoint_claim: Claim


@contextmanager
def locked_reservation(path: Path, c: Campaign, approval: Claim, reviewer: TrustKey,
                       observer: TrustKey, cp: Checkpoint, cc: Claim) -> Iterator[Reservation]:
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        state, heads = _read(db, c, approval, reviewer, observer)
        checked = _checkpoint(state, heads, cp, cc, observer)
        a = _report(state, checked)
        if (state.enrolled is None or not checked or not a.sequence or a.frozen
                or a.open_micro or a.reserved_entry_micro != 1):
            raise ValueError("fresh protected one-micro reservation required")
        row = db.execute("SELECT event,claim FROM events WHERE seq=?", (a.sequence,)).fetchone()
        proof = db.execute("SELECT payload FROM admission WHERE seq=?", (a.sequence,)).fetchone()
        if row is None or proof is None:
            raise ValueError("protected reservation evidence missing")
        event, event_claim = Event(**json.loads(row[0])), Claim(**json.loads(row[1]))
        if (event.kind != "RESERVE" or event.leg != "ENTRY" or event.quantity != 1
                or len([o for o in a.orders if o.working]) != 1
                or not any(o.identity == event.order and o.state == "RESERVED" and o.filled == 0
                           for o in a.orders)):
            raise ValueError("latest reservation is not a fresh demo canary")
        yield Reservation(a, event, event_claim, parse_admission(proof[0]), cp, cc)
    finally:
        db.close()


def reservation(path: Path, c: Campaign, approval: Claim, reviewer: TrustKey,
                observer: TrustKey, cp: Checkpoint, cc: Claim) -> Reservation:
    with locked_reservation(path, c, approval, reviewer, observer, cp, cc) as r:
        return r


@dataclass(frozen=True, slots=True)
class Ticket:
    venue_policy_sha256: str
    campaign_sha256: str
    journal_head_sha256: str
    journal_audit_sha256: str
    admission_sha256: str
    event_sha256: str
    broker_probe_sha256: str
    broker_state_sha256: str
    quote_sha256: str
    order: DemoOrder
    prepared_ms: int
    expires_ms: int
    report_sha256: str
    authority: str = "SINGLE_DEMO_CANARY_REVIEW_ONLY"
    authorizes_live_orders: bool = False


def state_pin(probe: Probe) -> str:
    return stable_hash((probe.environment, probe.account_id, probe.mappings,
                        probe.positions, probe.orders))


def prepare(p: Policy, c: Campaign, r: Reservation, probe: Probe, pc: Claim,
            quote: Quote, qc: Claim, reviewer: TrustKey, observer: TrustKey,
            market: TrustKey, limit_ticks: int, now_ms: int) -> Ticket:
    distinct_keys(reviewer, observer, market)
    if (p.environment != "DEMO" or p.campaign_sha256 != stable_hash(c)
            or p.local_account != c.account or c.environment != "PAPER"
            or p.reviewer_key != reviewer.key_id or p.observer_key != observer.key_id
            or p.market_key != market.key_id or r.audit.campaign_sha256 != stable_hash(c)
            or r.checkpoint.head_sha256 != r.audit.head_sha256
            or r.checkpoint.sequence != r.audit.sequence
            or r.admission.ticket.event_sha256 != stable_hash(r.event)
            or not r.event_claim.signed_ms <= r.checkpoint_claim.signed_ms <= now_ms):
        raise ValueError("demo admission scope")
    verify(pc, observer, "apex-venue-observation", "PAPER_OBSERVER", probe.report_sha256)
    verify(qc, market, "apex-demo-quote", "MARKET_DATA_REVIEWER",
           stable_hash((stable_hash(p), quote)))
    if (not probe.observed_ms <= pc.signed_ms <= now_ms
            or not quote.received_ms <= qc.signed_ms <= now_ms
            or now_ms-quote.event_ms > p.max_quote_age_ms
            or quote.ask-quote.bid > p.max_spread_ticks
            or blockers(p, probe, now_ms, flat=True)):
        raise ValueError("fresh flat venue and quote required")
    intent = next((i for i in c.intents if i.identity == r.event.intent), None)
    if (intent is None or intent.quantity != 1 or intent.root not in ("MNQ", "MES")
            or quote.symbol != intent.symbol or not quote.executable(intent.side, 1)):
        raise ValueError("single micro contract / quote scope")
    m = next((x for x in p.mappings if x.symbol == intent.symbol), None)
    contract = next(x for x in c.contracts if x.symbol == intent.symbol)
    if m is None or not max(m.starts_ms, contract.start_ms) <= now_ms < min(
        m.expires_ms, contract.end_ms
    ):
        raise ValueError("contract mapping outside lifecycle")
    integer(limit_ticks, 1, 10_000_000)
    touch = quote.ask if intent.side == 1 else quote.bid
    if abs(limit_ticks-touch) > p.max_limit_deviation_ticks:
        raise ValueError("limit price collar")
    expiry = min(r.admission.ticket.expires_ms, p.expires_ms, intent.expires_ms,
                 m.expires_ms, contract.end_ms, probe.observed_ms+p.max_probe_age_ms+1,
                 quote.event_ms+p.max_quote_age_ms+1)
    if now_ms >= expiry:
        raise ValueError("demo admission expired")
    client_id = "sc-"+stable_hash((p.account_id, r.event, r.admission))[:28]
    if any(o.client_id == client_id for o in probe.orders):
        raise ValueError("client identity already present")
    order = DemoOrder(p.account_id, p.account_name, m.venue_symbol, intent.side,
                      1, limit_ticks, client_id)
    fields = (stable_hash(p), stable_hash(c), r.audit.head_sha256, r.audit.report_sha256,
              stable_hash(r.admission), stable_hash(r.event), probe.report_sha256,
              state_pin(probe), stable_hash((quote, qc)), order, now_ms, expiry)
    return Ticket(*fields, stable_hash(("apex-demo-transport-ticket-v1", fields)))


def validate_ticket(t: Ticket, p: Policy, claim: Claim, reviewer: TrustKey,
                    now_ms: int) -> None:
    fields = (t.venue_policy_sha256, t.campaign_sha256, t.journal_head_sha256,
              t.journal_audit_sha256, t.admission_sha256, t.event_sha256,
              t.broker_probe_sha256, t.broker_state_sha256, t.quote_sha256, t.order,
              t.prepared_ms, t.expires_ms)
    if (p.environment != "DEMO" or t.venue_policy_sha256 != stable_hash(p)
            or t.campaign_sha256 != p.campaign_sha256
            or t.report_sha256 != stable_hash(("apex-demo-transport-ticket-v1", fields))
            or t.authority != "SINGLE_DEMO_CANARY_REVIEW_ONLY" or t.authorizes_live_orders
            or (t.order.account_id, t.order.account_name) != (p.account_id, p.account_name)
            or reviewer.key_id != p.reviewer_key
            or not p.starts_ms <= t.prepared_ms <= claim.signed_ms <= now_ms
            < t.expires_ms <= p.expires_ms):
        raise ValueError("demo dispatch permit scope")
    verify(claim, reviewer, "apex-demo-transport-permit", "ACCOUNT_REVIEWER",
           stable_hash(t))


def parse_ticket(raw: str) -> Ticket:
    obj = json.loads(raw)
    obj["order"] = DemoOrder(**obj["order"])
    t = Ticket(**obj)
    if canonical_json(t) != raw:
        raise ValueError("transport ticket encoding")
    return t
