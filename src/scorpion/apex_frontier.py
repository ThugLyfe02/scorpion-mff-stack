"""Fixed-signal-horizon entry experiments, with exact economic attribution.

A causal quote replay is a modeled counterfactual, not an actual fill. The
unfiltered, reverse-side, displacement-gated and retracement arms share an
endpoint. No search, optimizer, external venue, or authority is implemented.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from itertools import product

from .apex_futures import ROOTS, TICK_CENTS, Contract, Plan, Quote, Signal, integer
from .provenance import stable_hash

ARMS = ("IMMEDIATE", "REVERSE", "DISPLACEMENT_GATE", "RETRACE")


@dataclass(frozen=True, slots=True)
class FrontierPolicy:
    max_displacement_ticks: int
    retrace_wait_ms: int
    max_spread_ticks: int

    def __post_init__(self) -> None:
        integer(self.max_displacement_ticks, 0, 100_000)
        integer(self.retrace_wait_ms, 1, 120_000)
        integer(self.max_spread_ticks, 1, 1000)


@dataclass(frozen=True, slots=True)
class Book:
    quotes: tuple[Quote, ...]
    clocks: tuple[int, ...]

    def before(self, time: int) -> Quote | None:
        """Strictly before cutoff: no ambiguous equal-time availability."""
        index = bisect_left(self.clocks, time) - 1
        return self.quotes[index] if index >= 0 else None

    def after(self, time: int) -> int:
        return bisect_right(self.clocks, time)


def index_tape(plan: Plan, tape: tuple[Quote, ...]) -> dict[str, Book]:
    if len(tape) > 500_000:
        raise ValueError("frontier tape bound")
    registry = {c.symbol: c for c in plan.contracts}
    buckets: dict[str, list[Quote]] = defaultdict(list)
    for quote in tape:
        c = registry.get(quote.symbol)
        if c is None or not c.start_ms <= quote.event_ms <= quote.received_ms < c.end_ms:
            raise ValueError("frontier quote outside registry")
        bucket = buckets[quote.symbol]
        if bucket and (quote.received_ms <= bucket[-1].received_ms
                       or quote.event_ms <= bucket[-1].event_ms):
            raise ValueError("frontier quote order")
        bucket.append(quote)
    return {key: Book(tuple(rows), tuple(q.received_ms for q in rows))
            for key, rows in buckets.items()}


def _mid2(q: Quote) -> int:
    return q.bid + q.ask


def _usable(q: Quote, at: int, plan: Plan, c: Contract, stress: int) -> bool:
    # Both sides are required for matched placebo and marked path.
    return (q.received_ms <= at and at - q.event_ms <= plan.max_age_ms
            and min(q.bid_size, q.ask_size) >= c.quantity and q.bid > stress)


def _snapshot(book: Book, cutoff: int, plan: Plan, c: Contract,
              stress: int) -> Quote | None:
    q = book.before(cutoff)
    return q if q is not None and _usable(q, cutoff, plan, c, stress) else None


@dataclass(frozen=True, slots=True)
class Decision:
    status: str
    decided_ms: int | None
    displacement_half_ticks: int | None


@dataclass(frozen=True, slots=True)
class Economics:
    # All values in twice US cents, so even odd-cent half ticks are exact.
    source_to_receipt2: int | None
    receipt_to_entry2: int | None
    entry_to_exit_mid2: int
    entry_crossing2: int
    exit_crossing2: int
    fees2: int
    net2: int
    worst_mark2: int
    best_mark2: int


@dataclass(frozen=True, slots=True)
class FrontierRow:
    signal: str
    root: str
    symbol: str | None
    delay_ms: int
    stress_ticks: int
    arm: str
    side: int
    fixed_end_ms: int
    status: str
    decision_ms: int | None = None
    entry_ms: int | None = None
    exit_ms: int | None = None
    displacement_half_ticks: int | None = None
    economics: Economics | None = None

    @property
    def net2(self) -> int | None:
        if self.status == "ABSTAIN":
            return 0
        return self.economics.net2 if self.economics is not None else None


@dataclass(frozen=True, slots=True)
class FrontierReport:
    plan_sha256: str
    tape_sha256: str
    policy_sha256: str
    rows: tuple[FrontierRow, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    verifies_feed: bool = False


def _contracts(plan: Plan, s: Signal, end: int) -> tuple[Contract, Contract] | None:
    pair = [c for root in ROOTS[s.underlying] for c in plan.contracts
            if c.root == root and c.start_ms <= s.received_ms
            and end + plan.max_wait_ms < c.end_ms]
    if len(pair) != 2 or pair[0].symbol[len(pair[0].root):] != (
        pair[1].symbol[len(pair[1].root):]
    ):
        return None
    return pair[0], pair[1]


def _decision(plan: Plan, policy: FrontierPolicy, s: Signal, c: Contract,
              book: Book, cutoff: int, end: int, stress: int, arm: str) -> Decision:
    if cutoff >= end:
        return Decision("WINDOW_EXPIRED", None, None)
    anchor = _snapshot(book, s.received_ms, plan, c, stress)
    observed = _snapshot(book, cutoff, plan, c, stress)
    displacement = (s.side * (_mid2(observed) - _mid2(anchor))
                    if observed is not None and anchor is not None else None)
    if arm in ("IMMEDIATE", "REVERSE"):
        return Decision("ENTER", cutoff, displacement)
    if displacement is None or observed is None or anchor is None:
        return Decision("FEATURE_UNKNOWN", None, None)
    threshold = 2 * policy.max_displacement_ticks
    if displacement <= threshold and observed.ask - observed.bid <= policy.max_spread_ticks:
        return Decision("ENTER", cutoff, displacement)
    if arm == "DISPLACEMENT_GATE":
        return Decision("ABSTAIN", cutoff, displacement)
    # Retracement wait is causal and bounded. Coverage through its deadline is
    # necessary to say there was no trigger; an exhausted tape is unknown.
    deadline = min(cutoff + policy.retrace_wait_ms, end - 1)
    last = observed.received_ms
    start = bisect_left(book.clocks, cutoff)
    for i in range(start, len(book.quotes)):
        q = book.quotes[i]
        now = q.received_ms
        if now - last > plan.max_gap_ms or not _usable(q, now, plan, c, stress):
            return Decision("WAIT_UNKNOWN", None, displacement)
        if now > deadline:
            return Decision("ABSTAIN", deadline, displacement)
        last = now
        move = s.side * (_mid2(q) - _mid2(anchor))
        if (now > cutoff and q.event_ms > cutoff and move <= threshold
                and q.ask - q.bid <= policy.max_spread_ticks):
            return Decision("ENTER", now, displacement)
    return Decision("WAIT_UNKNOWN", None, displacement)


def _forward(book: Book, plan: Plan, cutoff: int, max_time: int) -> int | None:
    for i in range(book.after(cutoff), len(book.quotes)):
        q = book.quotes[i]
        if q.received_ms > min(max_time, cutoff + plan.max_wait_ms):
            return None
        if q.event_ms > cutoff:
            return i
    return None


def _economics(plan: Plan, s: Signal, c: Contract, book: Book,
               entry_index: int, exit_index: int, side: int, stress: int) -> Economics | None:
    entry, exit_quote = book.quotes[entry_index], book.quotes[exit_index]
    unit = TICK_CENTS[c.root] * c.quantity
    fees2 = c.fee_cents * c.quantity * 4
    entry_price = entry.price(side, stress)
    exit_price = exit_quote.price(-side, stress)
    cross_in2 = side * (2 * entry_price - _mid2(entry)) * unit
    cross_out2 = side * (_mid2(exit_quote) - 2 * exit_price) * unit
    gross2 = side * (_mid2(exit_quote) - _mid2(entry)) * unit
    net2 = gross2 - cross_in2 - cross_out2 - fees2
    if net2 != 2 * side * (exit_price - entry_price) * unit - fees2:
        raise AssertionError("exact economic reconciliation broken")
    worst = best = 0
    last = entry.received_ms
    for i in range(entry_index, exit_index + 1):
        q = book.quotes[i]
        if q.received_ms - last > plan.max_gap_ms or not _usable(
            q, q.received_ms, plan, c, stress
        ):
            return None
        last = q.received_ms
        mark = 2 * side * (q.price(-side, stress) - entry_price) * unit - fees2
        worst, best = min(worst, mark), max(best, mark)
    source = _snapshot(book, s.event_ms, plan, c, stress)
    receipt = _snapshot(book, s.received_ms, plan, c, stress)
    source_receipt = (side * (_mid2(receipt) - _mid2(source)) * unit
                      if source is not None and receipt is not None else None)
    receipt_entry = (side * (_mid2(entry) - _mid2(receipt)) * unit
                     if receipt is not None else None)
    return Economics(source_receipt, receipt_entry, gross2, cross_in2, cross_out2,
                     fees2, net2, worst, best)


def _run(plan: Plan, policy: FrontierPolicy, s: Signal, c: Contract, book: Book,
         delay: int, stress: int, arm: str, end: int) -> FrontierRow:
    side = -s.side if arm == "REVERSE" else s.side
    prefix = (s.identity, c.root, c.symbol, delay, stress, arm, side, end)
    d = _decision(plan, policy, s, c, book, s.received_ms + delay, end, stress, arm)
    if d.status != "ENTER" or d.decided_ms is None:
        return FrontierRow(*prefix, d.status, d.decided_ms,
                           displacement_half_ticks=d.displacement_half_ticks)
    entry_i = _forward(book, plan, d.decided_ms, end - 1)
    exit_i = _forward(book, plan, end, end + plan.max_wait_ms)
    if entry_i is None or exit_i is None or entry_i >= exit_i:
        return FrontierRow(*prefix, "ENDPOINT_UNKNOWN", d.decided_ms,
                           displacement_half_ticks=d.displacement_half_ticks)
    entry, exit_quote = book.quotes[entry_i], book.quotes[exit_i]
    econ = _economics(plan, s, c, book, entry_i, exit_i, side, stress)
    return FrontierRow(*prefix, "MODELED" if econ is not None else "PATH_UNKNOWN", d.decided_ms,
                       entry.received_ms, exit_quote.received_ms,
                       d.displacement_half_ticks, econ)


def analyze_frontier(plan: Plan, tape: tuple[Quote, ...],
                     policy: FrontierPolicy) -> FrontierReport:
    """Evaluate fixed roster, never select a winner or holdout."""
    books = index_tape(plan, tape)
    cells = len(plan.signals) * len(plan.delays_ms) * len(plan.stress_ticks)
    if cells * len(ARMS) * 2 > 100_000:
        raise ValueError("frontier bounded work")
    work = 0
    empty = Book((), ())
    rows: list[FrontierRow] = []
    for s, delay, stress in product(plan.signals, plan.delays_ms, plan.stress_ticks):
        end = s.received_ms + plan.horizon_ms
        pair = _contracts(plan, s, end)
        for root, arm in product(ROOTS[s.underlying], ARMS):
            if s.kind != "DIRECTIONAL" or pair is None:
                status = "NON_DIRECTIONAL" if s.kind != "DIRECTIONAL" else "ROLL_UNKNOWN"
                rows.append(FrontierRow(s.identity, root, None, delay, stress, arm,
                                        -s.side if arm == "REVERSE" else s.side, end, status))
            else:
                c = next(c for c in pair if c.root == root)
                book = books.get(c.symbol, empty)
                # Snapshot lookups are indexed. Scans cannot exceed the fixed
                # signal horizon, max-wait tail and one boundary observation.
                lo = bisect_left(book.clocks, s.received_ms)
                hi = bisect_right(book.clocks, end + plan.max_wait_ms)
                work += max(0, hi-lo) + 1
                if work > 8_000_000:
                    raise ValueError("frontier bounded work; partition by sessions")
                rows.append(_run(plan, policy, s, c, book, delay, stress, arm, end))
    material = (stable_hash(plan), stable_hash(tape), stable_hash(policy), tuple(rows))
    return FrontierReport(*material, stable_hash(("apex-frontier-v1", material)))
