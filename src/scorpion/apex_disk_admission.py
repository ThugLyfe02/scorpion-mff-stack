"""Rehash private raw downloads and independently replay the fixed-point CSV normalizer.

The raw DBN-to-CSV transformation is still attested, not independently decoded.
No file is executed. Only fixed names in the acquisition directory are opened.
"""
from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import digest
from .apex_download import DownloadReport, PurchaseApproval
from .apex_historical_lineage import Conversion, HistoricalReport
from .apex_native import NativeAdmission, NativeRecord
from .apex_vendor import MAX_CSV, normalize_csv
from .provenance import stable_hash


@contextmanager
def _directory(name: str | Path, parent: int | None = None) -> Iterator[int]:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        if os.fstat(fd).st_mode & 0o077:
            raise ValueError("private artifact directory required")
        yield fd
    finally:
        os.close(fd)


def _bytes(parent: int, name: str, expected: str, limit: int,
           retain: bool = False) -> tuple[int, bytes]:
    digest(expected)
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                or not 0 < info.st_size <= limit):
            raise ValueError("private bounded artifact required")
        h = hashlib.sha256()
        count = 0
        chunks = []
        while chunk := stream.read(1 << 20):
            count += len(chunk)
            if count > limit:
                raise ValueError("artifact byte limit")
            h.update(chunk)
            if retain:
                chunks.append(chunk)
        end = os.fstat(stream.fileno())
        if (count != info.st_size or h.hexdigest() != expected
                or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) !=
                (end.st_size, end.st_mtime_ns, end.st_ctime_ns)):
            raise ValueError("artifact changed or hash mismatch")
    return count, b"".join(chunks)


@dataclass(frozen=True, slots=True)
class DiskReport:
    lineage_sha256: str
    raw_files: int
    normalized_exports: int
    raw_bytes: int
    normalized_bytes: int
    reconstructed_records: int
    status: str
    report_sha256: str
    verifies_dbn_conversion: bool = False
    verifies_vendor_completeness: bool = False
    authorizes_orders: bool = False


def validate(root: Path, lineage: HistoricalReport, approval: PurchaseApproval,
             download: DownloadReport, native: NativeAdmission, conversions: tuple[Conversion, ...],
             records: tuple[NativeRecord, ...]) -> DiskReport:
    lv = (lineage.acquisition_sha256, lineage.download_sha256, lineage.native_sha256,
          lineage.reviewed_lineage_sha256, lineage.missing_requests, lineage.blockers,
          lineage.status)
    if (lineage.report_sha256 != stable_hash(("apex-historical-lineage-v1", lv))
            or lineage.status != "DECLARED_LINEAGE_READY_FOR_REVIEW" or lineage.blockers
            or lineage.acquisition_sha256 != approval.acquisition_sha256
            or lineage.download_sha256 != download.report_sha256
            or lineage.native_sha256 != native.report_sha256
            or native.records_sha256 != stable_hash(records)
            or download.approval_sha256 != stable_hash(approval)
            or not 1 <= len(conversions) <= 128):
        raise ValueError("unqualified lineage")
    segments = {a.segment.identity: a.segment for a in native.audits}
    mappings = {c.request: c for c in conversions}
    if (len(mappings) != len(conversions) or {c.segment for c in conversions} != set(segments)
            or len({c.segment for c in conversions}) != len(conversions)):
        raise ValueError("conversion roster")
    record_groups: dict[str, list[NativeRecord]] = {}
    for record in records:
        record_groups.setdefault(record.segment, []).append(record)
    raw_bytes = normalized_bytes = exports = reconstructed = 0
    seen = set()
    with _directory(root) as root_fd, _directory(lineage.acquisition_sha256, root_fd) as campaign:
        for receipt in download.rows:
            digest(receipt.request_id)
            if (receipt.request_id in seen or receipt.artifact_sha256 is None
                    or receipt.bytes_written is None or receipt.status != "DOWNLOADED_UNREVIEWED"):
                raise ValueError("download receipt")
            seen.add(receipt.request_id)
            with _directory(receipt.request_id, campaign) as slot:
                size, _ = _bytes(slot, "capture.dbn.zst", receipt.artifact_sha256,
                                 approval.max_local_bytes-raw_bytes)
                if size != receipt.bytes_written:
                    raise ValueError("raw receipt byte mismatch")
                raw_bytes += size
                c = mappings.get(receipt.request_id)
                if c is None:
                    continue
                s = segments[c.segment]
                if (c.raw_sha256 != receipt.artifact_sha256
                        or c.normalized_export_sha256 != s.original_export_sha256):
                    raise ValueError("artifact mapping")
                size, csv = _bytes(slot, "normalized.csv", c.normalized_export_sha256,
                                   min(MAX_CSV, 128_000_000-normalized_bytes), True)
                _bytes(slot, "converter.py", c.converter_sha256, 2_000_000)
                export = normalize_csv(csv, s.original_export_sha256, s.identity, s.symbol,
                                       s.publisher_id, s.instrument_id, s.start_ns, s.end_ns,
                                       s.declared_records, s.definition_sha256)
                if (export.segment != s
                        or export.records != tuple(record_groups.get(s.identity, []))):
                    raise ValueError("normalized replay mismatch")
                normalized_bytes += size
                exports += 1
                reconstructed += len(export.records)
    if exports != len(conversions) or reconstructed != len(records):
        raise ValueError("artifact roster incomplete")
    values = (lineage.report_sha256, len(seen), exports, raw_bytes, normalized_bytes,
              reconstructed, "LOCAL_BYTES_AND_CSV_REPLAY_VERIFIED")
    return DiskReport(*values, stable_hash(("apex-disk-admission-v1", values)))
