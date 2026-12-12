"""Private historical archive admission and conservative daily Arena screening.

Archives are data, never executable programs. All imported observations are
development-only. Minute trade bars cannot establish quote spreads or fills.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
import os
import re
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .aegis_arena import TapeRow
from .aegis_screen import ScreenReport, grid_arms, screen
from .provenance import stable_hash
from .session_calendar import session_hours

_ROOT = "scorpion_research/"
_CHANNELS = ("diamond-longs-swing", "etf-options", "high-confidence-options",
             "lotto-friday", "options-king", "platinum-options")
_CALL_FILES = frozenset(_ROOT+"discord-history/calls_"+name+".csv" for name in _CHANNELS)
_CALL_FIELDS = ("channel", "date", "time_et", "ticker", "side", "strike", "expiry",
                "entry_price", "target", "stop", "exit_or_update_pct", "outcome", "raw_text")
_BAR_FIELDS = ("symbol", "open", "high", "low", "close", "volume", "ts_event")
_BAR_PATH = re.compile(r"scorpion_research/edge_study/stk_1m_split/csv/stk_1m_\d{4}-\d{2}\.csv")
_MINUTE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:00(?:\.0{1,9})?Z")


@contextmanager
def _verified_zip(path: Path, pin: str) -> Iterator[ZipFile]:
    if not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise ValueError("archive pin format")
    # Hash exactly the private snapshot subsequently parsed, not a mutable source.
    limit = 128*1024*1024
    with path.open("rb") as raw, tempfile.TemporaryFile(mode="w+b") as snapshot:
        if not stat.S_ISREG(os.fstat(raw.fileno()).st_mode):
            raise ValueError("archive must be a regular file")
        size = 0
        hasher = hashlib.sha256()
        while chunk := raw.read(1024*1024):
            size += len(chunk)
            if size > limit:
                raise ValueError("compressed archive size bound")
            hasher.update(chunk)
            snapshot.write(chunk)
        if not size:
            raise ValueError("compressed archive size bound")
        if hasher.hexdigest() != pin:
            raise ValueError("archive pin mismatch")
        snapshot.seek(0)
        with ZipFile(snapshot) as archive:
            infos = archive.infolist()
            if not 1 <= len(infos) <= 10000:
                raise ValueError("archive member count")
            if sum(v.file_size for v in infos) > 1024*1024*1024:
                raise ValueError("archive expanded size bound")
            names: set[str] = set()
            for item in infos:
                name = item.filename
                parts = PurePosixPath(name)
                mode = stat.S_IFMT(item.external_attr >> 16)
                if (
                    not name.startswith(_ROOT) or "\\" in name or parts.is_absolute()
                    or ".." in parts.parts or name in names or item.is_dir()
                    or str(parts) != name or mode not in (0, stat.S_IFREG)
                    or item.flag_bits & 1 or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or not 0 <= item.file_size <= 128*1024*1024
                ):
                    raise ValueError("unsafe or duplicate archive member")
                names.add(name)
            yield archive


@dataclass(frozen=True, slots=True)
class ArchiveMember:
    name: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class CallInventory:
    member: str
    rows: int
    unique_exact_records: int
    minute_timestamp_rows: int
    unknown_timestamp_rows: int
    record_sha256: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArchiveAudit:
    archive_sha256: str
    members: tuple[ArchiveMember, ...]
    calls: tuple[CallInventory, ...]
    research_result_reports: int
    report_sha256: str
    usage: str = "HISTORICAL_DEVELOPMENT_ONLY"
    holdout_eligible: bool = False
    actual_receipt_times_verified: bool = False
    authorizes_orders: bool = False


def audit_archive(path: Path, pin: str) -> ArchiveAudit:
    members = []
    calls = []
    with _verified_zip(path, pin) as archive:
        for item in sorted(archive.infolist(), key=lambda v: v.filename):
            with archive.open(item) as stream:
                hasher = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024*1024), b""):
                    hasher.update(chunk)
                digest = hasher.hexdigest()
            members.append(ArchiveMember(item.filename, digest, item.file_size))
            if item.filename not in _CALL_FILES:
                continue
            hashes: list[str] = []
            minutes = 0
            with archive.open(item) as source, io.TextIOWrapper(
                source, encoding="utf-8-sig", newline="",
            ) as stream:
                reader = csv.DictReader(stream)
                if tuple(reader.fieldnames or ()) != _CALL_FIELDS:
                    raise ValueError("call inventory schema")
                for row in reader:
                    if len(hashes) >= 200000 or None in row or any(v is None for v in row.values()):
                        raise ValueError("call inventory row bound or schema")
                    # Exact record identity is not an original Discord message ID.
                    hashes.append(stable_hash((item.filename, row)))
                    try:
                        date.fromisoformat(row["date"])
                        datetime.strptime(row["time_et"], "%H:%M")
                    except ValueError:
                        continue
                    minutes += int(bool(re.fullmatch(r"\d{2}:\d{2}", row["time_et"])))
            calls.append(CallInventory(item.filename, len(hashes), len(set(hashes)),
                                       minutes, len(hashes)-minutes, tuple(hashes)))
    reports = sum(bool(re.fullmatch(_ROOT+r"edge_study/oos\d+/results\.md", v.name))
                  for v in members)
    material = (pin, tuple(members), tuple(calls), reports)
    return ArchiveAudit(*material, stable_hash(("historical-archive-audit-v1", material)))


@dataclass(frozen=True, slots=True)
class HistoricalScreen:
    archive_sha256: str
    symbol: str
    first_session: date
    last_session: date
    assumed_spread_bps: float
    expected_minutes: int
    observed_minutes: int
    complete_sessions: int
    evaluation_sessions: int
    tape: tuple[TapeRow | None, ...]
    screening: ScreenReport
    blockers: tuple[str, ...]
    report_sha256: str
    usage: str = "HISTORICAL_DEVELOPMENT_ONLY"
    holdout_eligible: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def historical_screen(path: Path, pin: str, symbol: str, start: date, end: date, *,
                      assumed_spread_bps: float, candidates: int = 10000) -> HistoricalScreen:
    if not re.fullmatch(r"[A-Z][A-Z0-9.]{0,11}", symbol):
        raise ValueError("historical symbol")
    if not 0 < (end-start).days <= 400 or end >= datetime.now(UTC).date():
        raise ValueError("historical calendar bound")
    if not math.isfinite(assumed_spread_bps) or not 0 < assumed_spread_bps <= 10000:
        raise ValueError("explicit positive modeled spread required")
    arms = grid_arms(candidates)
    days: list[tuple[date, tuple[datetime, ...]]] = []
    expected: set[datetime] = set()
    for offset in range((end-start).days+1):
        day = start+timedelta(days=offset)
        hours = session_hours(day)
        if hours is None:
            continue
        opening, closing = (v.astimezone(UTC) for v in hours)
        minutes = tuple(opening+timedelta(minutes=i)
                        for i in range(int((closing-opening).total_seconds()/60)))
        days.append((day, minutes))
        expected.update(minutes)
    if not 21 <= len(days) <= 253:
        raise ValueError("historical session count including warmup")
    bars: dict[datetime, tuple[float, float]] = {}
    partitions = 0
    scanned = 0
    with _verified_zip(path, pin) as archive:
        for member in archive.infolist():
            if not _BAR_PATH.fullmatch(member.filename):
                continue
            partitions += 1
            with archive.open(member) as source, io.TextIOWrapper(
                source, encoding="utf-8-sig", newline="",
            ) as stream:
                reader = csv.DictReader(stream)
                if tuple(reader.fieldnames or ()) != _BAR_FIELDS:
                    raise ValueError("historical bar schema")
                for row in reader:
                    scanned += 1
                    if scanned > 10000000 or None in row or any(v is None for v in row.values()):
                        raise ValueError("historical row bound or schema")
                    if row["symbol"] != symbol:
                        continue
                    if not _MINUTE.fullmatch(row["ts_event"]):
                        raise ValueError("historical minute timestamp")
                    stamp = datetime.fromisoformat(row["ts_event"])
                    if stamp not in expected:
                        continue
                    if stamp in bars:
                        raise ValueError("duplicate symbol minute")
                    op, hi, lo, cl, volume = (
                        float(row[k]) for k in ("open", "high", "low", "close", "volume")
                    )
                    if (
                        not all(math.isfinite(v) for v in (op, hi, lo, cl, volume))
                        or not 0 < lo <= min(op, cl) <= max(op, cl) <= hi
                        or volume < 0
                    ):
                        raise ValueError("invalid historical OHLCV")
                    bars[stamp] = (op, cl)
    if not partitions:
        raise ValueError("no supported stock CSV partitions")
    returns: list[float | None] = []
    for _, minutes in days:
        if all(v in bars for v in minutes):
            returns.append(bars[minutes[-1]][1]/bars[minutes[0]][0]-1)
        else:
            returns.append(None)
    tape: list[TapeRow | None] = []
    for i in range(1, len(days)):
        prior, outcome = returns[i-1], returns[i]
        if prior is None or outcome is None:
            tape.append(None)
            continue
        # Only earlier-session information determines the current regime.
        regime = ("VOLATILE" if abs(prior) >= .02 else "UP" if prior > .002
                  else "DOWN" if prior < -.002 else "SIDEWAYS")
        # Benchmark and reference fields are not consumed by the screening engine.
        tape.append(TapeRow(days[i][0], prior, outcome, 0, assumed_spread_bps, 0, regime))
    screened = screen(arms, tuple(tape))
    # Trade bars cannot establish a liquidity-stress regime or actual fill costs.
    # All archives are treated as used for development, irrespective of filenames.
    if screened.shortlist:
        raise ValueError("bar-only screening must not shortlist")
    blockers = ("HISTORICAL_HOLDOUT_NOT_ESTABLISHED", "RECEIPT_CLOCK_NOT_OBSERVED",
                "QUOTE_AND_LIQUIDITY_STRESS_NOT_OBSERVED", "MODELED_COSTS_NOT_FILLS",
                "INDEPENDENT_PROSPECTIVE_QUALIFICATION_REQUIRED")
    material = (pin, symbol, days[0][0], days[-1][0], assumed_spread_bps, len(expected),
                len(bars), sum(v is not None for v in returns), len(tape), tuple(tape),
                screened, blockers)
    return HistoricalScreen(*material, stable_hash(("historical-screen-v1", material)))


@dataclass(frozen=True, slots=True)
class HistoricalCorpus:
    archive_pins: tuple[str, ...]
    audit_pins: tuple[str, ...]
    member_occurrences: int
    unique_member_contents: int
    call_rows: int
    unique_exact_call_records: int
    repeated_exact_call_records: int
    changed_member_paths: tuple[str, ...]
    report_sha256: str
    usage: str = "HISTORICAL_DEVELOPMENT_ONLY"
    holdout_eligible: bool = False
    original_message_identity_verified: bool = False
    authorizes_orders: bool = False


def audit_corpus(sources: tuple[tuple[Path, str], ...]) -> HistoricalCorpus:
    """Rebuild up to 32 archives sequentially; never infer callout identity.

    Each archive retains its own compressed/expanded size and member bounds.
    Only hashes and bounded call identities survive between archive scans.
    """
    if not 1 <= len(sources) <= 32:
        raise ValueError("corpus archive count")
    pins = tuple(sorted(pin for _, pin in sources))
    if len(set(pins)) != len(pins):
        raise ValueError("duplicate archive pin")
    audits: list[str] = []
    member_hashes: set[str] = set()
    paths: dict[str, set[str]] = {}
    records: set[str] = set()
    members = rows = 0
    for path, pin in sorted(sources, key=lambda source: source[1]):
        audit = audit_archive(path, pin)
        audits.append(audit.report_sha256)
        for member in audit.members:
            members += 1
            member_hashes.add(member.sha256)
            paths.setdefault(member.name, set()).add(member.sha256)
        for call in audit.calls:
            rows += call.rows
            if rows > 1_000_000:
                raise ValueError("corpus call row bound")
            records.update(call.record_sha256)
    changed = tuple(sorted(name for name, hashes in paths.items() if len(hashes) > 1))
    material = (pins, tuple(audits), members, len(member_hashes), rows,
                len(records), rows-len(records), changed)
    return HistoricalCorpus(*material, stable_hash(("historical-corpus-v1", material)))
