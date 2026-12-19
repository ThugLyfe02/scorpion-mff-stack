"""Join declared download receipts to independently admitted native export segments."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_acquisition import Acquisition
from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_download import DownloadReport, PurchaseApproval
from .apex_futures import identifier
from .apex_native import NS, NativeAdmission
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Conversion:
    request: str
    segment: str
    raw_sha256: str
    normalized_export_sha256: str
    converter_sha256: str

    def __post_init__(self) -> None:
        identifier(self.request)
        identifier(self.segment)
        for v in (self.raw_sha256, self.normalized_export_sha256, self.converter_sha256):
            digest(v)


@dataclass(frozen=True, slots=True)
class HistoricalReport:
    acquisition_sha256: str
    download_sha256: str
    native_sha256: str
    reviewed_lineage_sha256: str
    missing_requests: tuple[str, ...]
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    verifies_raw_bytes: bool = False
    verifies_transformation_correctness: bool = False
    verifies_vendor_completeness: bool = False
    authorizes_orders: bool = False


def reconcile(acquisition: Acquisition, approval: PurchaseApproval, download: DownloadReport,
              admitted: NativeAdmission, conversions: tuple[Conversion, ...],
              receipt_claim: Claim, custodian: TrustKey, lineage_claim: Claim,
              reviewer: TrustKey) -> HistoricalReport:
    distinct_keys(custodian, reviewer)
    a = (acquisition.plan_sha256, acquisition.bindings_sha256, acquisition.policy_sha256,
         acquisition.requests, acquisition.gaps, acquisition.unmerged_symbol_ms,
         acquisition.merged_symbol_ms)
    d = (download.approval_sha256, download.rows, download.status)
    n = (admitted.contract_sha256, admitted.records_sha256, admitted.review_sha256,
         admitted.audits)
    if (acquisition.report_sha256 != stable_hash(("apex-acquisition-v1", a))
            or approval.acquisition_sha256 != acquisition.report_sha256
            or download.approval_sha256 != stable_hash(approval)
            or download.report_sha256 != stable_hash(("apex-download-v1", d))
            or admitted.report_sha256 != stable_hash(("apex-native-admission-v1", n))
            or len(conversions) > 2000):
        raise ValueError("historical lineage digest binding")
    verify(receipt_claim, custodian, "apex-historical-receipt", "CUSTODIAN",
           stable_hash((acquisition.report_sha256, approval, download.report_sha256)))
    verify(lineage_claim, reviewer, "apex-historical-conversion", "MARKET_DATA_REVIEWER",
           stable_hash((download.report_sha256, admitted.report_sha256, conversions)))
    if receipt_claim.signed_ms > lineage_claim.signed_ms:
        raise ValueError("historical review chronology")
    requests = {r.identity: r for r in acquisition.requests}
    receipts = {r.request_id: r for r in download.rows}
    segments = {a.segment.identity: a for a in admitted.audits}
    if (len(requests) != len(acquisition.requests) or len(receipts) != len(download.rows)
            or not set(receipts) <= set(requests)
            or len(segments) != len(admitted.audits)
            or len({c.segment for c in conversions}) != len(conversions)
            or len({c.request for c in conversions}) != len(conversions)):
        raise ValueError("duplicate or unbound acquisition lineage")
    blockers: set[str] = set()
    if acquisition.gaps:
        blockers.add("ACQUISITION_GAPS")
    if download.status != "DOWNLOADS_UNREVIEWED" or set(receipts) != set(requests):
        blockers.add("INCOMPLETE_DOWNLOAD")
    for c in conversions:
        r, receipt, segment = requests.get(c.request), receipts.get(c.request), segments.get(
            c.segment)
        if r is None or receipt is None or segment is None:
            raise ValueError("unbound conversion")
        s = segment.segment
        if (r.schema != "mbp-1" or receipt.status != "DOWNLOADED_UNREVIEWED"
                or c.raw_sha256 != receipt.artifact_sha256
                or c.normalized_export_sha256 != s.original_export_sha256
                or (s.symbol, s.instrument_id, s.start_ns, s.end_ns) !=
                (r.symbol, r.instrument_id, r.start_ms*NS, r.end_ms*NS)):
            raise ValueError("conversion scope mismatch")
        if (segment.blockers or not segment.snapshots or receipt.bytes_written is None
                or receipt.bytes_written <= 0 or s.declared_records >= receipt.limit_records):
            blockers.add("NATIVE_SEGMENT_UNQUALIFIED_OR_LIMIT_REACHED")
    missing = tuple(sorted(r.identity for r in requests.values() if r.schema == "mbp-1"
                           and r.identity not in {c.request for c in conversions}))
    if missing or set(segments) != {c.segment for c in conversions} or not conversions:
        blockers.add("NATIVE_LINEAGE_INCOMPLETE")
    values = (acquisition.report_sha256, download.report_sha256, admitted.report_sha256,
              stable_hash((receipt_claim, lineage_claim)), missing, tuple(sorted(blockers)),
              "BLOCKED" if blockers else "DECLARED_LINEAGE_READY_FOR_REVIEW")
    return HistoricalReport(*values, stable_hash(("apex-historical-lineage-v1", values)))
