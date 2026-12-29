"""Signed paper-fill markout and benchmark decomposition, not an execution policy."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import TICK_CENTS, Contract, integer
from .apex_intraday_paper import BookMark
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class MarkoutPolicy:
    horizons_ms: tuple[int, ...]
    max_quote_age_ms: int

    def __post_init__(self) -> None:
        if (not 1 <= len(self.horizons_ms) <= 8
                or self.horizons_ms != tuple(sorted(set(self.horizons_ms)))):
            raise ValueError("horizon roster")
        for h in self.horizons_ms:
            integer(h, 1, 60000)
        integer(self.max_quote_age_ms, 1, 60000)


@dataclass(frozen=True, slots=True)
class FillDiagnostic:
    fill_id: str
    intent: str
    quantity: int
    entry_reference_cost_cents: int | None
    arrival_spread_cost_cents: int | None
    adverse_execution_cents: int | None
    fee_cents: int
    horizon_markouts_cents: tuple[int | None, ...]
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MarkoutReport:
    evidence_sha256: str
    rows: tuple[FillDiagnostic, ...]
    complete_fills: int
    total_adverse_execution_cents: int | None
    horizon_totals_cents: tuple[int | None, ...]
    status: str
    report_sha256: str
    authority: str = "EXECUTION_DIAGNOSTICS_ONLY"
    establishes_market_impact: bool = False
    authorizes_orders: bool = False


def analyze(campaign: Campaign, fills: tuple[PaperFill, ...], books: tuple[BookMark, ...],
            policy: MarkoutPolicy, fill_claim: Claim, observer: TrustKey, quote_claim: Claim,
            reviewer: TrustKey) -> MarkoutReport:
    distinct_keys(observer, reviewer)
    if not 1 <= len(fills) <= 10000 or len(books) > 90000:
        raise ValueError("markout work bound")
    if len({f.fill_id for f in fills}) != len(fills):
        raise ValueError("duplicate fill")
    scope = stable_hash((campaign, policy))
    verify(fill_claim, observer, "apex-markout-fills", "PAPER_OBSERVER",
           stable_hash((scope, fills)))
    verify(quote_claim, reviewer, "apex-markout-books", "MARKET_DATA_REVIEWER",
           stable_hash((scope, books)))
    if any(f.received_ms > fill_claim.signed_ms for f in fills) or any(
        b.mark_ms > quote_claim.signed_ms for b in books
    ):
        raise ValueError("observation after signature")
    intents = {i.identity: i for i in campaign.intents}
    contracts = {c.symbol: c for c in campaign.contracts}
    by_key = {(b.symbol, b.mark_ms): b for b in books}
    if len(by_key) != len(books) or any(b.symbol not in contracts for b in books):
        raise ValueError("quote scope")
    rows: list[FillDiagnostic] = []
    for f in fills:
        i = intents.get(f.intent)
        if i is None or f.side != (i.side if f.leg == "ENTRY" else -i.side):
            raise ValueError("fill scope")
        c = contracts[i.symbol]
        if not c.start_ms <= f.executed_ms < c.end_ms:
            raise ValueError("fill outside dated contract")
        factor = TICK_CENTS[i.root]*f.quantity
        blockers: set[str] = set()

        def quote(at: int, contract: Contract = c) -> BookMark | None:
            b = by_key.get((contract.symbol, at))
            if (b is None or at >= contract.end_ms or b.event_ms < contract.start_ms
                    or at-b.event_ms > policy.max_quote_age_ms):
                return None
            return b

        arrival = quote(f.executed_ms)
        adverse = spread = None
        if arrival is None:
            blockers.add("ARRIVAL_QUOTE_UNKNOWN")
        else:
            touch = arrival.ask if f.side == 1 else arrival.bid
            # Cost relative to executable-side touch; includes price only.
            adverse = f.side*(f.price_ticks-touch)*factor
            # Full displayed spread, not a midpoint or fill guarantee.
            spread = (arrival.ask-arrival.bid)*factor
        markouts: list[int | None] = []
        for horizon in policy.horizons_ms:
            b = quote(f.executed_ms+horizon)
            if b is None:
                blockers.add(f"HORIZON_{horizon}_UNKNOWN")
                markouts.append(None)
            else:
                liquidation = b.bid if f.side == 1 else b.ask
                markouts.append(f.side*(liquidation-f.price_ticks)*factor-f.fee_cents)
        reference = (f.side*(f.price_ticks-i.reference_ticks)*factor
                     if f.leg == "ENTRY" else None)
        rows.append(FillDiagnostic(f.fill_id, f.intent, f.quantity, reference, spread, adverse,
                                   f.fee_cents, tuple(markouts), tuple(sorted(blockers))))
    adverse_total = (sum(r.adverse_execution_cents or 0 for r in rows)
                     if all(r.adverse_execution_cents is not None for r in rows) else None)
    horizons = tuple(sum(r.horizon_markouts_cents[j] or 0 for r in rows)
                     if all(r.horizon_markouts_cents[j] is not None for r in rows) else None
                     for j in range(len(policy.horizons_ms)))
    complete = sum(not r.blockers for r in rows)
    values = (stable_hash((scope, fill_claim, quote_claim)), tuple(rows), complete,
              adverse_total, horizons, "COMPLETE" if complete == len(rows) else "UNKNOWN_CELLS")
    return MarkoutReport(*values, stable_hash(("apex-execution-markout-v1", values)))
