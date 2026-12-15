"""Explicitly illustrative fixed and closed-trade trailing loss barriers."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_futures import Outcome, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Barrier:
    loss_cents: int
    target_cents: int
    trailing_closed: bool

    def __post_init__(self) -> None:
        integer(self.loss_cents, 1, 100_000_000)
        integer(self.target_cents, 1, 100_000_000)
        if type(self.trailing_closed) is not bool:
            raise ValueError("trailing flag")


@dataclass(frozen=True, slots=True)
class Path:
    status: str
    attempted: int
    total: int
    closed_cents: int
    peak_closed_cents: int
    failure_signal: str | None
    report_sha256: str
    authority: str = "ILLUSTRATIVE_RESEARCH_ONLY"
    verifies_prop_firm_rules: bool = False
    authorizes_orders: bool = False


def survival(rows: tuple[Outcome, ...], barrier: Barrier) -> Path:
    """Input is a fixed, chronological, sequential single-arm roster.

    Missing execution data blocks the conclusion. Overlapping trades are refused.
    This is not an intraday trailing threshold, real firm model or payout forecast.
    """
    if not rows or len({r.signal for r in rows}) != len(rows):
        raise ValueError("nonempty unique roster required")
    if len({(r.root, r.policy, r.delay_ms, r.stress_ticks) for r in rows}) != 1:
        raise ValueError("one fixed arm required")
    previous_end = 0
    equity = peak = attempted = 0
    status = "TARGET_NOT_REACHED"
    failure = None
    for row in rows:
        attempted += 1
        if (row.status != "MODELED" or row.entry is None or not row.exits
                or row.net_cents is None or row.worst_mark_cents is None):
            status, failure = "UNKNOWN", row.signal
            break
        if row.entry.received_ms <= previous_end:
            raise ValueError("overlapping or unordered positions")
        previous_end = row.exits[-1].received_ms
        floor = (peak if barrier.trailing_closed else 0) - barrier.loss_cents
        if equity + min(row.worst_mark_cents, row.net_cents) <= floor:
            status, failure = "MODELED_BREACH", row.signal
            break
        equity += row.net_cents
        peak = max(peak, equity)
        if equity >= barrier.target_cents:
            status = "MODELED_TARGET"
            break
    material = (status, attempted, len(rows), equity, peak, failure)
    return Path(*material, stable_hash(("apex-barrier-v1", rows, barrier, material)))
