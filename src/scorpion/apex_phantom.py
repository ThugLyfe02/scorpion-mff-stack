"""Predeclared time-shift negative controls, not randomization or inference.

Retain every planned source/offset pair, exclude overlapping original signal
windows and contract changes, and use same-side fixed-horizon quote replay.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace

from .apex_evidence_envelope import ExactMean
from .apex_frontier import Book, FrontierPolicy, _contracts, _run, index_tape
from .apex_futures import ROOTS, Plan, Quote, Signal, integer
from .provenance import stable_hash

_DAY = 86400000
_MAX_TIME = 4_102_444_800_000


@dataclass(frozen=True, slots=True)
class PhantomPolicy:
    offsets_ms: tuple[int, ...]
    delay_ms: int
    stress_ticks: int
    clip_cents: int

    def __post_init__(self) -> None:
        if (not 1 <= len(self.offsets_ms) <= 8
                or self.offsets_ms != tuple(sorted(set(self.offsets_ms)))
                or 0 in self.offsets_ms):
            raise ValueError("nonzero sorted unique offsets")
        for offset in self.offsets_ms:
            integer(offset, -43_200_000, 43_200_000)
        integer(self.delay_ms, 0, 120_000)
        integer(self.stress_ticks, 0, 100)
        integer(self.clip_cents, 1, 100_000_000)


@dataclass(frozen=True, slots=True)
class PhantomRow:
    signal: str
    root: str
    offset_ms: int
    placebo_receipt_ms: int
    status: str
    original_net2: int | None
    placebo_net2: int | None
    original_exit_ms: int | None = None
    placebo_exit_ms: int | None = None


@dataclass(frozen=True, slots=True)
class PhantomCell:
    root: str
    offset_ms: int
    roster: int
    non_directional: int
    eligible: int
    matched: int
    overlap: int
    unknown: int
    raw_matched_delta2: int | None
    lower: ExactMean | None
    upper: ExactMean | None


@dataclass(frozen=True, slots=True)
class PhantomReport:
    plan_sha256: str
    tape_sha256: str
    policy_sha256: str
    rows: tuple[PhantomRow, ...]
    cells: tuple[PhantomCell, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    randomizes_time: bool = False
    establishes_statistical_significance: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def _overlap(s: Signal, plan: Plan) -> bool:
    start, end = s.event_ms, s.received_ms+plan.horizon_ms+plan.max_wait_ms
    # All underlying families: correlated activity is not a clean placebo.
    # Closed windows intentionally reject boundary ties.
    return any(start <= a.received_ms+plan.horizon_ms+plan.max_wait_ms
               and a.event_ms <= end for a in plan.signals)


def analyze_phantom(plan: Plan, tape: tuple[Quote, ...], policy: PhantomPolicy,
                    frontier_policy: FrontierPolicy) -> PhantomReport:
    if policy.delay_ms not in plan.delays_ms or policy.stress_ticks not in plan.stress_ticks:
        raise ValueError("placebo must use declared grid")
    books = index_tape(plan, tape)
    empty = Book((), ())
    rows: list[PhantomRow] = []
    work = 0
    max_end_delta = plan.horizon_ms+plan.max_wait_ms

    def charge(book: Book, s: Signal) -> None:
        nonlocal work
        work += book.after(s.received_ms+max_end_delta)-bisect_left(
            book.clocks, s.received_ms
        )+1
        if work > 8_000_000:
            raise ValueError("placebo work bound")

    for s in plan.signals:
        end = s.received_ms+plan.horizon_ms
        pair = _contracts(plan, s, end)
        for root in ROOTS[s.underlying]:
            original = None
            if pair is not None and s.kind == "DIRECTIONAL":
                c = next(c for c in pair if c.root == root)
                book = books.get(c.symbol, empty)
                charge(book, s)
                original = _run(plan, frontier_policy, s, c, book, policy.delay_ms,
                                policy.stress_ticks, "IMMEDIATE", end)
            for offset in policy.offsets_ms:
                new_receipt, new_event = s.received_ms+offset, s.event_ms+offset
                prefix = (s.identity, root, offset, new_receipt)
                orig_net = original.net2 if original is not None else None
                orig_exit = original.exit_ms if original is not None else None
                status = None
                if s.kind != "DIRECTIONAL":
                    status = "NON_DIRECTIONAL"
                elif (new_event < 1 or new_receipt+max_end_delta > _MAX_TIME
                      or len({s.event_ms//_DAY, new_event//_DAY,
                              (s.received_ms+max_end_delta)//_DAY,
                              (new_receipt+max_end_delta)//_DAY}) != 1):
                    status = "CLOCK_OR_UTC_DAY_MISMATCH"
                elif pair is None:
                    status = "ROLL_UNKNOWN"
                if status is not None:
                    rows.append(PhantomRow(*prefix, status, orig_net, None, orig_exit))
                    continue
                shifted = replace(s, event_ms=new_event, received_ms=new_receipt)
                shifted_pair = _contracts(plan, shifted, new_receipt+plan.horizon_ms)
                if _overlap(shifted, plan):
                    rows.append(PhantomRow(*prefix, "ORIGINAL_WINDOW_OVERLAP",
                                           orig_net, None, orig_exit))
                    continue
                if shifted_pair != pair or shifted_pair is None:
                    rows.append(PhantomRow(*prefix, "CONTRACT_MISMATCH",
                                           orig_net, None, orig_exit))
                    continue
                contract = next(c for c in shifted_pair if c.root == root)
                book = books.get(contract.symbol, empty)
                charge(book, shifted)
                placebo = _run(plan, frontier_policy, shifted, contract, book,
                               policy.delay_ms, policy.stress_ticks, "IMMEDIATE",
                               new_receipt+plan.horizon_ms)
                status = "MATCHED" if orig_net is not None and placebo.net2 is not None else (
                    "OUTCOME_UNKNOWN"
                )
                rows.append(PhantomRow(*prefix, status, orig_net, placebo.net2,
                                       orig_exit, placebo.exit_ms))
    cells = []
    cap = 2*policy.clip_cents
    for root in sorted({r.root for r in rows}):
        for offset in policy.offsets_ms:
            group = [r for r in rows if r.root == root and r.offset_ms == offset]
            scoped = [r for r in group if r.status != "NON_DIRECTIONAL"]
            deltas = [r.original_net2-r.placebo_net2 for r in scoped
                      if r.status == "MATCHED" and r.original_net2 is not None
                      and r.placebo_net2 is not None]
            missing = len(scoped)-len(deltas)
            clipped = sum(max(-cap, min(cap, v)) for v in deltas)
            cells.append(PhantomCell(
                root, offset, len(group), len(group)-len(scoped), len(scoped),
                len(deltas), sum(r.status == "ORIGINAL_WINDOW_OVERLAP" for r in scoped),
                missing, sum(deltas) if deltas else None,
                ExactMean(clipped-missing*cap, len(scoped)) if scoped else None,
                ExactMean(clipped+missing*cap, len(scoped)) if scoped else None,
            ))
    material = (stable_hash(plan), stable_hash(tape), stable_hash((policy, frontier_policy)),
                tuple(rows), tuple(cells))
    return PhantomReport(*material, stable_hash(("apex-phantom-v1", material)))
