"""Conservative offline quote-mark comparisons: no fill or profitability claims."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Quote:
    instrument: str
    event: datetime
    receipt: datetime
    bid: Decimal
    ask: Decimal
    bid_size: int
    ask_size: int

    def __post_init__(self) -> None:
        if (
            not self.instrument
            or self.event.utcoffset() is None or self.receipt.utcoffset() is None
            or self.event > self.receipt
            or not self.bid.is_finite() or not self.ask.is_finite()
            or not Decimal(0) < self.bid <= self.ask
            or type(self.bid_size) is not int or type(self.ask_size) is not int
            or min(self.bid_size, self.ask_size) < 0
        ):
            raise ValueError("invalid quote")


def causal_quote(
    quotes: tuple[Quote, ...], instrument: str, as_of: datetime,
    max_age: timedelta,
) -> Quote | None:
    if as_of.utcoffset() is None or max_age <= timedelta(0):
        raise ValueError("invalid cutoff")
    candidates = tuple(
        q for q in quotes if q.instrument == instrument and q.receipt <= as_of
        and as_of - q.event <= max_age
    )
    if not candidates:
        return None
    newest = max(q.event for q in candidates)
    # If source timestamps tie with conflicting economic observations, abstain.
    tied = {q for q in candidates if q.event == newest}
    if len({(q.bid, q.ask, q.bid_size, q.ask_size) for q in tied}) != 1:
        return None
    return min(tied, key=lambda q: q.receipt)


@dataclass(frozen=True, slots=True)
class MarkStudy:
    instrument: str
    observation_id: str
    known_at: datetime
    exit_at: datetime
    multiplier: int
    quantity: int
    round_trip_fee: Decimal

    def __post_init__(self) -> None:
        if (
            not self.observation_id or not self.instrument
            or self.known_at.utcoffset() is None or self.exit_at.utcoffset() is None
            or self.known_at >= self.exit_at
            or type(self.multiplier) is not int or self.multiplier <= 0
            or type(self.quantity) is not int or self.quantity <= 0
            or not self.round_trip_fee.is_finite() or self.round_trip_fee < 0
        ):
            raise ValueError("invalid study")


@dataclass(frozen=True, slots=True)
class DelayResult:
    observation_id: str
    delay_seconds: int
    net_mark: Decimal | None
    status: str


def delay_grid(
    study: MarkStudy, quotes: tuple[Quote, ...], delays: tuple[int, ...],
    max_age: timedelta,
) -> tuple[DelayResult, ...]:
    """Fixed long quote marks, not assertion of realizable or actual fills."""
    if not delays or len(set(delays)) != len(delays):
        raise ValueError("unique, nonempty delay grid required")
    exit_quote = causal_quote(quotes, study.instrument, study.exit_at, max_age)
    result: list[DelayResult] = []
    for delay in delays:
        if type(delay) is not int or delay < 0 or delay > 86400:
            raise ValueError("invalid delay")
        at = study.known_at + timedelta(seconds=delay)
        if at >= study.exit_at:
            result.append(DelayResult(study.observation_id, delay, None, "INAPPLICABLE"))
            continue
        entry = causal_quote(quotes, study.instrument, at, max_age)
        if entry is None or exit_quote is None:
            result.append(DelayResult(study.observation_id, delay, None, "MISSING_QUOTE"))
            continue
        if entry.ask_size < study.quantity or exit_quote.bid_size < study.quantity:
            result.append(DelayResult(study.observation_id, delay, None, "INSUFFICIENT_SIZE"))
            continue
        mark = (
            (exit_quote.bid - entry.ask) * study.quantity * study.multiplier
            - study.round_trip_fee
        )
        result.append(DelayResult(study.observation_id, delay, mark, "QUOTE_MARK_ONLY"))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class PairedResult:
    total: int
    matched: int
    unknown: int
    mean_delta: Decimal | None


def paired_delta(
    baseline: tuple[DelayResult, ...], challenger: tuple[DelayResult, ...],
) -> PairedResult:
    """Keep a fixed observation roster. Missing pairs never silently disappear."""
    left = {r.observation_id: r for r in baseline}
    right = {r.observation_id: r for r in challenger}
    if not left or len(left) != len(baseline) or len(right) != len(challenger):
        raise ValueError("unique observation roster required")
    if left.keys() != right.keys():
        raise ValueError("unmatched experiment roster")
    deltas: list[Decimal] = []
    for key, a in left.items():
        b = right[key]
        if a.net_mark is not None and b.net_mark is not None:
            deltas.append(b.net_mark - a.net_mark)
    matched = len(deltas)
    # No complete-case mean deceptively presented as population performance.
    mean = sum(deltas, Decimal(0)) / matched if matched == len(left) else None
    return PairedResult(len(left), matched, len(left) - matched, mean)
