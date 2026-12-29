"""Decision-time sampled marked-to-market loss surveillance for protected campaigns.

Independent marks must cover the full campaign prefix. This is an additional
paper veto, not a continuous equity bound or provider authentication.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, distinct_keys, verify
from .apex_futures import TICK_CENTS, integer
from .apex_gate_types import Enrolled
from .apex_intraday_paper import BookMark, BrokerMark
from .apex_loss_memory import Memory
from .apex_loss_recovery import summarize
from .apex_paper_lifecycle import Audit, Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Sample:
    ms: int
    broker_equity_cents: int
    liquidation_equity_cents: int | None
    broker_drawdown_cents: int
    liquidation_drawdown_cents: int | None
    gross_contracts: int
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Report:
    campaign_sha256: str
    audit_sha256: str
    enrollment_sha256: str
    memory_sha256: str
    evidence_sha256: str
    evaluated_ms: int
    expires_ms: int
    samples: tuple[Sample, ...]
    max_sampled_drawdown_cents: int
    remaining_drawdown_cents: int
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "SAMPLED_INTRADAY_PAPER_VETO_ONLY"
    establishes_continuous_loss_bound: bool = False
    authorizes_orders: bool = False


def evaluate(c: Campaign, a: Audit, enrolled: Enrolled, memory: Memory,
             broker: tuple[BrokerMark, ...], books: tuple[BookMark, ...],
             broker_claim: Claim, observer: TrustKey, quote_claim: Claim,
             market: TrustKey, now_ms: int) -> Report:
    p = enrolled.policy
    integer(now_ms, c.starts_ms, min(c.expires_ms-1, MAX_MS))
    distinct_keys(observer, market, enrolled.custodian)
    audit_fields = (a.campaign_sha256, a.sequence, a.head_sha256, a.orders, a.fills,
                    a.frames, a.open_micro, a.reserved_entry_micro, a.peak_reserved_micro,
                    a.frozen, a.status, a.checkpoint_verified)
    if (p.campaign_sha256 != stable_hash(c) or a.campaign_sha256 != stable_hash(c)
            or a.report_sha256 != stable_hash(("apex-paper-audit-v1", audit_fields))
            or memory.report_sha256 != p.memory_sha256 or market != enrolled.market
            or not 1 <= len(broker) <= 10000 or len(books) > 100000
            or broker[0].ms != c.starts_ms
            or any(x.ms >= y.ms for x, y in zip(broker, broker[1:], strict=False))
            or not broker[-1].ms <= min(broker_claim.signed_ms, quote_claim.signed_ms)
            <= max(broker_claim.signed_ms, quote_claim.signed_ms) <= now_ms):
        raise ValueError("online mark evidence scope")
    scope = (stable_hash(enrolled), a.report_sha256, memory.report_sha256)
    verify(broker_claim, observer, "apex-online-broker-marks", "PAPER_OBSERVER",
           stable_hash((scope, broker)))
    verify(quote_claim, market, "apex-online-quote-marks", "MARKET_DATA_REVIEWER",
           stable_hash((scope, books)))
    if (broker[0].relative_equity_cents or broker[0].gross_contracts
            or broker[0].working_orders):
        raise ValueError("nonflat opening mark")
    times = {m.ms for m in broker}
    contracts = {x.symbol: x for x in c.contracts}
    im = {x.identity: x for x in c.intents}
    quotes = {(q.mark_ms, q.symbol): q for q in books}
    if len(quotes) != len(books) or any(q.mark_ms not in times or q.symbol not in contracts
                                       for q in books):
        raise ValueError("unbound quote mark")
    blockers: set[str] = set()
    if a.frozen or not a.checkpoint_verified:
        blockers.add("UNVERIFIED_OR_FROZEN_JOURNAL")
    if any(y.ms-x.ms > p.max_mark_gap_ms for x, y in zip(broker, broker[1:], strict=False)):
        blockers.add("MARK_COVERAGE_GAP")
    if now_ms-broker[-1].ms > p.max_mark_age_ms:
        blockers.add("STALE_LATEST_MARK")
    last_event = max((f.observed_ms for f in a.frames), default=c.starts_ms-1)
    if broker[-1].ms <= last_event:
        blockers.add("LATEST_MARK_DOES_NOT_COVER_JOURNAL")
    past = tuple(sorted((r.episode for rec in memory.records for r in rec.rows),
                        key=lambda e: (e.closed_observed_ms, e.first_fill_id)))
    _, previous_equity, previous_peak, previous_dd, _, _ = summarize(past)
    peak_broker = peak_liquidation = previous_peak
    worst = previous_dd
    fills = sorted(a.fills, key=lambda f: (f.executed_ms, f.fill_id))
    # Executed fills not yet received at a sample are unknown at that time.
    # A second cursor removes late receipts from that unresolved set.
    receipts = sorted(a.fills, key=lambda f: (f.received_ms, f.fill_id))
    if (len({f.fill_id for f in fills}) != len(fills)
            or any(f.intent not in im or not c.starts_ms <= f.executed_ms
                   <= f.received_ms <= now_ms for f in fills)):
        raise ValueError("online fill coverage")
    positions = dict.fromkeys(im, 0)
    cash = cursor = receipt_cursor = frame_cursor = 0
    pending: set[str] = set()
    frame = None
    samples = []
    for mark in broker:
        local: set[str] = set()
        while cursor < len(fills) and fills[cursor].executed_ms <= mark.ms:
            fill = fills[cursor]
            pending.add(fill.fill_id)
            cursor += 1
        while receipt_cursor < len(receipts) and receipts[receipt_cursor].received_ms <= mark.ms:
            f = receipts[receipt_cursor]
            intent = im[f.intent]
            pending.remove(f.fill_id)
            if f.side != intent.side*(1 if f.leg == "ENTRY" else -1):
                raise ValueError("online fill direction")
            positions[f.intent] += f.quantity if f.leg == "ENTRY" else -f.quantity
            if not 0 <= positions[f.intent] <= intent.quantity:
                raise ValueError("online fill position")
            cash -= f.side*f.price_ticks*TICK_CENTS[intent.root]*f.quantity+f.fee_cents
            receipt_cursor += 1
        while frame_cursor < len(a.frames) and a.frames[frame_cursor].observed_ms < mark.ms:
            frame = a.frames[frame_cursor]
            frame_cursor += 1
        if frame_cursor < len(a.frames) and a.frames[frame_cursor].observed_ms == mark.ms:
            local.add("MARK_ORDER_CLOCK_TIE")
        elif frame is not None and frame.unacknowledged:
            local.add("UNACKNOWLEDGED_ORDER")
        elif mark.working_orders != (frame.acknowledged_working if frame else 0):
            local.add("MARK_WORKING_MISMATCH")
        if pending:
            local.add("UNOBSERVED_EXECUTION_AT_MARK")
        gross = sum(positions.values())
        if gross != mark.gross_contracts:
            local.add("MARK_POSITION_MISMATCH")
        liquidation: int | None = cash
        for ident, qty in positions.items():
            if not qty:
                continue
            i = im[ident]
            q = quotes.get((mark.ms, i.symbol))
            contract = contracts[i.symbol]
            if (q is None or mark.ms-q.event_ms > p.max_quote_age_ms
                    or not contract.start_ms <= mark.ms < contract.end_ms
                    or q.bid <= p.exit_stress_ticks):
                liquidation = None
                local.add("MARK_QUOTE_UNAVAILABLE")
            elif liquidation is not None:
                px = q.bid-p.exit_stress_ticks if i.side == 1 else q.ask+p.exit_stress_ticks
                liquidation += qty*(i.side*px*TICK_CENTS[i.root]-contract.fee_cents)
        if pending:
            liquidation = None
        broker_equity = previous_equity+mark.relative_equity_cents
        peak_broker = max(peak_broker, broker_equity)
        bd = peak_broker-broker_equity
        worst = max(worst, bd)
        ld = None
        if liquidation is not None:
            if abs(mark.relative_equity_cents-liquidation) > p.max_mark_difference_cents:
                local.add("MARK_EQUITY_MISMATCH")
            liquidation += previous_equity
            peak_liquidation = max(peak_liquidation, liquidation)
            ld = peak_liquidation-liquidation
            worst = max(worst, ld)
        if max(bd, ld or 0) >= p.max_intraday_drawdown_cents:
            local.add("SAMPLED_DRAWDOWN_LIMIT")
        blockers.update(local)
        samples.append(Sample(mark.ms, broker_equity, liquidation, bd, ld, gross,
                              tuple(sorted(local))))
    if cursor != len(fills) or receipt_cursor != len(receipts):
        blockers.add("LATEST_MARK_MISSING_FILL")
    if (broker[-1].gross_contracts or broker[-1].working_orders or any(positions.values())
            or a.open_micro or a.reserved_entry_micro or any(o.working for o in a.orders)):
        blockers.add("ACCOUNT_NOT_FLAT_AT_GATE")
    remaining = max(0, p.max_intraday_drawdown_cents-worst)
    if not remaining:
        blockers.add("SAMPLED_DRAWDOWN_LIMIT")
    if any(s.liquidation_equity_cents is None for s in samples):
        blockers.add("INCOMPLETE_LIQUIDATION_EQUITY")
    expiry = min(c.expires_ms, broker[-1].ms+p.max_mark_age_ms+1)
    fields = (stable_hash(c), a.report_sha256, stable_hash(enrolled), memory.report_sha256,
              stable_hash((broker_claim, quote_claim)), now_ms, expiry, tuple(samples),
              worst, remaining, tuple(sorted(blockers)))
    return Report(*fields, stable_hash(("apex-online-drawdown-v1", fields)))
