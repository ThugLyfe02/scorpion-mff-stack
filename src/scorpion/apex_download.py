"""Explicitly authorized, budget-reviewed historical acquisition, not trading.

Only dated GLBX requests, one attempt per request in a private durable directory.
A provider estimate and record limit are not a strict billing ceiling. An
ambiguous transfer is never automatically retried. No requests run at import.
"""
from __future__ import annotations

import hashlib
import importlib
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .apex_acquisition import Acquisition, AcquisitionPolicy, Estimate, review_budget
from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .provenance import canonical_json, stable_hash


class Historical(Protocol):
    def get_range(self, **kwargs: object) -> object: ...


@dataclass(frozen=True, slots=True)
class PurchaseApproval:
    campaign: str
    acquisition_sha256: str
    estimates_sha256: str
    expires_ms: int
    max_estimated_microusd: int
    max_records: int
    max_local_bytes: int
    acknowledges_variable_billing: bool

    def __post_init__(self) -> None:
        identifier(self.campaign)
        digest(self.acquisition_sha256)
        digest(self.estimates_sha256)
        integer(self.expires_ms, 2, MAX_MS)
        integer(self.max_estimated_microusd, 0, 10**12)
        integer(self.max_records, 1, 2_000_000)
        integer(self.max_local_bytes, 1, 1_000_000_000)
        if self.acknowledges_variable_billing is not True:
            raise ValueError("explicit variable billing acknowledgement required")


@dataclass(frozen=True, slots=True)
class DownloadRow:
    request_id: str
    status: str
    limit_records: int
    artifact_sha256: str | None
    bytes_written: int | None


@dataclass(frozen=True, slots=True)
class DownloadReport:
    approval_sha256: str
    rows: tuple[DownloadRow, ...]
    status: str
    report_sha256: str
    verifies_vendor_completeness: bool = False
    verifies_final_charge: bool = False
    authorizes_orders: bool = False


def _now() -> int:
    return integer(time.time_ns()//1_000_000, 1, MAX_MS)


def _write(path: Path, value: object) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(value)+"\n")
        stream.flush()
        os.fsync(stream.fileno())
    _sync(path.parent)


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _hash_file(path: Path, byte_limit: int) -> tuple[str, int]:
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise ValueError("download not a regular file")
    h = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            count += len(chunk)
            if count > byte_limit:
                raise ValueError("local artifact bound exceeded")
            h.update(chunk)
        os.fsync(stream.fileno())
    if not count:
        raise ValueError("empty historical artifact")
    return h.hexdigest(), count


def acquire(acquisition: Acquisition, policy: AcquisitionPolicy,
            estimates: tuple[Estimate, ...], approval: PurchaseApproval,
            quote_claim: Claim, data_reviewer: TrustKey, approval_claim: Claim,
            custodian: TrustKey, client: Historical, root: Path) -> DownloadReport:
    distinct_keys(data_reviewer, custodian)
    now = _now()
    approval_hash = stable_hash(approval)
    quote_hash = stable_hash((acquisition.report_sha256, estimates))
    verify(quote_claim, data_reviewer, "apex-download-estimates", "MARKET_DATA_REVIEWER", quote_hash)
    verify(approval_claim, custodian, "apex-download-approval", "CUSTODIAN", approval_hash)
    review = review_budget(acquisition, policy, estimates, now)
    if (review.blockers or approval.acquisition_sha256 != acquisition.report_sha256
            or approval.estimates_sha256 != stable_hash(estimates)
            or not max(e.observed_ms for e in estimates) <= quote_claim.signed_ms
            <= approval_claim.signed_ms <= now < approval.expires_ms
            or approval.expires_ms-approval_claim.signed_ms > 86_400_000
            or review.total_microusd > approval.max_estimated_microusd
            or len(estimates) > 128 or any(e.records == 0 for e in estimates)
            or sum(e.records+1 for e in estimates) > approval.max_records):
        raise ValueError("download approval, freshness, or budget gate")
    if not stat.S_ISDIR(root.lstat().st_mode) or root.lstat().st_mode & 0o077:
        raise ValueError("private operator-owned acquisition directory required")
    # Scope by acquisition, not approval: re-signing cannot bypass local
    # duplicate suppression. Preserve this directory and its external backup.
    campaign = root/acquisition.report_sha256
    campaign.mkdir(mode=0o700, exist_ok=False)
    _sync(root)
    _write(campaign/"approval.json", (approval, quote_claim, approval_claim))
    table = {e.request_id: e for e in estimates}
    rows: list[DownloadRow] = []
    remaining = approval.max_local_bytes
    for request in acquisition.requests:
        limit = table[request.identity].records+1
        current = _now()
        if (current >= approval.expires_ms or not remaining
                or not 0 <= current-table[request.identity].observed_ms <= policy.quote_max_age_ms):
            break
        slot = campaign/request.identity
        slot.mkdir(mode=0o700)
        _sync(campaign)
        _write(slot/"attempt.json", (request, limit, approval_hash, _now()))
        partial = slot/"capture.partial.dbn.zst"
        try:
            # SDK may internally retry; this caller never retries a request.
            client.get_range(dataset=request.dataset, symbols=[request.instrument_id],
                             schema=request.schema, stype_in="instrument_id",
                             stype_out="instrument_id", start=request.start_ms*1_000_000,
                             end=request.end_ms*1_000_000, limit=limit, path=partial)
            if partial.is_symlink():
                raise ValueError("unexpected symlink")
            partial.chmod(0o600)
            content_hash, count = _hash_file(partial, remaining)
            partial.rename(slot/"capture.dbn.zst")
            _sync(slot)
            row = DownloadRow(request.identity, "DOWNLOADED_UNREVIEWED", limit,
                              content_hash, count)
            _write(slot/"receipt.json", row)
            rows.append(row)
            remaining -= count
        except Exception:
            # Do not serialize SDK exception text (may contain credentials).
            # If bytes or billing occurred, operator must reconcile the attempt.
            row = DownloadRow(request.identity, "AMBIGUOUS_RECONCILIATION_REQUIRED",
                              limit, None, None)
            _write(slot/"ambiguous.json", row)
            rows.append(row)
            break
    status = ("DOWNLOADS_UNREVIEWED" if len(rows) == len(estimates)
              and all(r.status == "DOWNLOADED_UNREVIEWED" for r in rows)
              else "STOPPED_RECONCILE")
    material = (approval_hash, tuple(rows), status)
    report = DownloadReport(*material, stable_hash(("apex-download-v1", material)))
    _write(campaign/"report.json", report)
    return report


def sdk_historical() -> Historical:
    if not os.environ.get("DATABENTO_API_KEY"):
        raise ValueError("DATABENTO_API_KEY must be supplied privately")
    module = importlib.import_module("databento")
    client: Historical = module.Historical().timeseries
    return client
