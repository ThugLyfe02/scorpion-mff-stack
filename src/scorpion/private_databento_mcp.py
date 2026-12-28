"""Private stdio-only Databento metadata MCP. No market-data purchase or order tools."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .provenance import stable_hash

ORIGIN = "https://hist.databento.com"
DATASETS = frozenset({"GLBX.MDP3", "OPRA.PILLAR", "XNAS.ITCH", "DBEQ.BASIC"})
SCHEMAS = frozenset({"mbo", "mbp-1", "mbp-10", "trades", "tbbo", "definition", "ohlcv-1m"})
_READ = frozenset({"list_datasets", "list_schemas", "get_dataset_range"})
_ESTIMATE = frozenset({"get_cost", "get_billable_size", "get_record_count"})
Transport = Callable[[str, str, dict[str, str]], object]


class Refused(ValueError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        return None


class MetadataTransport:
    """Fixed official origin and metadata routes only, no ambient proxy or redirects."""

    def __init__(self, key: str) -> None:
        if not key or len(key) > 128 or any(c.isspace() for c in key):
            raise Refused("metadata credential missing or malformed")
        self._authorization = "Basic " + base64.b64encode((key + ":").encode()).decode()

    def __call__(self, method: str, operation: str, params: dict[str, str]) -> object:
        if not ((method == "GET" and operation in _READ)
                or (method == "POST" and operation in _ESTIMATE)):
            raise Refused("non-metadata route refused")
        url = ORIGIN + "/v0/metadata." + operation
        data = urllib.parse.urlencode(params).encode()
        if method == "GET":
            url += "?" + data.decode() if data else ""
        req = urllib.request.Request(
            url, method=method, data=data if method == "POST" else None,
            headers={"Authorization": self._authorization, "Accept": "application/json",
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            with opener.open(req, timeout=8) as response:
                raw = response.read(1_048_577)
                if response.status != 200 or len(raw) > 1_048_576:
                    raise Refused("metadata response refused")
                return json.loads(raw, parse_float=Decimal)
        except Exception:
            raise Refused("provider metadata unavailable") from None


@dataclass(frozen=True, slots=True)
class Limits:
    max_calls: int = 60
    max_estimated_micro_usd: int = 30_000_000
    max_bytes: int = 1_000_000_000
    max_records: int = 10_000_000

    def __post_init__(self) -> None:
        if any(type(x) is not int or x <= 0 for x in (
            self.max_calls, self.max_estimated_micro_usd, self.max_bytes, self.max_records,
        )) or self.max_calls > 300 or self.max_estimated_micro_usd > 30_000_000:
            raise Refused("operator limit invalid")


def _timestamp(value: str) -> datetime:
    # Only explicit UTC ISO seconds; ambiguous local time and broad date-only requests refused.
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
        raise Refused("UTC timestamp required")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _int(value: object) -> int:
    if type(value) is not int or not 0 <= value <= 10**15:
        raise Refused("invalid provider count")
    return value


def _cost(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise Refused("invalid provider cost")
    cost = Decimal(str(value))
    if not cost.is_finite() or not 0 <= cost <= 1_000_000:
        raise Refused("invalid provider cost")
    return int((cost * 1_000_000).to_integral_value(rounding=ROUND_CEILING))


class PrivateMetadata:
    """Session-bound call/estimate budget; purchases are structurally impossible."""

    def __init__(self, transport: Transport, limits: Limits = Limits(),
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._transport = transport
        self.limits = limits
        self._now = now
        self._lock = threading.Lock()
        self.calls = 0
        self.estimated_micro_usd = 0

    def _read(self, method: str, operation: str, params: dict[str, str]) -> object:
        if self.calls >= self.limits.max_calls:
            raise Refused("session metadata call budget exhausted")
        self.calls += 1  # attempted calls count even if the provider rejects them
        return self._transport(method, operation, params)

    @staticmethod
    def _authority() -> dict[str, object]:
        return {"authority": "METADATA_ONLY", "authorizes_download": False,
                "verifies_live_entitlement": False, "purchase_limit_usd": 0}

    def capabilities(self) -> dict[str, object]:
        with self._lock:
            return {**self._authority(), "datasets": sorted(DATASETS),
                    "schemas": sorted(SCHEMAS), "remaining_calls": self.limits.max_calls-self.calls,
                    "remaining_estimate_micro_usd": max(
                        0, self.limits.max_estimated_micro_usd-self.estimated_micro_usd),
                    "max_window_hours": 24, "max_instruments": 8}

    def catalog(self) -> dict[str, object]:
        with self._lock:
            try:
                rows = self._read("GET", "list_datasets", {})
                if not isinstance(rows, list) or not all(isinstance(x, str) for x in rows):
                    raise Refused("invalid catalog")
                return {**self._authority(), "status": "CATALOG_RETURNED",
                        "datasets": sorted(DATASETS.intersection(rows))}
            except Exception:
                return {**self._authority(), "status": "CATALOG_REFUSED"}

    def dataset(self, dataset: str) -> dict[str, object]:
        if dataset not in DATASETS:
            return {**self._authority(), "status": "SCOPE_REFUSED"}
        with self._lock:
            try:
                schemas = self._read("GET", "list_schemas", {"dataset": dataset})
                bounds = self._read("GET", "get_dataset_range", {"dataset": dataset})
                if not isinstance(schemas, list) or not all(isinstance(x, str) for x in schemas):
                    raise Refused("invalid schema list")
                if not isinstance(bounds, dict):
                    raise Refused("invalid dataset range")
                start, end = bounds.get("start"), bounds.get("end")
                if not all(isinstance(x, str) and len(x) <= 40 for x in (start, end)):
                    raise Refused("invalid dataset range")
                # Do not relay arbitrary provider text; only valid ISO date/timestamp strings.
                for value in (start, end):
                    datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                return {**self._authority(), "status": "HISTORICAL_METADATA_RETURNED",
                        "dataset": dataset, "schemas": sorted(SCHEMAS.intersection(schemas)),
                        "start": start, "end": end}
            except Exception:
                return {**self._authority(), "status": "DATASET_METADATA_REFUSED"}

    def estimate(self, dataset: str, schema: str, instrument_ids: list[int],
                 start_utc: str, end_utc: str) -> dict[str, object]:
        try:
            start, end = _timestamp(start_utc), _timestamp(end_utc)
            if (dataset not in DATASETS or schema not in SCHEMAS
                    or not 1 <= len(instrument_ids) <= 8
                    or any(type(x) is not int or not 1 <= x < 2**32 for x in instrument_ids)
                    or len(set(instrument_ids)) != len(instrument_ids)
                    or not timedelta(0) < end-start <= timedelta(hours=24)
                    or end > self._now()):
                raise Refused("estimate scope refused")
            params = {"dataset": dataset, "schema": schema, "stype_in": "instrument_id",
                      "stype_out": "instrument_id",
                      "symbols": ",".join(map(str, sorted(instrument_ids))),
                      "start": start_utc, "end": end_utc}
        except Exception:
            return {**self._authority(), "status": "SCOPE_REFUSED"}
        with self._lock:
            try:
                if self.estimated_micro_usd >= self.limits.max_estimated_micro_usd:
                    raise Refused("session estimate budget exhausted")
                cost = _cost(self._read("POST", "get_cost", params))
                self.estimated_micro_usd += cost
                if self.estimated_micro_usd > self.limits.max_estimated_micro_usd:
                    return {**self._authority(), "status": "ESTIMATE_COST_CAP_EXCEEDED",
                            "cost_micro_usd": cost}
                size = _int(self._read("POST", "get_billable_size", params))
                count = _int(self._read("POST", "get_record_count", params))
                status = ("ESTIMATE_WITHIN_LIMITS" if size <= self.limits.max_bytes
                          and count <= self.limits.max_records else "ESTIMATE_SIZE_CAP_EXCEEDED")
                result = {**self._authority(), "status": status, "request": params,
                          "cost_micro_usd": cost, "billable_bytes": size, "records": count,
                          "observed_at": self._now().isoformat()}
                return {**result, "report_sha256": stable_hash(result)}
            except Exception:
                return {**self._authority(), "status": "ESTIMATE_REFUSED"}


def build_server(service: PrivateMetadata) -> FastMCP:
    server = FastMCP("Scorpion Private Databento Metadata")
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)

    @server.tool(annotations=read_only)
    def capabilities() -> dict[str, object]:
        """Return restrictions; no external call."""
        return service.capabilities()

    @server.tool(annotations=read_only)
    def catalog() -> dict[str, object]:
        """Check metadata authentication and allowlisted catalog visibility."""
        return service.catalog()

    @server.tool(annotations=read_only)
    def dataset(dataset: str) -> dict[str, object]:
        """Read available historical schemas and range, not live licensing."""
        return service.dataset(dataset)

    @server.tool(annotations=read_only)
    def estimate(dataset: str, schema: str, instrument_ids: list[int],
                 start_utc: str, end_utc: str) -> dict[str, object]:
        """Price and size estimate for explicit instruments; cannot download data."""
        return service.estimate(dataset, schema, instrument_ids, start_utc, end_utc)

    return server


def main() -> None:
    logging.disable(logging.CRITICAL)
    try:
        key = os.environ.get("DATABENTO_API_KEY", "")
        server = build_server(PrivateMetadata(MetadataTransport(key)))
    except Exception:
        raise SystemExit("Private metadata server unavailable; verify secret provisioning.") from None
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
