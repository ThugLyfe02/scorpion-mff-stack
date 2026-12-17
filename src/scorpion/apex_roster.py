"""Private historical call CSV inventory and explicit signed disposition admission.

Archive display clocks are not original message receipt clocks. No CSV row is
silently collapsed or turned into an executable Signal without reviewed evidence.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, verify
from .apex_futures import Signal, identifier, integer
from .provenance import stable_hash

_FIELDS = ("channel", "date", "time_et", "ticker", "side", "strike", "expiry",
           "entry_price", "target", "stop", "exit_or_update_pct", "outcome", "raw_text")
_ET = ZoneInfo("America/New_York")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SourceFile:
    name: str
    sha256: str
    content: bytes

    def __post_init__(self) -> None:
        identifier(self.name)
        digest(self.sha256)
        if len(self.content) > 32_000_000 or hashlib.sha256(self.content).hexdigest() != self.sha256:
            raise ValueError("source pin or size")


@dataclass(frozen=True, slots=True)
class CandidateRow:
    identity: str
    source: str
    row_number: int
    source_row_sha256: str
    ticker: str
    side: int | None
    archive_start_ms: int | None
    archive_end_ms: int | None
    clock_status: str
    correlation_sha256: str


@dataclass(frozen=True, slots=True)
class Inventory:
    files: tuple[tuple[str, str], ...]
    total_rows: int
    out_of_scope: int
    candidates: tuple[CandidateRow, ...]
    correlated_groups: int
    correlated_rows: int
    counts: tuple[tuple[str, int], ...]
    report_sha256: str
    authority: str = "INVENTORY_ONLY"
    authenticates_original_receipt: bool = False


def _archive_clock(day: str, clock: str) -> tuple[int | None, int | None, str]:
    """Parse specified archive formats; UTC roundtrip rejects DST gaps/folds."""
    day, clock = day.strip(), clock.strip().upper()
    if not day or not clock:
        return None, None, "MISSING"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None, None, "UNPARSED"
    precision = 1000 if re.fullmatch(r"\d{1,2}:\d{2}:\d{2}(?: [AP]M)?", clock) else 60_000
    naive = None
    formats = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %I:%M:%S %p") if precision == 1000 else (
        "%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M %p")
    for fmt in formats:
        try:
            naive = datetime.strptime(day+" "+clock, fmt)
            break
        except ValueError:
            continue
    if naive is None:
        return None, None, "UNPARSED"
    candidates: set[int] = set()
    for fold in (0, 1):
        local = naive.replace(tzinfo=_ET, fold=fold)
        utc = local.astimezone(UTC)
        if utc.astimezone(_ET).replace(tzinfo=None) == naive:
            delta = utc-_EPOCH
            candidates.add(delta.days*86_400_000+delta.seconds*1000)
    if len(candidates) != 1:
        return None, None, "DST_AMBIGUOUS_OR_GAP"
    start = next(iter(candidates))
    if not 1 <= start < MAX_MS-precision:
        return None, None, "CLOCK_RANGE"
    return start, start+precision, "ARCHIVE_CLOCK_ONLY"


def inspect_sources(files: tuple[SourceFile, ...]) -> Inventory:
    if (not 1 <= len(files) <= 64 or len({f.name for f in files}) != len(files)
            or len({f.sha256 for f in files}) != len(files)
            or sum(len(f.content) for f in files) > 96_000_000):
        raise ValueError("source roster bound or duplicates")
    rows: list[CandidateRow] = []
    total = outside = 0
    for f in sorted(files, key=lambda item: item.name):
        reader = csv.reader(io.StringIO(f.content.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(next(reader, ())) != _FIELDS:
            raise ValueError("unexpected archive schema")
        for number, cells in enumerate(reader, 2):
            total += 1
            if total > 150_000 or len(cells) != len(_FIELDS) or any(len(v) > 64_000 for v in cells):
                raise ValueError("archive row bound or shape")
            channel, day, clock, ticker, side, strike, expiry, *_ = cells
            ticker = ticker.strip().upper().lstrip("$")
            if ticker not in ("QQQ", "SPY"):
                outside += 1
                continue
            signed_side = {"CALL": 1, "C": 1, "PUT": -1, "P": -1}.get(side.strip().upper())
            start, end, status = _archive_clock(day, clock)
            row_hash = stable_hash(tuple(cells))
            # Correlation is an investigation hint, not deduplication. Excludes
            # channel so cross-posted identical-looking contracts are flagged.
            correlation = stable_hash((ticker, signed_side, day.strip(), clock.strip().upper(),
                                       strike.strip(), expiry.strip()))
            rows.append(CandidateRow(stable_hash(("apex-source-row-v1", f.sha256, number, row_hash)),
                                     f.name, number, row_hash, ticker, signed_side,
                                     start, end, status, correlation))
    groups = Counter(r.correlation_sha256 for r in rows)
    counts = Counter(r.ticker for r in rows)
    material = (tuple((f.name, f.sha256) for f in sorted(files, key=lambda item: item.name)),
                total, outside, tuple(rows), sum(n>1 for n in groups.values()),
                sum(n for n in groups.values() if n>1), tuple(sorted(counts.items())))
    return Inventory(*material, stable_hash(("apex-inventory-v1", material)))


@dataclass(frozen=True, slots=True)
class Disposition:
    row: str
    action: str
    message_id: str | None
    event_ms: int | None
    received_ms: int | None
    canonical_row: str | None
    evidence_sha256: str
    reason: str

    def __post_init__(self) -> None:
        digest(self.row)
        digest(self.evidence_sha256)
        identifier(self.reason)
        if self.action not in ("INCLUDE", "DUPLICATE", "EXCLUDE"):
            raise ValueError("disposition action")
        if self.action == "INCLUDE":
            if self.message_id is None or self.canonical_row is not None:
                raise ValueError("included identity")
            identifier(self.message_id)
            event = integer(self.event_ms, 1, MAX_MS)
            integer(self.received_ms, event, MAX_MS)
        elif self.action == "DUPLICATE":
            if self.message_id is None or self.canonical_row is None:
                raise ValueError("duplicate linkage")
            identifier(self.message_id)
            digest(self.canonical_row)
            if self.event_ms is not None or self.received_ms is not None:
                raise ValueError("duplicate clocks")
        elif any(v is not None for v in (self.message_id, self.event_ms,
                                         self.received_ms, self.canonical_row)):
            raise ValueError("excluded row cannot carry admitted identity")


@dataclass(frozen=True, slots=True)
class Admission:
    inventory_sha256: str
    review_sha256: str
    reviewer_key: str
    signals: tuple[Signal, ...]
    included: int
    duplicates: int
    excluded: int
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    independently_verifies_original_messages: bool = False
    authorizes_orders: bool = False


def admit_roster(inventory: Inventory, decisions: tuple[Disposition, ...],
                 claim: Claim, reviewer: TrustKey) -> Admission:
    material = (inventory.files, inventory.total_rows, inventory.out_of_scope,
                inventory.candidates, inventory.correlated_groups, inventory.correlated_rows,
                inventory.counts)
    if (inventory.report_sha256 != stable_hash(("apex-inventory-v1", material))
            or inventory.total_rows != inventory.out_of_scope+len(inventory.candidates)):
        raise ValueError("inventory identity")
    rows = {r.identity: r for r in inventory.candidates}
    review = {d.row: d for d in decisions}
    if (len(rows) != len(inventory.candidates) or len(review) != len(decisions)
            or set(rows) != set(review)):
        raise ValueError("full reviewed roster required")
    review_hash = stable_hash((inventory.report_sha256,
                               tuple(sorted(decisions, key=lambda d: d.row))))
    verify(claim, reviewer, "apex-roster-review", "SOURCE_REVIEWER", review_hash)
    observed: set[str] = set()
    signals: list[Signal] = []
    duplicates = excluded = 0
    for row_id, d in sorted(review.items()):
        row = rows[row_id]
        if d.action == "INCLUDE":
            if (d.message_id is None or d.event_ms is None or d.received_ms is None
                    or d.message_id in observed or row.side is None
                    or row.archive_start_ms is None or row.archive_end_ms is None
                    or not row.archive_start_ms <= d.event_ms < row.archive_end_ms
                    or d.received_ms > claim.signed_ms):
                raise ValueError("included source mismatch, clock or duplicate message")
            observed.add(d.message_id)
            signals.append(Signal(d.message_id, row.ticker, row.side, "DIRECTIONAL",
                                  d.event_ms, d.received_ms))
        elif d.action == "DUPLICATE":
            original = review.get(d.canonical_row or "")
            original_row = rows.get(d.canonical_row or "")
            if (original is None or original_row is None or original.action != "INCLUDE"
                    or original.message_id != d.message_id or original_row.ticker != row.ticker
                    or original_row.side != row.side):
                raise ValueError("invalid duplicate disposition")
            duplicates += 1
        else:
            excluded += 1
    admitted = tuple(sorted(signals, key=lambda s: (s.received_ms, s.identity)))
    final = (inventory.report_sha256, stable_hash((review_hash, claim)), reviewer.key_id, admitted,
             len(admitted), duplicates, excluded)
    return Admission(*final, stable_hash(("apex-roster-admission-v1", final)))
