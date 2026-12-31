"""Atomic admission of normalized DataBento captures with explicit operator custody."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import asdict
from pathlib import Path

from institutional.evidence import digest
from .contracts import Capture, Grant, Quote, HEADER, DEPTH_SCHEMA, file_bytes, optional_int, parse_int, sha


def load_json(path):
    return json.loads(file_bytes(path, 512 * 1024))


def read_capture(*, normalized, raw, definitions, grant_envelope, capture_envelope, key, now_ns, native_delay_ns=None):
    grant = Grant.verify(grant_envelope, key, now_ns)
    capture = Capture.verify(capture_envelope, key, grant)
    raw_bytes = file_bytes(raw)
    definition_bytes = file_bytes(definitions, 16 * 1024 * 1024)
    data = file_bytes(normalized)
    if tuple(hashlib.sha256(x).hexdigest() for x in (data, raw_bytes, definition_bytes)) != (
        capture.normalized_sha256, capture.raw_sha256, capture.definitions_sha256
    ):
        raise ValueError("capture bytes do not match signed manifest")
    # Normalizer definition contract: dated symbol identity, not inferred from symbol text.
    defs = json.loads(definition_bytes)
    if not isinstance(defs, list) or not 1 <= len(defs) <= 10_000:
        raise ValueError("definition bounds")
    from .contracts import exact_keys, identifier, integer, NS_MAX
    by_stream = {}
    for entry in defs:
        exact_keys(entry, {"publisher_id", "instrument_id", "symbol", "start_ns", "end_ns"})
        publisher = integer(entry["publisher_id"], 1, 2**16 - 1)
        instrument = integer(entry["instrument_id"], 1, 2**32 - 1)
        identifier(entry["symbol"])
        if instrument not in grant.instruments:
            raise PermissionError("definition outside grant")
        integer(entry["start_ns"], 1, NS_MAX - 1)
        integer(entry["end_ns"], entry["start_ns"] + 1, NS_MAX)
        by_stream.setdefault((publisher, instrument), []).append(entry)
    for intervals in by_stream.values():
        intervals.sort(key=lambda d: d["start_ns"])
        if any(a["end_ns"] > b["start_ns"] for a, b in zip(intervals, intervals[1:])):
            raise ValueError("overlapping dated instrument definitions")
    reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
    if tuple(next(reader, ())) != HEADER:
        raise ValueError("unexpected normalized schema")
    rows = []
    last_available = 0
    previous_by_stream = {}
    for fields in reader:
        if len(fields) != len(HEADER) or len(rows) >= capture.row_count:
            raise ValueError("capture row count or column mismatch")
        raw_record = dict(zip(HEADER, fields))
        row = Quote(**{
            field: value if field in {"symbol", "kind"} else (
                optional_int(value) if field in HEADER[-5:] else parse_int(value)
            ) for field, value in raw_record.items()
        }).validate(capture, grant)
        if row.ordinal != len(rows) + 1:
            raise ValueError("noncontiguous normalized export ordinals")
        if row.available_ns < last_available:
            raise ValueError("availability clock regressed")
        matching = [d for d in by_stream.get(row.stream, ())
                    if d["start_ns"] <= row.event_ns < d["end_ns"]]
        if len(matching) != 1 or matching[0]["symbol"] != row.symbol:
            raise ValueError("unresolved dated instrument identity")
        if row.kind == "CORRECTION":
            target = rows[row.replaces_ordinal - 1]
            if (target.stream != row.stream or target.symbol != row.symbol
                    or target.event_ns != row.event_ns or target.kind not in {"QUOTE", "CORRECTION"}):
                raise ValueError("correction lineage mismatch")
            if previous_by_stream.get(row.stream) != target.ordinal:
                raise ValueError("correction of a superseded quote requires independent reconciliation")
        if row.kind in {"QUOTE", "CORRECTION", "GAP", "WITHDRAW"}:
            previous_by_stream[row.stream] = row.ordinal
        rows.append(row)
        last_available = row.available_ns
    if len(rows) != capture.row_count:
        raise ValueError("truncated normalized capture")
    # Explicit gap remains visible. A vendor packet sequence is not an export ordinal
    # or a completeness proof, so it is retained but never assumed contiguous per symbol.
    receipt = {
        "schema": 1, "authority": "RESEARCH_ONLY",
        "dataset": capture.dataset, "capture": digest(asdict(capture)), "grant": digest(asdict(grant)),
        "rows": len(rows), "row_root": digest([row.proof for row in rows]),
        "explicit_gaps": sum(row.kind == "GAP" for row in rows),
        "start_ns": capture.start_ns, "end_ns": capture.end_ns,
        "clock_mode": capture.clock_mode, "provider_authentication_verified": False,
        "raw_decode_equivalence_verified": False, "external_completeness_verified": False,
        "execution_authority": False,
    }
    if capture.dataset != "SYNTHETIC" or native_delay_ns is not None:
        if native_delay_ns is None or capture.clock_mode != "historical-venue-receive-plus-modeled-delay":
            raise PermissionError("native reconciliation and explicit modeled delay required for historical captures")
        from .native_dbn import reconcile
        proof = reconcile(raw_bytes, defs, rows, dataset=capture.dataset, modeled_delay_ns=native_delay_ns,
                          schema="mbp-10" if capture.schema == DEPTH_SCHEMA else "mbp-1")
        receipt["native_reconciliation"] = proof
        receipt["raw_decode_equivalence_verified"] = True
    receipt["receipt"] = digest(receipt)
    return tuple(rows), receipt
