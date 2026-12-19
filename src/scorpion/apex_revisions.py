"""Receipt-causal signal invalidation audit over fixed original signal roster.

No retroactive deletion of an originally actionable thesis. A material edit
invalidates the original thesis; processing a replacement is a separate experiment.
Coverage declarations are internally checked, not authenticated source evidence.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

from .apex_frontier import (
    Book,
    Economics,
    _contracts,
    _economics,
    _forward,
    index_tape,
)
from .apex_futures import ROOTS, Contract, Plan, Quote, Signal, identifier, integer
from .provenance import stable_hash

_MAX_TIME = 4_102_444_800_000


@dataclass(frozen=True, slots=True)
class RevisionEvent:
    signal: str
    sequence: int
    event_ms: int
    received_ms: int
    kind: str

    def __post_init__(self) -> None:
        identifier(self.signal)
        integer(self.sequence, 1, 1_000_000)
        integer(self.event_ms, 1, _MAX_TIME)
        integer(self.received_ms, self.event_ms, _MAX_TIME)
        if self.kind not in ("CANCEL", "MATERIAL_EDIT", "NONMATERIAL_EDIT"):
            raise ValueError("revision kind")


@dataclass(frozen=True, slots=True)
class Coverage:
    signal: str
    last_sequence: int
    through_ms: int

    def __post_init__(self) -> None:
        identifier(self.signal)
        integer(self.last_sequence, 0, 1_000_000)
        integer(self.through_ms, 1, _MAX_TIME)


@dataclass(frozen=True, slots=True)
class RevisionHistory:
    signal: str
    through_ms: int
    invalidated_ms: int | None
    event_count: int


def admit_revisions(plan: Plan, coverage: tuple[Coverage, ...],
                    events: tuple[RevisionEvent, ...]) -> dict[str, RevisionHistory]:
    if len(events) > 100_000:
        raise ValueError("revision event bound")
    signals = {s.identity: s for s in plan.signals}
    declarations = {c.signal: c for c in coverage}
    if len(declarations) != len(coverage) or set(declarations) != set(signals):
        raise ValueError("complete revision coverage roster required")
    groups: dict[str, list[RevisionEvent]] = {key: [] for key in signals}
    for e in events:
        if e.signal not in groups:
            raise ValueError("revision outside original roster")
        groups[e.signal].append(e)
    result = {}
    for key, s in signals.items():
        c = declarations[key]
        rows = groups[key]
        if c.through_ms < s.received_ms or c.last_sequence != len(rows):
            raise ValueError("revision coverage mismatch")
        previous_event, previous_receipt = s.event_ms, s.received_ms
        invalidated = None
        for i, e in enumerate(rows, 1):
            if (e.sequence != i or e.event_ms < previous_event
                    or not previous_receipt < e.received_ms <= c.through_ms):
                raise ValueError("revision order, sequence or coverage")
            if invalidated is None and e.kind != "NONMATERIAL_EDIT":
                invalidated = e.received_ms
            previous_event, previous_receipt = e.event_ms, e.received_ms
        result[key] = RevisionHistory(key, c.through_ms, invalidated, len(rows))
    return result


@dataclass(frozen=True, slots=True)
class RevisionRow:
    signal: str
    root: str
    delay_ms: int
    stress_ticks: int
    status: str
    invalidated_ms: int | None
    decision_ms: int
    entry_ms: int | None = None
    exit_ms: int | None = None
    economics: Economics | None = None

    @property
    def net2(self) -> int | None:
        if self.status in ("INVALIDATED_BEFORE_DECISION", "INVALIDATED_BEFORE_FILL"):
            return 0
        return self.economics.net2 if self.economics is not None else None


@dataclass(frozen=True, slots=True)
class RevisionReport:
    plan_sha256: str
    tape_sha256: str
    ledger_sha256: str
    rows: tuple[RevisionRow, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    verifies_source_identity: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def _run(plan: Plan, s: Signal, c: Contract, book: Book, delay: int, stress: int,
         history: RevisionHistory) -> RevisionRow:
    end = s.received_ms + plan.horizon_ms
    decision = s.received_ms + delay
    invalidated = history.invalidated_ms
    prefix = (s.identity, c.root, delay, stress)
    if decision >= end:
        return RevisionRow(*prefix, "WINDOW_EXPIRED", invalidated, decision)
    if history.through_ms < decision:
        return RevisionRow(*prefix, "REVISION_COVERAGE_UNKNOWN", invalidated, decision)
    if invalidated == decision:
        return RevisionRow(*prefix, "CLOCK_TIE_UNKNOWN", invalidated, decision)
    if invalidated is not None and invalidated < decision:
        return RevisionRow(*prefix, "INVALIDATED_BEFORE_DECISION", invalidated, decision)
    # If a revision is received before the first eligible quote, the hypothetical
    # entry is canceled. This assumes cancellation before modeled fill is possible;
    # it is a research policy, not proof of broker cancellation latency.
    entry_i = _forward(book, plan, decision, end - 1)
    if entry_i is None:
        return RevisionRow(*prefix, "ENTRY_UNKNOWN", invalidated, decision)
    entry = book.quotes[entry_i].received_ms
    if history.through_ms < entry:
        return RevisionRow(*prefix, "REVISION_COVERAGE_UNKNOWN", invalidated, decision, entry)
    if invalidated == entry:
        return RevisionRow(*prefix, "CLOCK_TIE_UNKNOWN", invalidated, decision, entry)
    if invalidated is not None and invalidated < entry:
        return RevisionRow(*prefix, "INVALIDATED_BEFORE_FILL", invalidated, decision)
    cutoff = min(end, invalidated) if invalidated is not None else end
    exit_i = _forward(book, plan, cutoff, cutoff + plan.max_wait_ms)
    if exit_i is None or exit_i <= entry_i:
        return RevisionRow(*prefix, "EXIT_UNKNOWN", invalidated, decision, entry)
    exit_ms = book.quotes[exit_i].received_ms
    # An invalidation before the fixed endpoint queues a later-event exit.
    # After the fixed endpoint the exit is already queued; no hindsight repricing.
    if history.through_ms < min(end, cutoff):
        return RevisionRow(*prefix, "REVISION_COVERAGE_UNKNOWN", invalidated, decision, entry)
    econ = _economics(plan, s, c, book, entry_i, exit_i, s.side, stress)
    if econ is None:
        status = "PATH_UNKNOWN"
    else:
        status = "MODELED_INVALIDATION_EXIT" if cutoff < end else "MODELED_FIXED_EXIT"
    return RevisionRow(*prefix, status, invalidated, decision, entry, exit_ms, econ)


def analyze_revisions(plan: Plan, tape: tuple[Quote, ...], coverage: tuple[Coverage, ...],
                      events: tuple[RevisionEvent, ...]) -> RevisionReport:
    histories = admit_revisions(plan, coverage, events)
    books = index_tape(plan, tape)
    empty = Book((), ())
    rows: list[RevisionRow] = []
    work = 0
    if len(plan.signals)*len(plan.delays_ms)*len(plan.stress_ticks)*2 > 100_000:
        raise ValueError("revision roster bound")
    for s in plan.signals:
        end = s.received_ms + plan.horizon_ms
        pair = _contracts(plan, s, end)
        history = histories[s.identity]
        for root in ROOTS[s.underlying]:
            for delay in plan.delays_ms:
                for stress in plan.stress_ticks:
                    if s.kind != "DIRECTIONAL" or pair is None:
                        status = "NON_DIRECTIONAL" if s.kind != "DIRECTIONAL" else "ROLL_UNKNOWN"
                        rows.append(RevisionRow(s.identity, root, delay, stress, status,
                                                history.invalidated_ms, s.received_ms+delay))
                        continue
                    c = next(c for c in pair if c.root == root)
                    book = books.get(c.symbol, empty)
                    lo = bisect_left(book.clocks, s.received_ms)
                    hi = book.after(end + plan.max_wait_ms)
                    work += hi-lo+1
                    if work > 8_000_000:
                        raise ValueError("revision work bound")
                    rows.append(_run(plan, s, c, book, delay, stress, history))
    material = (stable_hash(plan), stable_hash(tape), stable_hash((coverage, events)), tuple(rows))
    return RevisionReport(*material, stable_hash(("apex-revisions-v1", material)))
