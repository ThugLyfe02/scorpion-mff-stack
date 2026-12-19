"""Fail-closed normalized capture admission for research replay.

Sequence numbers are supplied by an independently audited capture adapter, not
assumed to be CME per-symbol sequence numbers. No native provider authentication.
Explicit withdrawals, gaps and precision collisions block conversion, rather
than disappearing from an apparently complete quote tape.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .apex_futures import Plan, Quote, identifier, integer
from .provenance import stable_hash

_NS_MAX = 4_102_444_800_000_000_000
_KINDS = ("QUOTE", "HEARTBEAT", "WITHDRAW", "GAP")


@dataclass(frozen=True, slots=True)
class CaptureStream:
    identity: str
    symbol: str
    first_sequence: int
    last_sequence: int
    start_ns: int
    end_ns: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        identifier(self.symbol)
        integer(self.first_sequence, 0, 2**63-1)
        integer(self.last_sequence, self.first_sequence, 2**63-1)
        integer(self.start_ns, 1_000_000, _NS_MAX)
        integer(self.end_ns, self.start_ns+1, _NS_MAX)


@dataclass(frozen=True, slots=True)
class Frame:
    stream: str
    sequence: int
    event_ns: int
    received_ns: int
    kind: str
    bid: int | None = None
    ask: int | None = None
    bid_size: int | None = None
    ask_size: int | None = None

    def __post_init__(self) -> None:
        identifier(self.stream)
        integer(self.sequence, 0, 2**63-1)
        integer(self.event_ns, 1_000_000, _NS_MAX)
        integer(self.received_ns, self.event_ns, _NS_MAX)
        if self.kind not in _KINDS:
            raise ValueError("capture frame kind")
        values = (self.bid, self.ask, self.bid_size, self.ask_size)
        if self.kind == "QUOTE":
            bid = integer(self.bid, 1, 10_000_000)
            integer(self.ask, bid+1, 10_000_000)
            integer(self.bid_size, 0, 1_000_000)
            integer(self.ask_size, 0, 1_000_000)
        elif any(v is not None for v in values):
            raise ValueError("nonquote frame must not carry price or size")


@dataclass(frozen=True, slots=True)
class StreamAudit:
    stream: str
    symbol: str
    declared_frames: int
    observed_frames: int
    quote_frames: int
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CaptureAdmission:
    plan_sha256: str
    streams_sha256: str
    frames_sha256: str
    audit: tuple[StreamAudit, ...]
    quotes: tuple[Quote, ...] | None
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    verifies_provider_identity: bool = False
    verifies_capture_completeness_externally: bool = False
    authorizes_orders: bool = False


def admit_capture(plan: Plan, streams: tuple[CaptureStream, ...],
                  frames: tuple[Frame, ...]) -> CaptureAdmission:
    if not 1 <= len(streams) <= 128 or len(frames) > 500_000:
        raise ValueError("capture bounds")
    by_stream = {s.identity: s for s in streams}
    symbols = {s.symbol for s in streams}
    if (len(by_stream) != len(streams) or len(symbols) != len(streams)
            or symbols != {c.symbol for c in plan.contracts}):
        raise ValueError("one explicit stream per registry contract")
    groups: dict[str, list[Frame]] = defaultdict(list)
    for f in frames:
        if f.stream not in by_stream:
            raise ValueError("unregistered capture stream")
        groups[f.stream].append(f)
    registry = {c.symbol: c for c in plan.contracts}
    audits: list[StreamAudit] = []
    quotes: list[Quote] = []
    for s in streams:
        rows = groups[s.identity]
        issues: set[str] = set()
        declared = s.last_sequence - s.first_sequence + 1
        if len(rows) != declared:
            issues.add("FRAME_COUNT_MISMATCH")
        contract = registry[s.symbol]
        if not (contract.start_ms * 1_000_000 <= s.start_ns
                and s.end_ns < contract.end_ms * 1_000_000):
            issues.add("CAPTURE_OUTSIDE_CONTRACT_WINDOW")
        previous: Frame | None = None
        last_quote: Quote | None = None
        count = 0
        for i, f in enumerate(rows):
            if f.sequence != s.first_sequence+i:
                issues.add("NONCONTIGUOUS_SEQUENCE")
            if not s.start_ns <= f.event_ns <= f.received_ns <= s.end_ns:
                issues.add("FRAME_OUTSIDE_CAPTURE_WINDOW")
            if previous is not None and (f.received_ns <= previous.received_ns
                                         or f.event_ns < previous.event_ns):
                issues.add("REORDERED_CLOCK")
            previous = f
            if f.kind in ("WITHDRAW", "GAP"):
                issues.add("EXPLICIT_" + f.kind)
            if f.kind != "QUOTE":
                continue
            count += 1
            # Round event down and receipt up: never imply an earlier receipt
            # or a younger quote than the nanosecond evidence supports.
            assert f.bid is not None and f.ask is not None
            assert f.bid_size is not None and f.ask_size is not None
            quote = Quote(s.symbol, f.event_ns//1_000_000,
                          (f.received_ns+999_999)//1_000_000,
                          f.bid, f.ask, f.bid_size, f.ask_size)
            if not contract.start_ms <= quote.event_ms <= quote.received_ms < contract.end_ms:
                issues.add("ROUNDED_QUOTE_OUTSIDE_CONTRACT")
            if last_quote is not None and (quote.event_ms <= last_quote.event_ms
                                          or quote.received_ms <= last_quote.received_ms):
                issues.add("MILLISECOND_COLLISION")
            last_quote = quote
            quotes.append(quote)
        if count == 0:
            issues.add("NO_QUOTES")
        audits.append(StreamAudit(s.identity, s.symbol, declared, len(rows), count,
                                  tuple(sorted(issues))))
    # Do not provide a partially cleaned tape. A later revision may implement
    # segmented gap-aware replay rather than refusing a whole capture.
    admitted = None if any(a.blockers for a in audits) else tuple(quotes)
    material = (stable_hash(plan), stable_hash(streams), stable_hash(frames), tuple(audits), admitted)
    return CaptureAdmission(*material, stable_hash(("apex-capture-v1", material)))
