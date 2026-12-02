"""Strict normalized CSV import contract for independently retained source artifacts.

Not a provider-specific statement parser or proof of fee/source completeness.
A receipt clock must come from the actual independent capture, not a bar timestamp.
"""
from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .execution_attribution import _nonnegative_money
from .execution_meta_labels import PaperOutcomeAdmission, _price, _stamp, _text, _unique_json
from .paper_evidence_collector import _private_write, verify_reviewed_outcomes
from .provenance import canonical_json

_MAX = 32*1024*1024
FEE_HEADER = ("venue_order_id", "fees_usd", "rebates_usd")
QUOTE_HEADER = ("quote_id", "ticker", "event_ts_utc", "received_ts_utc", "kind", "bid", "ask")


def pinned_bytes(path: Path, pin: str) -> bytes:
    with path.open("rb") as handle:
        raw = handle.read(_MAX+1)
    if not raw or len(raw) > _MAX or hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("normalized source pin or size")
    return raw


def _csv_rows(raw: bytes, header: tuple[str, ...], limit: int) -> list[dict[str, str]]:
    if not raw or len(raw) > _MAX:
        raise ValueError("CSV source bound")
    rows: list[dict[str, str]] = []
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
        if tuple(next(reader, ())) != header:
            raise ValueError("CSV source header")
        for row in reader:
            if len(rows) >= limit or len(row) != len(header):
                raise ValueError("CSV row bound or shape")
            if any(len(value) > 512 or value != value.strip() or "\x00" in value for value in row):
                raise ValueError("CSV invalid field")
            rows.append(dict(zip(header, row, strict=True)))
    except (csv.Error, UnicodeError) as exc:
        raise ValueError("CSV invalid encoding or framing") from exc
    return rows


def normalize_fee_csv(raw: bytes) -> list[dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for row in _csv_rows(raw, FEE_HEADER, 500):
        identity = _text(row["venue_order_id"])
        if identity in result:
            raise ValueError("duplicate explicit fee order")
        result[identity] = {
            "venue_order_id": identity,
            "fees_usd": format(_nonnegative_money(row["fees_usd"]), "f"),
            "rebates_usd": format(_nonnegative_money(row["rebates_usd"]), "f"),
        }
    return [result[key] for key in sorted(result)]


def normalize_quote_csv(raw: bytes) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    seen: set[str] = set()
    clocks: dict[str, tuple[datetime, datetime]] = {}
    for row in _csv_rows(raw, QUOTE_HEADER, 100_000):
        identity, ticker = _text(row["quote_id"]), _text(row["ticker"])
        event, received = _stamp(row["event_ts_utc"]), _stamp(row["received_ts_utc"])
        kind = row["kind"]
        previous = clocks.get(ticker)
        if (
            identity in seen or event > received
            or (previous is not None and (event < previous[0] or received < previous[1]))
        ):
            raise ValueError("quote source chronology or identity")
        seen.add(identity)
        clocks[ticker] = event, received
        bid: str | None
        ask: str | None
        if kind == "QUOTE":
            p, q = _price(row["bid"]), _price(row["ask"])
            if q < p:
                raise ValueError("crossed source quote")
            bid, ask = format(p, "f"), format(q, "f")
        elif kind in ("GAP", "WITHDRAWAL") and not row["bid"] and not row["ask"]:
            bid = ask = None
        else:
            raise ValueError("quote source invalidation shape")
        result.append({
            "quote_id": identity, "ticker": ticker, "kind": kind,
            "event_ts_utc": event.isoformat(), "received_ts_utc": received.isoformat(),
            "bid": bid, "ask": ask,
        })
    return result


@dataclass(frozen=True, slots=True)
class NormalizedSourceReceipt:
    source_sha256: str
    fee_source_sha256: str
    quote_source_sha256: str
    fee_rows: int
    quote_rows: int
    authority: str = "RESEARCH_ONLY"
    certifies_provider_completeness: bool = False
    authorizes_training: bool = False


def normalize_cost_sources(
    admission: PaperOutcomeAdmission, *, outcome_draft: Path, outcome_draft_pin: str,
    fee_path: Path, fee_pin: str, quote_path: Path, quote_pin: str,
    market_source_id: str, through: datetime, collected: datetime, output: Path,
    coverage: Path | None = None, coverage_pin: str | None = None,
) -> NormalizedSourceReceipt:
    outcome = verify_reviewed_outcomes(
        admission, draft_path=outcome_draft, draft_pin=outcome_draft_pin,
    )
    if (
        through.tzinfo is None or collected.tzinfo is None
        or through.utcoffset() is None or collected.utcoffset() is None
        or outcome.reviewed_ts_utc is None
        or not through <= collected <= admission.as_of
        or collected < outcome.reviewed_ts_utc
        or not market_source_id or market_source_id == outcome.source_id
        or (coverage is None) != (coverage_pin is None)
    ):
        raise ValueError("normalized source scope or chronology")
    fees = normalize_fee_csv(pinned_bytes(fee_path, fee_pin))
    quotes = normalize_quote_csv(pinned_bytes(quote_path, quote_pin))
    if {row["venue_order_id"] for row in fees} != {
        label.venue_order_id for label in outcome.labels if label.venue_order_id is not None
    }:
        raise ValueError("normalized entry fee roster mismatch")
    if any(_stamp(row["received_ts_utc"]) > through for row in quotes):
        raise ValueError("normalized source contains future quote")
    coverage_data = (
        _unique_json(pinned_bytes(coverage, coverage_pin))
        if coverage is not None and coverage_pin is not None else None
    )
    raw = canonical_json({
        "schema": "scorpion.paper-cost-source.v2", "authority": "RESEARCH_ONLY",
        "account_ref": outcome.account_ref, "market_source_id": market_source_id,
        "journal_sha256": outcome.journal_sha256, "outcome_export_sha256": outcome.export_sha256,
        "fee_source_sha256": fee_pin, "quote_source_sha256": quote_pin,
        "observed_through_ts_utc": through, "collected_ts_utc": collected,
        "complete_fee_export": True, "fees": fees, "quotes": quotes,
        "session_coverage": coverage_data,
    }).encode()
    _private_write(output, raw)
    return NormalizedSourceReceipt(
        hashlib.sha256(raw).hexdigest(), fee_pin, quote_pin, len(fees), len(quotes),
    )
