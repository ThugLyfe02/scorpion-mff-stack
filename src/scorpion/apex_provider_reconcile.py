"""Read-only normalized paper venue snapshots; no submission transport or live credentials."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Audit, Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    signed_quantity: int

    def __post_init__(self) -> None:
        identifier(self.symbol)
        integer(self.signed_quantity, -10000, 10000)
        if not self.signed_quantity:
            raise ValueError("zero position")


@dataclass(frozen=True, slots=True)
class Working:
    venue_order: str
    symbol: str
    side: int
    remaining: int

    def __post_init__(self) -> None:
        identifier(self.venue_order)
        identifier(self.symbol)
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("order side")
        integer(self.remaining, 1, 1000)


@dataclass(frozen=True, slots=True)
class Snapshot:
    account: str
    venue: str
    environment: str
    campaign_sha256: str
    audit_sha256: str
    export_sha256: str
    observed_ms: int
    history_start_ms: int
    positions: tuple[Position, ...]
    working: tuple[Working, ...]
    fills: tuple[PaperFill, ...]
    complete: bool

    def __post_init__(self) -> None:
        identifier(self.account)
        identifier(self.venue)
        if self.environment != "PAPER" or type(self.complete) is not bool:
            raise ValueError("paper snapshot only")
        for value in (self.campaign_sha256, self.audit_sha256, self.export_sha256):
            digest(value)
        integer(self.observed_ms, 2, MAX_MS)
        integer(self.history_start_ms, 1, self.observed_ms-1)
        if (len(self.positions) > 128 or len(self.working) > 2000 or len(self.fills) > 10000
                or len({p.symbol for p in self.positions}) != len(self.positions)
                or len({o.venue_order for o in self.working}) != len(self.working)
                or len({f.fill_id for f in self.fills}) != len(self.fills)):
            raise ValueError("snapshot bounds or duplicate identities")


class ReadOnlyPaperSource(Protocol):
    """Provider-specific implementation must obtain a complete account export."""

    def snapshot(self, account: str, campaign_sha256: str, audit_sha256: str) -> Snapshot: ...


@dataclass(frozen=True, slots=True)
class Comparison:
    campaign_sha256: str
    audit_sha256: str
    snapshot_sha256: str
    evaluated_ms: int
    unmatched_fill_ids: tuple[str, ...]
    mismatched_symbols: tuple[str, ...]
    mismatched_order_ids: tuple[str, ...]
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "PAPER_RECONCILIATION_REVIEW_ONLY"
    verifies_provider_authentication: bool = False
    authorizes_orders: bool = False


def compare(campaign: Campaign, audit: Audit, snapshot: Snapshot, claim: Claim,
            observer: TrustKey, audit_claim: Claim, reviewer: TrustKey, now_ms: int,
            max_age_ms: int) -> Comparison:
    distinct_keys(observer, reviewer)
    integer(now_ms, 1, MAX_MS)
    integer(max_age_ms, 1, 60000)
    raw = (audit.campaign_sha256, audit.sequence, audit.head_sha256, audit.orders, audit.fills,
           audit.frames, audit.open_micro, audit.reserved_entry_micro, audit.peak_reserved_micro,
           audit.frozen, audit.status, audit.checkpoint_verified)
    pin = stable_hash(campaign)
    if (audit.report_sha256 != stable_hash(("apex-paper-audit-v1", raw))
            or audit.campaign_sha256 != pin or snapshot.campaign_sha256 != pin
            or snapshot.audit_sha256 != audit.report_sha256
            or (snapshot.account, snapshot.venue) != (campaign.account, campaign.venue)):
        raise ValueError("snapshot and audit scope")
    verify(audit_claim, reviewer, "apex-provider-audit-review", "ACCOUNT_REVIEWER",
           audit.report_sha256)
    verify(claim, observer, "apex-provider-snapshot", "PAPER_OBSERVER", stable_hash(snapshot))
    if not audit_claim.signed_ms <= snapshot.observed_ms <= claim.signed_ms <= now_ms:
        raise ValueError("snapshot chronology")
    blockers: set[str] = set()
    if now_ms-snapshot.observed_ms > max_age_ms:
        blockers.add("STALE_SNAPSHOT")
    if not snapshot.complete or snapshot.history_start_ms != campaign.starts_ms:
        blockers.add("INCOMPLETE_ACCOUNT_HISTORY")
    if not audit.checkpoint_verified:
        blockers.add("MISSING_CURRENT_CHECKPOINT")
    if audit.frozen:
        blockers.add("JOURNAL_FROZEN")
    if any(f.received_ms > snapshot.observed_ms for f in audit.fills) or any(
        frame.observed_ms > snapshot.observed_ms for frame in audit.frames
    ):
        blockers.add("SNAPSHOT_PRECEDES_JOURNAL")
    if any(not snapshot.history_start_ms <= f.executed_ms <= f.received_ms <= snapshot.observed_ms
           for f in snapshot.fills):
        blockers.add("FILL_OUTSIDE_SNAPSHOT")
    expected_fills = {f.fill_id: f for f in audit.fills}
    observed_fills = {f.fill_id: f for f in snapshot.fills}
    # Provider receipt time is not necessarily the same observer clock.
    def fields(f: PaperFill | None) -> object:
        if f is None:
            return None
        return (f.order_id, f.intent, f.leg, f.side, f.quantity, f.price_ticks,
                f.fee_cents, f.executed_ms)

    fill_diff = tuple(sorted(i for i in expected_fills.keys() | observed_fills.keys()
                             if fields(expected_fills.get(i)) != fields(observed_fills.get(i))))
    intents = {i.identity: i for i in campaign.intents}
    expected_pos: dict[str, int] = {}
    for f in audit.fills:
        if f.intent not in intents:
            raise ValueError("unknown audit intent")
        symbol = intents[f.intent].symbol
        expected_pos[symbol] = expected_pos.get(symbol, 0)+f.side*f.quantity
    expected_pos = {k: v for k, v in expected_pos.items() if v}
    observed_pos = {p.symbol: p.signed_quantity for p in snapshot.positions}
    pos_diff = tuple(sorted(i for i in expected_pos.keys() | observed_pos.keys()
                            if expected_pos.get(i) != observed_pos.get(i)))
    expected_work: dict[str, Working] = {}
    for o in audit.orders:
        if not o.working:
            continue
        if o.venue_order is None or o.state not in ("ACKED", "CANCEL_PENDING"):
            blockers.add("AMBIGUOUS_WORKING_ORDER")
            continue
        i = intents[o.intent]
        expected_work[o.venue_order] = Working(o.venue_order, i.symbol,
                                               i.side if o.leg == "ENTRY" else -i.side,
                                               o.working)
    observed_work = {o.venue_order: o for o in snapshot.working}
    order_diff = tuple(sorted(i for i in expected_work.keys() | observed_work.keys()
                              if expected_work.get(i) != observed_work.get(i)))
    for rows, reason in ((fill_diff, "FILL_MISMATCH"), (pos_diff, "POSITION_MISMATCH"),
                         (order_diff, "WORKING_ORDER_MISMATCH")):
        if rows:
            blockers.add(reason)
    values = (pin, audit.report_sha256, stable_hash(snapshot), now_ms, fill_diff, pos_diff,
              order_diff, tuple(sorted(blockers)),
              "BLOCKED" if blockers else "DECLARED_SNAPSHOT_RECONCILED")
    return Comparison(*values, stable_hash(("apex-provider-comparison-v1", values)))


def read_snapshot(source: ReadOnlyPaperSource, campaign: Campaign, audit: Audit) -> Snapshot:
    """Read exactly once. Transport failures propagate; no order or retry method."""
    snapshot = source.snapshot(campaign.account, stable_hash(campaign), audit.report_sha256)
    if (snapshot.account != campaign.account or snapshot.venue != campaign.venue
            or snapshot.campaign_sha256 != stable_hash(campaign)
            or snapshot.audit_sha256 != audit.report_sha256):
        raise ValueError("unbound provider response")
    return snapshot
