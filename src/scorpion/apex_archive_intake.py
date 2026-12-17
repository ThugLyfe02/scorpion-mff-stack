"""Bounded private ZIP call-roster inventory without extraction or script execution."""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import stat
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .apex_attestation import digest
from .apex_roster import SourceFile, inspect_sources
from .provenance import canonical_json, stable_hash

MAX_ARCHIVE = 32_000_000
MAX_MEMBER = 16_000_000


@dataclass(frozen=True, slots=True)
class ArchiveInventory:
    archive_sha256: str
    members: tuple[tuple[str, str], ...]
    inventory_sha256: str
    total_rows: int
    in_scope: int
    out_of_scope: int
    ticker_counts: tuple[tuple[str, int], ...]
    clock_counts: tuple[tuple[str, int], ...]
    correlated_groups: int
    correlated_rows: int
    receipt_verified_signals: int
    report_sha256: str
    authority: str = "PRIVATE_ARCHIVE_INVENTORY_ONLY"
    authenticates_original_receipt: bool = False
    authorizes_orders: bool = False


def _safe_name(name: str) -> bool:
    p = PurePosixPath(name)
    return (bool(name) and not p.is_absolute() and ".." not in p.parts
            and "\\" not in name and "\x00" not in name)


def inventory_members(path: Path, pin: str, members: tuple[str, ...]) -> ArchiveInventory:
    digest(pin)
    if (not 1 <= len(members) <= 64 or len(set(members)) != len(members)
            or any(not _safe_name(m) or not m.endswith(".csv") for m in members)):
        raise ValueError("explicit unique safe CSV members required")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        mode = os.fstat(stream.fileno())
        if (not stat.S_ISREG(mode.st_mode) or mode.st_mode & 0o077
                or not 0 < mode.st_size <= MAX_ARCHIVE):
            raise ValueError("private bounded archive required")
        raw = stream.read(MAX_ARCHIVE+1)
    if len(raw) != mode.st_size or hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("archive pin mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        if (not 1 <= len(infos) <= 10000 or len({x.filename for x in infos}) != len(infos)
                or any(not _safe_name(x.filename) for x in infos)):
            raise ValueError("archive member roster")
        sources: list[SourceFile] = []
        total_bytes = 0
        for member in sorted(members):
            item = archive.getinfo(member)
            # Only the explicit members are read; no other bytes are decompressed.
            if (item.is_dir() or stat.S_ISLNK(item.external_attr >> 16)
                    or not 0 < item.file_size <= MAX_MEMBER or item.flag_bits & 1
                    or total_bytes+item.file_size > MAX_ARCHIVE):
                raise ValueError("invalid, oversized or encrypted CSV member")
            with archive.open(item) as stream:
                content = stream.read(MAX_MEMBER+1)
            if len(content) != item.file_size:
                raise ValueError("member size mismatch")
            total_bytes += len(content)
            source_hash = hashlib.sha256(content).hexdigest()
            sources.append(SourceFile(PurePosixPath(member).name, source_hash, content))
    source = inspect_sources(tuple(sources))
    clocks = tuple(sorted(Counter(row.clock_status for row in source.candidates).items()))
    values = (pin, source.files, source.report_sha256, source.total_rows, len(source.candidates),
              source.out_of_scope, source.counts, clocks, source.correlated_groups,
              source.correlated_rows, 0)
    return ArchiveInventory(*values, stable_hash(("apex-archive-inventory-v2", values)))


def inventory(path: Path, pin: str, member: str) -> ArchiveInventory:
    return inventory_members(path, pin, (member,))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--member", required=True, action="append")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    report = inventory_members(args.archive, args.archive_sha256, tuple(args.member))
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(report)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
