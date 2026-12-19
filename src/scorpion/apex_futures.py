"""APEX: offline, matched futures signal-transfer and exit-policy diagnostics.

Prices are integer CME ticks and money is integer US cents. No venue, publisher,
broker, trading permission, strategy promotion, or actual fill is implemented.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from itertools import product

from .provenance import stable_hash

# cents per 0.25 index point; micros require ten contracts for one mini.
TICK_CENTS = {"NQ": 500, "MNQ": 50, "ES": 1250, "MES": 125}
ROOTS = {"QQQ": ("NQ", "MNQ"), "SPY": ("ES", "MES")}
_POLICIES = ("HOLD", "SPLIT", "TRAIL", "SPLIT_TRAIL")
_MODES = ("DIRECTIONAL", "VOLATILITY", "UNKNOWN")
_MAX_TIME = 4_102_444_800_000  # UTC milliseconds through 2099


def integer(value: object, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("integer range/type")
    return value


def identifier(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        raise ValueError("invalid identifier")


@dataclass(frozen=True, slots=True)
class Contract:
    root: str
    symbol: str
    start_ms: int
    end_ms: int
    fee_cents: int  # assumed all-in fee per contract per side

    def __post_init__(self) -> None:
        if self.root not in TICK_CENTS or not re.fullmatch(
            self.root + r"[HMUZ]20[2-9][0-9]", self.symbol
        ):
            raise ValueError("explicit quarterly dated contract required")
        integer(self.start_ms, 1, _MAX_TIME)
        integer(self.end_ms, self.start_ms + 1, _MAX_TIME)
        integer(self.fee_cents, 1, 100_000)

    @property
    def quantity(self) -> int:
        return 10 if self.root.startswith("M") else 1


@dataclass(frozen=True, slots=True)
class Signal:
    identity: str
    underlying: str
    side: int
    kind: str
    event_ms: int
    received_ms: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        if self.underlying not in ROOTS or self.kind not in _MODES:
            raise ValueError("unsupported signal")
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("direction")
        integer(self.event_ms, 1, _MAX_TIME)
        integer(self.received_ms, self.event_ms, _MAX_TIME)


@dataclass(frozen=True, slots=True)
class Quote:
    symbol: str
    event_ms: int
    received_ms: int
    bid: int
    ask: int
    bid_size: int
    ask_size: int

    def __post_init__(self) -> None:
        identifier(self.symbol)
        integer(self.event_ms, 1, _MAX_TIME)
        integer(self.received_ms, self.event_ms, _MAX_TIME)
        integer(self.bid, 1, 10_000_000)
        integer(self.ask, self.bid + 1, 10_000_000)
        integer(self.bid_size, 0, 1_000_000)
        integer(self.ask_size, 0, 1_000_000)

    def executable(self, side: int, quantity: int) -> bool:
        return (self.ask_size if side == 1 else self.bid_size) >= quantity

    def price(self, side: int, stress_ticks: int) -> int:
        return self.ask + stress_ticks if side == 1 else self.bid - stress_ticks


@dataclass(frozen=True, slots=True)
class Plan:
    signals: tuple[Signal, ...]
    contracts: tuple[Contract, ...]
    delays_ms: tuple[int, ...]
    stress_ticks: tuple[int, ...]
    horizon_ms: int
    max_wait_ms: int
    max_age_ms: int
    max_gap_ms: int
    stop_ticks: int
    target_ticks: int
    trail_ticks: int

    def __post_init__(self) -> None:
        if not 1 <= len(self.signals) <= 2000 or not 1 <= len(self.contracts) <= 128:
            raise ValueError("roster bound")
        if len({s.identity for s in self.signals}) != len(self.signals):
            raise ValueError("duplicate signal")
        if len({c.symbol for c in self.contracts}) != len(self.contracts):
            raise ValueError("duplicate contract")
        for root in TICK_CENTS:
            windows = sorted((c.start_ms, c.end_ms) for c in self.contracts if c.root == root)
            if any(a[1] > b[0] for a, b in zip(windows, windows[1:], strict=False)):
                raise ValueError("overlapping active contract windows")
        for grid, bound in ((self.delays_ms, 120_000), (self.stress_ticks, 100)):
            if not 1 <= len(grid) <= 8 or grid != tuple(sorted(set(grid))) or grid[0] != 0:
                raise ValueError("grid must include zero baseline and be sorted unique")
            for value in grid:
                integer(value, 0, bound)
        integer(self.horizon_ms, 1, 3_600_000)
        integer(self.max_wait_ms, 1, 60_000)
        integer(self.max_age_ms, 0, 60_000)
        integer(self.max_gap_ms, 1, 60_000)
        for value in (self.stop_ticks, self.target_ticks, self.trail_ticks):
            integer(value, 1, 100_000)


@dataclass(frozen=True, slots=True)
class Fill:
    received_ms: int
    ticks: int
    quantity: int
    reason: str


@dataclass(frozen=True, slots=True)
class Outcome:
    signal: str
    root: str
    symbol: str | None
    policy: str
    delay_ms: int
    stress_ticks: int
    status: str
    entry: Fill | None = None
    exits: tuple[Fill, ...] = ()
    net_cents: int | None = None
    worst_mark_cents: int | None = None
    best_mark_cents: int | None = None


def resolve(plan: Plan, signal: Signal, delay: int) -> tuple[Contract, Contract] | None:
    """Require a matched mini/micro maturity covering the entire possible path."""
    start = signal.received_ms + delay
    end = start + plan.max_wait_ms + plan.horizon_ms + plan.max_gap_ms + plan.max_wait_ms
    candidates = [
        c for root in ROOTS[signal.underlying] for c in plan.contracts
        if c.root == root and c.start_ms <= start and end < c.end_ms
    ]
    if len(candidates) != 2 or candidates[0].symbol[len(candidates[0].root):] != (
        candidates[1].symbol[len(candidates[1].root):]
    ):
        return None
    return candidates[0], candidates[1]


def replay(
    plan: Plan, signal: Signal, contract: Contract, quotes: tuple[Quote, ...],
    policy: str, delay: int, stress: int,
) -> Outcome:
    """One conservative top-of-book scenario, not a realized fill.

    At most one order decision per received quote. Exit decisions use a later
    received quote; a missing, stale, or insufficient-size quote fails the path.
    A stop is a trigger, not a guaranteed fill price.
    """
    root = contract.root
    base = (signal.identity, root, contract.symbol, policy, delay, stress)
    if policy in ("SPLIT", "SPLIT_TRAIL") and contract.quantity == 1:
        return Outcome(*base, "INAPPLICABLE_GRANULARITY")
    decision = signal.received_ms + delay
    entry: Fill | None = None
    remaining = contract.quantity
    exits: list[Fill] = []
    realized = 0
    worst = best = 0
    high = 0
    last = decision
    pending: tuple[int, str, int] | None = None
    split = False
    tick_value = TICK_CENTS[root]
    for quote in quotes:
        now = quote.received_ms
        if now <= decision:
            continue
        if entry is None:
            if now > decision + plan.max_wait_ms:
                break
            # A pre-decision exchange event is not an executable forward quote.
            if quote.event_ms <= decision:
                continue
            if (quote.bid <= stress or now - quote.event_ms > plan.max_age_ms
                    or not quote.executable(signal.side, remaining)):
                return Outcome(*base, "ENTRY_UNAVAILABLE")
            entry = Fill(now, quote.price(signal.side, stress), remaining, "ENTRY")
            last = now
            realized = -remaining * contract.fee_cents
        else:
            if (now - last > plan.max_gap_ms or now - quote.event_ms > plan.max_age_ms
                    or now > entry.received_ms + plan.horizon_ms + plan.max_gap_ms
                    + plan.max_wait_ms):
                return Outcome(*base, "PATH_UNAVAILABLE", entry, tuple(exits))
            last = now
            if pending is not None:
                quantity, reason, triggered = pending
                if (quote.bid <= stress or now > triggered + plan.max_wait_ms
                        or quote.event_ms <= triggered
                        or not quote.executable(-signal.side, quantity)):
                    return Outcome(*base, "EXIT_UNAVAILABLE", entry, tuple(exits))
                price = quote.price(-signal.side, stress)
                realized += quantity * (
                    signal.side * (price - entry.ticks) * tick_value - contract.fee_cents
                )
                exits.append(Fill(now, price, quantity, reason))
                remaining -= quantity
                pending = None
                if not remaining:
                    return Outcome(*base, "MODELED", entry, tuple(exits), realized,
                                   min(worst, realized), max(best, realized))
        assert entry is not None
        if quote.bid <= stress or not quote.executable(-signal.side, remaining):
            return Outcome(*base, "MARK_UNAVAILABLE", entry, tuple(exits))
        mark_ticks = signal.side * (quote.price(-signal.side, stress) - entry.ticks)
        marked = realized + remaining * (mark_ticks * tick_value - contract.fee_cents)
        worst, best = min(worst, marked), max(best, marked)
        high = max(high, mark_ticks)
        # Priority: fixed horizon, safety stop, trailing stop, then one partial exit.
        if now >= entry.received_ms + plan.horizon_ms:
            pending = (remaining, "HORIZON", now)
        elif mark_ticks <= -plan.stop_ticks:
            pending = (remaining, "STOP", now)
        elif (policy in ("TRAIL", "SPLIT_TRAIL") and high >= plan.target_ticks
              and mark_ticks <= high - plan.trail_ticks):
            pending = (remaining, "TRAIL", now)
        elif policy in ("SPLIT", "SPLIT_TRAIL") and not split and mark_ticks >= plan.target_ticks:
            split = True
            pending = (contract.quantity // 2, "PARTIAL", now)
    return Outcome(*base, "ENTRY_UNAVAILABLE" if entry is None else "PATH_UNAVAILABLE",
                   entry, tuple(exits))


@dataclass(frozen=True, slots=True)
class Comparison:
    root: str
    policy: str
    delay_ms: int
    stress_ticks: int
    planned: int
    modeled: int
    net_cents: int | None
    matched: int
    paired_delta_cents: int | None
    same_root_hold_matched: int
    exit_policy_delta_cents: int | None
    zero_delay_matched: int
    delay_delta_cents: int | None
    zero_stress_matched: int
    stress_delta_cents: int | None


@dataclass(frozen=True, slots=True)
class Report:
    plan_sha256: str
    tape_sha256: str
    outcomes: tuple[Outcome, ...]
    comparisons: tuple[Comparison, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authenticates_market_data: bool = False
    holdout_eligible: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def evaluate(plan: Plan, tape: tuple[Quote, ...]) -> Report:
    if (len(tape) > 500_000 or len(plan.signals) * len(plan.delays_ms)
            * len(plan.stress_ticks) * len(_POLICIES) * 2 > 100_000):
        raise ValueError("tape bound")
    registry = {c.symbol: c for c in plan.contracts}
    grouped: dict[str, list[Quote]] = defaultdict(list)
    for quote in tape:
        contract = registry.get(quote.symbol)
        if contract is None or not (
            contract.start_ms <= quote.event_ms <= quote.received_ms < contract.end_ms
        ):
            raise ValueError("quote outside independently supplied contract window")
        previous = grouped[quote.symbol]
        if previous and (quote.received_ms <= previous[-1].received_ms
                         or quote.event_ms <= previous[-1].event_ms):
            raise ValueError("duplicate or reordered quote")
        previous.append(quote)
    immutable = {key: tuple(values) for key, values in grouped.items()}
    # Bound actual candidate-window quote visits rather than unrelated history.
    # A missing/stale next quote beyond the maximal path still yields PATH_UNAVAILABLE.
    clocks = {k: tuple(q.received_ms for q in v) for k, v in immutable.items()}
    work = 0
    rows: list[Outcome] = []
    for signal, delay, stress in product(plan.signals, plan.delays_ms, plan.stress_ticks):
        pair = resolve(plan, signal, delay)
        for root, policy in product(ROOTS[signal.underlying], _POLICIES):
            if signal.kind != "DIRECTIONAL" or pair is None:
                status = "NON_DIRECTIONAL" if signal.kind != "DIRECTIONAL" else "ROLL_UNAVAILABLE"
                rows.append(Outcome(signal.identity, root, None, policy, delay, stress, status))
            else:
                contract = next(c for c in pair if c.root == root)
                decision = signal.received_ms + delay
                limit = (decision + plan.max_wait_ms + plan.horizon_ms
                         + plan.max_gap_ms + plan.max_wait_ms)
                times = clocks.get(contract.symbol, ())
                start = bisect_right(times, decision)
                stop = bisect_right(times, limit)
                work += stop - start
                if work > 8_000_000:
                    raise ValueError("replay work bound; partition by fixed sessions")
                rows.append(replay(plan, signal, contract,
                                   immutable.get(contract.symbol, ())[start:stop],
                                   policy, delay, stress))
    lookup = {(r.signal, r.root, r.policy, r.delay_ms, r.stress_ticks): r for r in rows}
    summaries: list[Comparison] = []
    cells: dict[tuple[str, str, int, int], list[Outcome]] = defaultdict(list)
    for row in rows:
        cells[(row.root, row.policy, row.delay_ms, row.stress_ticks)].append(row)
    for (root, policy, delay, stress), cell in sorted(cells.items()):
        modeled = [r for r in cell if r.net_cents is not None]
        # Compare every policy with matched full-size HOLD of same family and cost/delay.
        full = root[1:] if root.startswith("M") else root
        differences: list[int] = []
        exit_deltas: list[int] = []
        delay_deltas: list[int] = []
        stress_deltas: list[int] = []
        for row in modeled:
            baseline = lookup[(row.signal, full, "HOLD", delay, stress)]
            if row.net_cents is not None and baseline.net_cents is not None:
                differences.append(row.net_cents - baseline.net_cents)
            same_root_hold = lookup[(row.signal, root, "HOLD", delay, stress)]
            if row.net_cents is not None and same_root_hold.net_cents is not None:
                exit_deltas.append(row.net_cents - same_root_hold.net_cents)
            zero_delay = lookup[(row.signal, root, policy, 0, stress)]
            zero_stress = lookup[(row.signal, root, policy, delay, 0)]
            if row.net_cents is not None and zero_delay.net_cents is not None:
                delay_deltas.append(row.net_cents - zero_delay.net_cents)
            if row.net_cents is not None and zero_stress.net_cents is not None:
                stress_deltas.append(row.net_cents - zero_stress.net_cents)
        summaries.append(Comparison(
            root, policy, delay, stress, len(cell), len(modeled),
            sum(r.net_cents for r in modeled if r.net_cents is not None) if modeled else None,
            len(differences), sum(differences) if differences else None,
            len(exit_deltas), sum(exit_deltas) if exit_deltas else None,
            len(delay_deltas), sum(delay_deltas) if delay_deltas else None,
            len(stress_deltas), sum(stress_deltas) if stress_deltas else None,
        ))
    material = (stable_hash(plan), stable_hash(tape), tuple(rows), tuple(summaries))
    return Report(*material, stable_hash(("apex-futures-v1", material)))
