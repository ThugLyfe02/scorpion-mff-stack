"""Strict research capture contract, independent of broker and provider sessions."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from institutional.evidence import canonical, digest

MAX_BYTES = 128 * 1024 * 1024
MAX_ROWS = 250_000
NS_MAX = 4_102_444_800_000_000_000
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
DATASETS = frozenset({"GLBX.MDP3", "OPRA.PILLAR", "XNAS.ITCH", "DBEQ.BASIC", "SYNTHETIC"})
SCHEMA = "scorpion-normalized-mbp1-v1"
DEPTH_SCHEMA = "scorpion-normalized-mbp10-top-v1"
HEADER = ("ordinal", "publisher_id", "instrument_id", "symbol", "event_ns",
          "venue_recv_ns", "available_ns", "sequence", "flags", "kind",
          "bid_nano", "ask_nano", "bid_size", "ask_size", "replaces_ordinal")


def integer(x, low, high):
    if type(x) is not int or not low <= x <= high:
        raise ValueError("integer outside contract")
    return x


def identifier(x):
    if not isinstance(x, str) or not ID.fullmatch(x):
        raise ValueError("invalid identifier")
    return x


def sha(x):
    if not isinstance(x, str) or not SHA.fullmatch(x):
        raise ValueError("invalid SHA256")
    return x


def exact_keys(obj, expected):
    if not isinstance(obj, dict) or set(obj) != set(expected):
        raise ValueError("invalid contract fields")


def file_bytes(path, limit=MAX_BYTES):
    """Read bounded bytes once; verify the same bytes that are parsed."""
    with Path(path).open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file exceeds admission budget")
    return data


def secret(key):
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("operator verification key must contain at least 32 bytes")
    return key


def sign(value, key):
    return hmac.new(secret(key), canonical(value).encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Grant:
    grant_id: str
    dataset: str
    schema: str
    instruments: tuple[int, ...]
    start_ns: int
    end_ns: int
    expires_ns: int
    max_rows: int
    usage: str
    issuer: str

    @classmethod
    def verify(cls, envelope, key, now_ns):
        exact_keys(envelope, {"grant", "mac"})
        raw = envelope["grant"]
        exact_keys(raw, cls.__dataclass_fields__)
        if not hmac.compare_digest(sign(raw, key), sha(envelope["mac"])):
            raise PermissionError("grant authorization MAC mismatch")
        grant = cls(**{**raw, "instruments": tuple(raw["instruments"])})
        identifier(grant.grant_id)
        identifier(grant.issuer)
        if grant.dataset not in DATASETS or grant.schema not in {SCHEMA, DEPTH_SCHEMA}:
            raise PermissionError("dataset or schema not authorized")
        if grant.dataset == "SYNTHETIC" and grant.schema != SCHEMA:
            raise PermissionError("synthetic depth schema not admitted")
        if grant.usage != ("synthetic-research" if grant.dataset == "SYNTHETIC" else "private-historical-research"):
            raise PermissionError("unsupported usage; no redistribution or execution rights")
        integer(grant.start_ns, 1, NS_MAX)
        integer(grant.end_ns, grant.start_ns + 1, NS_MAX)
        integer(grant.expires_ns, 1, NS_MAX)
        integer(now_ns, 1, NS_MAX)
        if now_ns >= grant.expires_ns:
            raise PermissionError("operator grant expired")
        if not 1 <= len(grant.instruments) <= 1000 or len(set(grant.instruments)) != len(grant.instruments):
            raise ValueError("invalid instrument scope")
        for instrument in grant.instruments:
            integer(instrument, 1, 2**32 - 1)
        integer(grant.max_rows, 1, MAX_ROWS)
        return grant


@dataclass(frozen=True)
class Capture:
    capture_id: str
    dataset: str
    schema: str
    grant_id: str
    normalizer: str
    normalized_sha256: str
    raw_sha256: str
    definitions_sha256: str
    row_count: int
    start_ns: int
    end_ns: int
    clock_mode: str

    @classmethod
    def verify(cls, envelope, key, grant):
        exact_keys(envelope, {"capture", "mac"})
        raw = envelope["capture"]
        exact_keys(raw, cls.__dataclass_fields__)
        if not hmac.compare_digest(sign(raw, key), sha(envelope["mac"])):
            raise PermissionError("capture MAC mismatch")
        capture = cls(**raw)
        for value in (capture.capture_id, capture.normalizer):
            identifier(value)
        for value in (capture.normalized_sha256, capture.raw_sha256, capture.definitions_sha256):
            sha(value)
        if (capture.dataset, capture.schema, capture.grant_id) != (grant.dataset, grant.schema, grant.grant_id):
            raise PermissionError("capture outside grant")
        integer(capture.start_ns, grant.start_ns, grant.end_ns - 1)
        integer(capture.end_ns, capture.start_ns + 1, grant.end_ns)
        integer(capture.row_count, 1, grant.max_rows)
        if capture.clock_mode not in {"historical-venue-receive-plus-modeled-delay", "independently-recorded-availability"}:
            raise ValueError("explicit availability semantics required")
        return capture


@dataclass(frozen=True)
class Quote:
    ordinal: int
    publisher_id: int
    instrument_id: int
    symbol: str
    event_ns: int
    venue_recv_ns: int
    available_ns: int
    sequence: int
    flags: int
    kind: str
    bid_nano: int | None
    ask_nano: int | None
    bid_size: int | None
    ask_size: int | None
    replaces_ordinal: int | None

    def validate(self, capture, grant):
        integer(self.ordinal, 1, MAX_ROWS)
        integer(self.publisher_id, 1, 2**16 - 1)
        integer(self.instrument_id, 1, 2**32 - 1)
        if self.instrument_id not in grant.instruments:
            raise PermissionError("instrument outside grant")
        identifier(self.symbol)
        integer(self.event_ns, capture.start_ns, capture.end_ns - 1)
        integer(self.venue_recv_ns, self.event_ns, NS_MAX)
        integer(self.available_ns, self.venue_recv_ns, NS_MAX)
        integer(self.sequence, 0, 2**32 - 1)
        integer(self.flags, 0, 255)
        if self.kind not in {"QUOTE", "CORRECTION", "WITHDRAW", "GAP", "HEARTBEAT"}:
            raise ValueError("unknown event kind")
        if self.kind in {"QUOTE", "CORRECTION"}:
            integer(self.bid_nano, 1, 10**16)
            integer(self.ask_nano, self.bid_nano, 10**16)
            integer(self.bid_size, 1, 10**9)
            integer(self.ask_size, 1, 10**9)
        elif any(v is not None for v in (self.bid_nano, self.ask_nano, self.bid_size, self.ask_size)):
            raise ValueError("nonquote event has quote fields")
        if self.kind == "CORRECTION":
            integer(self.replaces_ordinal, 1, self.ordinal - 1)
        elif self.replaces_ordinal is not None:
            raise ValueError("only correction can replace observation")
        return self

    @property
    def stream(self):
        return self.publisher_id, self.instrument_id

    @property
    def midpoint(self):
        if self.kind not in {"QUOTE", "CORRECTION"}:
            raise ValueError("missing quote")
        return (self.bid_nano + self.ask_nano) / 2e9

    @property
    def proof(self):
        return digest(asdict(self))


def parse_int(value):
    if not re.fullmatch(r"0|[1-9][0-9]{0,18}", value or ""):
        raise ValueError("noncanonical integer")
    return int(value)


def optional_int(value):
    return None if value == "" else parse_int(value)


def finite_number(value, low, high):
    if type(value) not in (int, float):
        raise ValueError("expected finite numeric value")
    try:
        d = Decimal(str(value))
        if not d.is_finite() or not Decimal(str(low)) <= d <= Decimal(str(high)):
            raise ValueError("numeric outside range")
    except InvalidOperation as e:
        raise ValueError("invalid numeric") from e
    return float(d)
