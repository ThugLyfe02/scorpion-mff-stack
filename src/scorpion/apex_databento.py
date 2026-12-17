"""Authenticated historical metadata bridge. No time-series download or order path."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any

from .apex_acquisition import (
    Acquisition,
    AcquisitionPolicy,
    BudgetReview,
    Estimate,
    Gap,
    Request,
    review_budget,
)
from .provenance import canonical_json, stable_hash

DATASETS = ("GLBX.MDP3", "OPRA.PILLAR", "XNAS.ITCH", "DBEQ.BASIC")
MAX_METADATA_REQUESTS = 500


def wall_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass(frozen=True, slots=True)
class DatasetAccess:
    dataset: str
    status: str
    schemas: tuple[str, ...]
    range_start: str | None = None
    range_end: str | None = None


@dataclass(frozen=True, slots=True)
class Probe:
    observed_ms: int
    datasets: tuple[DatasetAccess, ...]
    status: str
    verifies_live_entitlement: bool = False
    authorizes_download: bool = False


def probe(client: Any, clock: Callable[[], int] = wall_ms) -> Probe:
    """Catalog visibility is not live or download entitlement."""
    try:
        listed = set(client.metadata.list_datasets())
    except Exception:
        return Probe(clock(), (), "METADATA_AUTH_OR_TRANSPORT_FAILED")
    rows = []
    for dataset in DATASETS:
        if dataset not in listed:
            rows.append(DatasetAccess(dataset, "NOT_IN_CATALOG", ()))
            continue
        try:
            schemas = tuple(sorted(str(s) for s in client.metadata.list_schemas(dataset=dataset)))
            bounds = client.metadata.get_dataset_range(dataset=dataset)
            start, end = bounds["start"], bounds["end"]
            if not isinstance(start, str) or not isinstance(end, str):
                raise ValueError("invalid range")
            rows.append(DatasetAccess(dataset, "HISTORICAL_METADATA_RETURNED", schemas, start, end))
        except Exception:
            rows.append(DatasetAccess(dataset, "DATASET_METADATA_FAILED", ()))
    return Probe(clock(), tuple(rows), "CATALOG_RETURNED")


@dataclass(frozen=True, slots=True)
class EstimateFailure:
    request_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class EstimateRun:
    estimates: tuple[Estimate, ...]
    failures: tuple[EstimateFailure, ...]
    review: BudgetReview
    report_sha256: str
    authority: str = "METADATA_ESTIMATION_ONLY"
    authorizes_download: bool = False


def _params(request: Request) -> dict[str, object]:
    if type(request.instrument_id) is not int or not 1 <= request.instrument_id < 2**32:
        raise ValueError("instrument ID scope")
    return {
        "dataset": "GLBX.MDP3", "schema": request.schema,
        "symbols": [str(request.instrument_id)], "stype_in": "instrument_id",
        "start": request.start_ms * 1_000_000, "end": request.end_ms * 1_000_000,
    }


def _estimate(client: Any, request: Request, clock: Callable[[], int]) -> Estimate:
    params = _params(request)
    observed = clock()  # oldest constituent observation; never refresh early estimates
    cost = Decimal(str(client.metadata.get_cost(**params)))
    size = client.metadata.get_billable_size(**params)
    count = client.metadata.get_record_count(**params)
    if not cost.is_finite() or not 0 <= cost <= 1_000_000:
        raise ValueError("invalid provider cost")
    if type(size) is not int or type(count) is not int:
        raise ValueError("invalid provider integer")
    micro = int((cost * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
    normalized = (request.identity, params, str(cost), size, count, observed)
    return Estimate(request.identity, observed, micro, size, count,
                    stable_hash(("databento-normalized-metadata-v1", normalized)))


def collect_estimates(
    client: Any, acquisition: Acquisition, policy: AcquisitionPolicy,
    clock: Callable[[], int] = wall_ms,
) -> EstimateRun:
    """Query only a complete, hash-verified acquisition. Fail closed on missing estimates."""
    initial = review_budget(acquisition, policy, (), clock())
    if (acquisition.authority != "METADATA_ESTIMATION_ONLY" or acquisition.authorizes_download
            or len(acquisition.requests) > min(MAX_METADATA_REQUESTS, policy.max_requests)):
        raise ValueError("acquisition authority or request limit")
    for request in acquisition.requests:
        _params(request)  # validate all IDs before contacting the provider
    estimates: list[Estimate] = []
    failures: list[EstimateFailure] = []
    if initial.blockers == ("MISSING_ESTIMATES",):
        for index, request in enumerate(acquisition.requests):
            try:
                estimates.append(_estimate(client, request, clock))
            except Exception:
                failures.append(EstimateFailure(request.identity, "PROVIDER_ESTIMATE_FAILED"))
                failures.extend(
                    EstimateFailure(r.identity, "NOT_ATTEMPTED_AFTER_FAILURE")
                    for r in acquisition.requests[index+1:]
                )
                break
    review = review_budget(acquisition, policy, tuple(estimates), clock())
    payload = (tuple(estimates), tuple(failures), review)
    return EstimateRun(*payload, stable_hash(("apex-databento-estimate-v1", payload)))


def _read_pinned(path: Path, expected: str) -> dict[str, Any]:
    with path.open("rb") as source:
        raw = source.read((16 << 20)+1)
    if len(raw) > 16 << 20 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("input size or digest")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("input object")
    return parsed


def _decode(data: dict[str, Any]) -> tuple[Acquisition, AcquisitionPolicy]:
    if set(data) != {"authority", "acquisition", "policy"}:
        raise ValueError("input scope")
    if data["authority"] != "METADATA_ESTIMATION_ONLY":
        raise ValueError("input authority")
    raw = dict(data["acquisition"])
    requests = tuple(Request(**dict(r, signals=tuple(r["signals"]))) for r in raw.pop("requests"))
    gaps = tuple(Gap(**r) for r in raw.pop("gaps"))
    policy = dict(data["policy"])
    return (Acquisition(requests=requests, gaps=gaps, **raw),
            AcquisitionPolicy(**dict(policy, schemas=tuple(policy["schemas"]))))


def _client() -> Any:
    # No credential in argv, reports, config or exceptions.
    if not os.environ.get("DATABENTO_API_KEY", "").strip():
        raise RuntimeError("DATABENTO_API_KEY is not set")
    import databento

    return databento.Historical()


def _write_private(path: Path, value: object) -> None:
    payload = canonical_json(value)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(payload+"\n")
        output.flush()
        os.fsync(output.fileno())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "estimate"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--input-sha256")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    # SDK diagnostics must not print secret-bearing requests, tracebacks or URLs.
    logging.disable(logging.CRITICAL)
    try:
        if args.out.exists():
            raise ValueError("output already exists")
        result: Probe | EstimateRun
        if args.mode == "probe":
            if args.input is not None or args.input_sha256 is not None:
                raise ValueError("unexpected input")
            result = probe(_client())
        else:
            if args.input is None or args.input_sha256 is None:
                raise ValueError("pinned input required")
            acquisition, policy = _decode(_read_pinned(args.input, args.input_sha256))
            result = collect_estimates(_client(), acquisition, policy)
        _write_private(args.out, result)
    except Exception:
        parser.exit(2, "Databento metadata command failed; check local key, SDK, input and output.\n")
    if isinstance(result, Probe) and result.status != "CATALOG_RETURNED":
        parser.exit(1, "Provider metadata probe failed. See private report.\n")
    if isinstance(result, EstimateRun) and result.review.status == "BLOCKED":
        parser.exit(1, "Acquisition metadata review blocked. See private report.\n")


if __name__ == "__main__":
    main()
