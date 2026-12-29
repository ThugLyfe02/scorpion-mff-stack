"""Independent sampled intraday paper-equity reconciliation.

Quote liquidation is an additional adverse mark, not a broker's marking method.
No claim of continuous loss bounds or authentic venue connection. Missing or
late observations block the dossier; actual provider terms must be reviewed.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import TICK_CENTS, identifier, integer
from .apex_paper_lifecycle import Audit, Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class MarkPolicy:
    start_ms: int
    end_ms: int
    max_gap_ms: int
    max_quote_age_ms: int
    max_relative_drawdown_cents: int
    max_mark_difference_cents: int
    exit_stress_ticks: int
    trailing: bool

    def __post_init__(self) -> None:
        integer(self.start_ms, 1, MAX_MS-1)
        integer(self.end_ms, self.start_ms+1, MAX_MS)
        integer(self.max_gap_ms, 1, 60_000)
        integer(self.max_quote_age_ms, 1, 60_000)
        integer(self.max_relative_drawdown_cents, 1, 100_000_000)
        integer(self.max_mark_difference_cents, 0, 100_000_000)
        integer(self.exit_stress_ticks, 0, 1000)
        if type(self.trailing) is not bool:
            raise ValueError("drawdown mode")


@dataclass(frozen=True, slots=True)
class BrokerMark:
    ms: int
    relative_equity_cents: int
    gross_contracts: int
    working_orders: int
    export_sha256: str

    def __post_init__(self) -> None:
        integer(self.ms, 1, MAX_MS)
        integer(self.relative_equity_cents, -10**12, 10**12)
        integer(self.gross_contracts, 0, 10000)
        integer(self.working_orders, 0, 10000)
        digest(self.export_sha256)


@dataclass(frozen=True, slots=True)
class BookMark:
    mark_ms: int
    symbol: str
    event_ms: int
    received_ms: int
    bid: int
    ask: int
    evidence_sha256: str

    def __post_init__(self) -> None:
        identifier(self.symbol)
        integer(self.mark_ms, 2, MAX_MS)
        integer(self.event_ms, 1, self.mark_ms-1)
        integer(self.received_ms, self.event_ms, self.mark_ms-1)
        integer(self.bid, 1, 10_000_000)
        integer(self.ask, self.bid+1, 10_000_000)
        digest(self.evidence_sha256)


@dataclass(frozen=True, slots=True)
class Sample:
    ms: int
    broker_equity_cents: int
    liquidation_cents: int | None
    gross_contracts: int
    broker_drawdown_cents: int
    liquidation_drawdown_cents: int | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MarkReport:
    campaign_sha256: str
    audit_sha256: str
    policy_sha256: str
    evidence_sha256: str
    samples: tuple[Sample, ...]
    max_broker_drawdown_cents: int
    max_observed_liquidation_drawdown_cents: int | None
    status: str
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "SAMPLED_PAPER_EVIDENCE_ONLY"
    establishes_continuous_intraday_drawdown: bool = False
    verifies_broker_connection: bool = False
    authorizes_orders: bool = False


def reconcile(campaign: Campaign, audit: Audit, policy: MarkPolicy,
              broker: tuple[BrokerMark, ...], books: tuple[BookMark, ...],
              mark_claim: Claim, observer: TrustKey, quote_claim: Claim,
              data_reviewer: TrustKey) -> MarkReport:
    distinct_keys(observer, data_reviewer)
    header = (audit.campaign_sha256, audit.sequence, audit.head_sha256, audit.orders,
              audit.fills, audit.frames, audit.open_micro, audit.reserved_entry_micro,
              audit.peak_reserved_micro,
              audit.frozen, audit.status, audit.checkpoint_verified)
    pin = stable_hash(campaign)
    if (audit.campaign_sha256 != pin
            or audit.report_sha256 != stable_hash(("apex-paper-audit-v1", header))
            or not campaign.starts_ms <= policy.start_ms < policy.end_ms
            or len(broker) > 10000 or len(books) > 100000 or len(broker) < 2):
        raise ValueError("mark scope")
    evidence_scope = (pin, audit.report_sha256, stable_hash(policy))
    verify(mark_claim, observer, "apex-paper-broker-marks", "PAPER_OBSERVER",
           stable_hash((evidence_scope, broker)))
    verify(quote_claim, data_reviewer, "apex-paper-quote-marks", "MARKET_DATA_REVIEWER",
           stable_hash((evidence_scope, books)))
    if (mark_claim.signed_ms < policy.end_ms or quote_claim.signed_ms < policy.end_ms
            or broker[0].ms != policy.start_ms or broker[-1].ms != policy.end_ms
            or any(a.ms >= b.ms for a, b in zip(broker, broker[1:], strict=False))):
        raise ValueError("mark chronology or coverage")
    if (broker[0].relative_equity_cents or broker[0].gross_contracts
            or broker[0].working_orders or broker[-1].gross_contracts
            or broker[-1].working_orders):
        raise ValueError("flat opening and closing account required")
    lookup = {(q.mark_ms, q.symbol): q for q in books}
    registry = {c.symbol: c for c in campaign.contracts}
    times = {m.ms for m in broker}
    if len(lookup) != len(books) or any(q.mark_ms not in times or q.symbol not in registry
                                        for q in books):
        raise ValueError("book mark roster")
    intents = {i.identity: i for i in campaign.intents}
    fills = tuple(sorted(audit.fills, key=lambda f: (f.executed_ms, f.fill_id)))
    if (len({f.fill_id for f in fills}) != len(fills)
            or any(f.intent not in intents or not policy.start_ms < f.executed_ms
                   <= f.received_ms < policy.end_ms for f in fills)):
        raise ValueError("fill coverage")
    positions = dict.fromkeys(intents, 0)
    cash = 0
    cursor = frame_cursor = 0
    frame = None
    peak_broker = peak_liquidation = worst_broker = worst_liquidation = 0
    observed_liquidation = False
    samples: list[Sample] = []
    blockers: set[str] = set()
    if audit.frozen or audit.open_micro or audit.reserved_entry_micro or any(
        o.working for o in audit.orders
    ):
        blockers.add("LIFECYCLE_UNRESOLVED")
    if not audit.checkpoint_verified:
        blockers.add("EXTERNAL_CHECKPOINT_MISSING")
    if any(b.ms-a.ms > policy.max_gap_ms for a, b in zip(broker, broker[1:], strict=False)):
        blockers.add("MARK_GAP")
    for mark in broker:
        local: set[str] = set()
        # If any execution is known retrospectively but had not yet arrived
        # at this mark, it cannot be inserted as decision-time information.
        while cursor < len(fills) and fills[cursor].executed_ms <= mark.ms:
            f = fills[cursor]
            intent = intents[f.intent]
            count = f.quantity if f.leg == "ENTRY" else -f.quantity
            if f.side != intent.side*(1 if f.leg == "ENTRY" else -1):
                raise ValueError("fill direction")
            positions[f.intent] += count
            if not 0 <= positions[f.intent] <= intent.quantity:
                raise ValueError("position invariant")
            cash -= f.side*f.price_ticks*TICK_CENTS[intent.root]*f.quantity+f.fee_cents
            cursor += 1
        if any(f.executed_ms <= mark.ms < f.received_ms for f in fills[:cursor]):
            local.add("FILL_NOT_YET_OBSERVED")
        while (frame_cursor < len(audit.frames)
               and audit.frames[frame_cursor].observed_ms < mark.ms):
            frame = audit.frames[frame_cursor]
            frame_cursor += 1
        if (frame_cursor < len(audit.frames)
                and audit.frames[frame_cursor].observed_ms == mark.ms):
            local.add("ORDER_MARK_TIMESTAMP_TIE")
        elif frame is not None and frame.unacknowledged:
            local.add("UNACKNOWLEDGED_ORDER_AT_MARK")
        elif mark.working_orders != (frame.acknowledged_working if frame else 0):
            local.add("BROKER_WORKING_ORDER_MISMATCH")
        gross = sum(positions.values())
        if gross != mark.gross_contracts:
            local.add("BROKER_GROSS_MISMATCH")
        equity: int | None = cash
        for identity, quantity in positions.items():
            if not quantity:
                continue
            intent = intents[identity]
            q = lookup.get((mark.ms, intent.symbol))
            c = registry[intent.symbol]
            if (q is None or mark.ms-q.event_ms > policy.max_quote_age_ms
                    or not c.start_ms <= mark.ms < c.end_ms or q.bid <= policy.exit_stress_ticks):
                local.add("QUOTE_UNKNOWN")
                equity = None
                continue
            if equity is not None:
                price = (q.bid-policy.exit_stress_ticks if intent.side == 1 else
                         q.ask+policy.exit_stress_ticks)
                equity += quantity*(intent.side*price*TICK_CENTS[intent.root]-c.fee_cents)
        if "FILL_NOT_YET_OBSERVED" in local:
            equity = None
        peak_broker = max(peak_broker, mark.relative_equity_cents)
        bd = (peak_broker if policy.trailing else 0)-mark.relative_equity_cents
        worst_broker = max(worst_broker, bd)
        if bd >= policy.max_relative_drawdown_cents:
            local.add("BROKER_DRAWDOWN_BREACH")
        ld = None
        if equity is not None:
            observed_liquidation = True
            peak_liquidation = max(peak_liquidation, equity)
            ld = (peak_liquidation if policy.trailing else 0)-equity
            worst_liquidation = max(worst_liquidation, ld)
            if ld >= policy.max_relative_drawdown_cents:
                local.add("LIQUIDATION_DRAWDOWN_BREACH")
            if abs(mark.relative_equity_cents-equity) > policy.max_mark_difference_cents:
                local.add("MARK_DIFFERENCE")
        samples.append(Sample(mark.ms, mark.relative_equity_cents, equity, gross,
                              max(0, bd), None if ld is None else max(0, ld),
                              tuple(sorted(local))))
        blockers.update(local)
    if any(positions.values()) or cursor != len(fills):
        blockers.add("CLOSING_POSITION_UNRESOLVED")
    if broker[-1].relative_equity_cents != cash:
        blockers.add("CLOSING_CASH_MISMATCH")
    if not fills:
        blockers.add("NO_RECONCILED_FILLS")
    values = (pin, audit.report_sha256, stable_hash(policy), stable_hash((mark_claim, quote_claim)),
              tuple(samples), worst_broker, worst_liquidation if observed_liquidation else None,
              "BLOCKED" if blockers else "OBSERVED_MARKS_RECONCILED", tuple(sorted(blockers)))
    return MarkReport(*values, stable_hash(("apex-intraday-paper-v1", values)))
