"""Matched, predecision entry filters with explicit abstention and missingness.

These are research hypotheses, not qualified alpha or trade instructions.
Displayed size imbalance is not order flow. No policy is optimized on the tape.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .apex_futures import Plan, Quote, Report, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class EntryPlan:
    lookback_ms: int
    max_spread_ticks: int
    min_depth: int
    imbalance_bps: int
    momentum_ticks: int

    def __post_init__(self) -> None:
        integer(self.lookback_ms, 1, 120_000)
        integer(self.max_spread_ticks, 1, 1000)
        integer(self.min_depth, 1, 1_000_000)
        integer(self.imbalance_bps, 0, 10000)
        integer(self.momentum_ticks, 1, 100000)


@dataclass(frozen=True, slots=True)
class EntryCell:
    root: str
    delay_ms: int
    stress_ticks: int
    gate: str
    planned: int
    admitted: int
    abstained: int
    unknown: int
    matched: int
    matched_delta_cents: int | None


@dataclass(frozen=True, slots=True)
class EntryReport:
    replay_sha256: str
    policy_sha256: str
    cells: tuple[EntryCell, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


# A cell's status is intentionally not stored as a recommendation.
_GATES = ("SPREAD_DEPTH", "DISPLAYED_IMBALANCE", "MOMENTUM_CONFIRM", "EXHAUSTION_AVOID")


def _decisions(
    quote: Quote, prior: Quote | None, side: int, gate: EntryPlan,
) -> tuple[bool | None, ...]:
    liquid = (quote.ask - quote.bid <= gate.max_spread_ticks
              and min(quote.bid_size, quote.ask_size) >= gate.min_depth)
    depth = quote.bid_size + quote.ask_size
    imbalance = side * (quote.bid_size - quote.ask_size) * 10000
    aligned = imbalance >= gate.imbalance_bps * depth
    if prior is None:
        return (liquid, liquid and aligned, None, None)
    # Twice midpoint, exact in ticks: no floating-point or price rounding.
    momentum = side * (quote.bid + quote.ask - prior.bid - prior.ask)
    return (liquid, liquid and aligned,
            liquid and momentum >= 2 * gate.momentum_ticks,
            liquid and 0 <= momentum <= 2 * gate.momentum_ticks)


def entry_diagnostics(plan: Plan, tape: tuple[Quote, ...], report: Report,
                      gate: EntryPlan) -> EntryReport:
    if report.plan_sha256 != stable_hash(plan) or report.tape_sha256 != stable_hash(tape):
        raise ValueError("entry lab replay mismatch")
    # Only consume results recomputed from the pinned inputs by the caller;
    # independently reject a modified report digest.
    material = (report.plan_sha256, report.tape_sha256, report.outcomes, report.comparisons)
    if report.report_sha256 != stable_hash(("apex-futures-v1", material)):
        raise ValueError("entry lab report digest mismatch")
    grouped: dict[str, list[Quote]] = defaultdict(list)
    for q in tape:
        grouped[q.symbol].append(q)
    times = {key: [q.received_ms for q in values] for key, values in grouped.items()}
    signals = {s.identity: s for s in plan.signals}
    observations: dict[tuple[str, int, int, str], list[tuple[bool | None, int | None]]] = (
        defaultdict(list)
    )
    for row in report.outcomes:
        if row.policy != "HOLD":
            continue
        signal = signals[row.signal]
        cutoff = signal.received_ms + row.delay_ms
        decisions: tuple[bool | None, ...] = (None,) * len(_GATES)
        if row.symbol is not None and row.symbol in times:
            clock = times[row.symbol]
            index = bisect_right(clock, cutoff) - 1
            quotes = grouped[row.symbol]
            if index >= 0:
                quote = quotes[index]
                if cutoff - quote.event_ms <= plan.max_age_ms:
                    j = bisect_right(clock, cutoff - gate.lookback_ms) - 1
                    prior = quotes[j] if j >= 0 else None
                    if prior is not None and (
                        cutoff - gate.lookback_ms - prior.event_ms > plan.max_age_ms
                        or prior.received_ms >= quote.received_ms
                    ):
                        prior = None
                    decisions = _decisions(quote, prior, signal.side, gate)
        for name, decision in zip(_GATES, decisions, strict=True):
            observations[(row.root, row.delay_ms, row.stress_ticks, name)].append(
                (decision, row.net_cents)
            )
    cells: list[EntryCell] = []
    for key, values in sorted(observations.items()):
        admitted = sum(decision is True for decision, _ in values)
        abstained = sum(decision is False for decision, _ in values)
        deltas = [-pnl if decision is False else 0 for decision, pnl in values
                  if decision is not None and pnl is not None]
        cells.append(EntryCell(*key, len(values), admitted, abstained,
                               len(values)-admitted-abstained, len(deltas),
                               sum(deltas) if deltas else None))
    material2 = (report.report_sha256, stable_hash(gate), tuple(cells))
    return EntryReport(*material2, stable_hash(("apex-entry-v1", material2)))
