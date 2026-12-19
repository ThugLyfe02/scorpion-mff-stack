"""Databento metadata-only bridge and strict fixed-point MBP-1 CSV admission.

The SDK is optional and loaded only by the explicitly invoked metadata command.
No historical download method, trading credential or order path exists here.
A vendor estimate is not a bill guarantee. CSV digests authenticate bytes, not
the vendor or exchange; the independent Wave VI review remains necessary.
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import io
import re
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Protocol

from .apex_acquisition import Acquisition, AcquisitionPolicy, Estimate, review_budget
from .apex_attestation import MAX_MS, digest
from .apex_futures import integer
from .apex_native import MAX_NS, NativeRecord, Segment
from .provenance import stable_hash

REQUIRED = ("rtype", "publisher_id", "instrument_id", "sequence", "ts_event", "ts_recv",
            "flags", "depth", "bid_px_00", "ask_px_00", "bid_sz_00", "ask_sz_00")
OPTIONAL = {"action", "side", "price", "size", "ts_in_delta", "bid_ct_00", "ask_ct_00"}
MAX_CSV = 96_000_000


@dataclass(frozen=True, slots=True)
class Export:
    segment: Segment
    records: tuple[NativeRecord, ...]
    report_sha256: str
    authority: str = "UNREVIEWED_NORMALIZATION_ONLY"
    verifies_vendor_identity: bool = False


def _int(field: str) -> int:
    if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,19})", field):
        raise ValueError("fixed integer required; export without pretty timestamps/prices")
    return int(field)


def normalize_csv(raw: bytes, expected_sha256: str, segment_id: str, symbol: str,
                  publisher_id: int, instrument_id: int, start_ns: int, end_ns: int,
                  declared_count: int, definition_sha256: str) -> Export:
    if not 0 < len(raw) <= MAX_CSV or hashlib.sha256(raw).hexdigest() != digest(expected_sha256):
        raise ValueError("export byte bound or digest")
    integer(declared_count, 1, 1_000_000)
    integer(start_ns, 1, MAX_NS-1)
    integer(end_ns, start_ns+1, MAX_NS)
    reader = csv.reader(io.StringIO(raw.decode("ascii"), newline=""), strict=True)
    fields = next(reader, [])
    if (len(fields) != len(set(fields)) or not set(REQUIRED) <= set(fields)
            or not set(fields) <= set(REQUIRED) | OPTIONAL):
        raise ValueError("unexpected MBP-1 header")
    indexes = tuple(fields.index(name) for name in REQUIRED)
    rows: list[NativeRecord] = []
    for n, line in enumerate(reader, 1):
        if n > declared_count or len(line) != len(fields):
            raise ValueError("record count/layout mismatch")
        rtype, pub, inst, seq, event, recv, flags, depth, bid, ask, bs, az = (
            _int(line[i]) for i in indexes)
        if (rtype != 1 or pub != publisher_id or inst != instrument_id
                or not start_ns <= recv < end_ns):
            raise ValueError("record type, identity or receipt-window mismatch")
        rows.append(NativeRecord(segment_id, n, pub, inst, seq, event, recv, flags,
                                 depth, bid, ask, bs, az))
    if len(rows) != declared_count:
        raise ValueError("record count mismatch")
    records = tuple(rows)
    segment = Segment(segment_id, symbol, publisher_id, instrument_id, start_ns, end_ns,
                      declared_count, expected_sha256, stable_hash(records), definition_sha256)
    return Export(segment, records, stable_hash(("apex-vendor-csv-v1", segment, records)))


class Metadata(Protocol):
    def get_cost(self, **kwargs: object) -> object: ...
    def get_billable_size(self, **kwargs: object) -> object: ...
    def get_record_count(self, **kwargs: object) -> object: ...


def _microusd(raw: object) -> int:
    if type(raw) not in (int, float, Decimal, str):
        raise ValueError("cost type")
    try:
        amount = Decimal(str(raw))
        if not amount.is_finite() or not 0 <= amount <= 1_000_000:
            raise ValueError("cost bound")
        return int((amount*1_000_000).to_integral_value(rounding=ROUND_CEILING))
    except InvalidOperation as exc:
        raise ValueError("invalid vendor cost") from exc


@dataclass(frozen=True, slots=True)
class MetadataReport:
    acquisition_sha256: str
    started_ms: int
    finished_ms: int
    estimates: tuple[Estimate, ...]
    status: str
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "METADATA_ESTIMATION_ONLY"
    authorizes_download: bool = False
    guarantees_cost: bool = False


def quote_metadata(acquisition: Acquisition, policy: AcquisitionPolicy,
                   metadata: Metadata, max_requests: int) -> MetadataReport:
    integer(max_requests, 1, 128)
    start = time.time_ns()//1_000_000
    # Existing validator checks request digest, schema, scope and policy pin.
    review_budget(acquisition, policy, (), start)
    if (not acquisition.requests or acquisition.gaps
            or len(acquisition.requests) > min(max_requests, policy.max_requests)):
        raise ValueError("incomplete or excessive metadata request manifest")
    estimates: list[Estimate] = []
    for request in acquisition.requests:
        integer(request.instrument_id, 1, 2**32-1)
        kwargs: dict[str, object] = dict(dataset="GLBX.MDP3", symbols=[request.instrument_id],
                                        schema=request.schema, stype_in="instrument_id",
                                        start=request.start_ms*1_000_000,
                                        end=request.end_ms*1_000_000)
        # No retries; a partial batch is not a completed budget review.
        before = time.time_ns()//1_000_000
        cost = _microusd(metadata.get_cost(**kwargs))
        size = integer(metadata.get_billable_size(**kwargs), 0, 10**13)
        count = integer(metadata.get_record_count(**kwargs), 0, 10**12)
        after = time.time_ns()//1_000_000
        if not start <= before <= after <= MAX_MS:
            raise ValueError("metadata clock discontinuity")
        evidence = stable_hash(("apex-vendor-metadata-v1", request, before, after,
                                cost, size, count))
        estimates.append(Estimate(request.identity, before, cost, size, count, evidence))
        if (sum(e.microusd for e in estimates) > policy.budget_microusd
                or sum(e.billable_bytes for e in estimates) > policy.max_billable_bytes):
            break
    finish = time.time_ns()//1_000_000
    review = review_budget(acquisition, policy, tuple(estimates), finish)
    result = (acquisition.report_sha256, start, finish, tuple(estimates),
              review.status, review.blockers)
    return MetadataReport(*result, stable_hash(("apex-vendor-budget-v1", result)))


def sdk_metadata() -> Metadata:
    """Explicit operator invocation only; SDK reads DATABENTO_API_KEY from env."""
    import os

    if not os.environ.get("DATABENTO_API_KEY"):
        raise ValueError("DATABENTO_API_KEY must be provided by operator secret storage")
    module = importlib.import_module("databento")
    metadata: Metadata = module.Historical().metadata
    return metadata
