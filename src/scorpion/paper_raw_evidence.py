"""Bounded raw-paper adapters: explicit statements and original receipt clocks.

A parsed statement is still independently attested evidence, not a provider
signature. Unknown fees, cash movements and receipt clocks are never invented.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import os
import tempfile
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import MARKET_TZ
from .delivery import paper_money
from .execution_attribution import _load_cost_policy, _nonnegative_money
from .execution_meta_labels import (
    PaperOutcomeAdmission,
    _bounded_bytes,
    _fields,
    _stamp,
    _text,
    _unique_json,
)
from .paper_evidence_collector import (
    ObservedFill,
    VenuePass,
    _fill,
    _private_write,
    _query,
    _read_pass,
    replay_venue_artifact,
    verify_reviewed_outcomes,
)
from .paper_venue import ORIGIN, Transport, _json, _send, _time, _uuid
from .provenance import canonical_json, stable_hash
from .session_calendar import session_hours
from .session_service import read_verified_paper_records

_MAX_BYTES = 32 * 1024 * 1024
_MAX_ROWS = 100_000
_FEE_COLUMNS = (
    "account_ref", "session_date", "venue_order_id", "currency", "fees_usd", "rebates_usd",
)


def pinned_bytes(path: Path, pin: str, *, limit: int = _MAX_BYTES) -> bytes:
    raw = _bounded_bytes(path, limit)
    if not raw or hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("raw evidence pin mismatch")
    return raw


def parse_fee_statement(
    path: Path, pin: str, *, account: str, day: date, orders: set[str],
) -> list[dict[str, object]]:
    """Parse the documented statement contract, not a claimed Alpaca CSV format.

    Every order needs an explicit gross fee/rebate row, including zero. An
    empty activity endpoint is insufficient to construct this statement.
    """
    raw = pinned_bytes(path, pin, limit=1 << 20)
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != _FEE_COLUMNS or len(orders) > 500:
        raise ValueError("fee statement header or roster bound")
    result: dict[str, dict[str, object]] = {}
    for row in reader:
        if (
            len(result) >= 500 or None in row or any(value is None for value in row.values())
            or row["account_ref"] != account or row["session_date"] != day.isoformat()
            or row["currency"] != "USD"
        ):
            raise ValueError("fee statement scope or bound")
        identity = _text(row["venue_order_id"])
        if identity not in orders or identity in result:
            raise ValueError("fee statement unexpected or duplicate order")
        result[identity] = {
            "venue_order_id": identity,
            "fees_usd": format(_nonnegative_money(row["fees_usd"]), "f"),
            "rebates_usd": format(_nonnegative_money(row["rebates_usd"]), "f"),
        }
    if set(result) != orders:
        raise ValueError("fee statement missing explicit order fees")
    return [result[key] for key in sorted(result)]


def _ns_stamp(value: object, *, receipt: bool) -> datetime:
    if type(value) is not int or not 0 < value < 10**20:
        raise ValueError("market receipt nanosecond timestamp required")
    # Floor event time and ceil receipt time. Sub-microsecond future receipts
    # cannot be rounded backwards into an eligible valuation horizon.
    micros = (value + 999) // 1000 if receipt else value // 1000
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=micros)


def parse_market_receipts(
    path: Path, pin: str, *, source_id: str, day: date, tickers: set[str],
    collected_by: datetime | None = None,
) -> tuple[list[dict[str, object]], datetime]:
    """Normalize a separately captured, sealed Databento observation journal.

    The capture contract is documented in PAPER_EVIDENCE_AUTOMATION.md. Its
    record timestamps come from observation time, never reconstruction time.
    """
    pinned_bytes(path, pin)
    receipt, records = read_verified_paper_records(path)
    if receipt["sha256"] != pin or len(records) < 2 or len(records) > _MAX_ROWS + 2:
        raise ValueError("market receipt journal identity or bound")
    first, last = records[0], records[-1]
    raw_tickers = first.get("tickers")
    if (
        not isinstance(raw_tickers, list) or not 1 <= len(raw_tickers) <= 100
        or any(not isinstance(t, str) or not t for t in raw_tickers)
    ):
        raise ValueError("market source ticker roster")
    captured_tickers = set(raw_tickers)
    if (
        first.get("kind") != "market_source_start"
        or first.get("authority") != "PAPER_READ_ONLY"
        or first.get("source_id") != source_id
        or first.get("session_date") != day.isoformat()
        or first.get("dataset") != "XNAS.ITCH" or first.get("schema") != "mbp-1"
        or not tickers <= captured_tickers or len(raw_tickers) != len(captured_tickers)
        or last.get("kind") != "market_source_end"
        or last.get("authority") != "PAPER_READ_ONLY"
        or last.get("source_id") != source_id
    ):
        raise ValueError("market source capture identity or schema")
    opened = _stamp(first.get("ts_utc"))
    through = _stamp(last.get("observed_through_ts_utc"))
    completed = _stamp(last.get("ts_utc"))
    if (
        not opened <= through <= completed or opened.astimezone(MARKET_TZ).date() != day
        or (collected_by is not None and completed > collected_by)
    ):
        raise ValueError("market source capture chronology")
    normalized: list[dict[str, object]] = []
    previous_ns = 0
    for row in records[1:-1]:
        kind = row.get("kind")
        if kind not in ("market_quote", "market_gap", "market_withdrawal"):
            raise ValueError("unknown market receipt record")
        raw_received = row.get("recv_wall_ns")
        received = _ns_stamp(raw_received, receipt=True)
        if not isinstance(raw_received, int) or raw_received < previous_ns:
            raise ValueError("market receipt clock regressed")
        previous_ns = raw_received
        if not opened <= received <= through:
            raise ValueError("market receipt outside capture window")
        symbol = row.get("symbol")
        affected = sorted(captured_tickers) if symbol is None and kind == "market_gap" else [symbol]
        for ticker in affected:
            if not isinstance(ticker, str) or ticker not in captured_tickers:
                raise ValueError("market receipt symbol scope")
            event = received
            if row.get("ts_event_ns") is not None:
                raw_event = row["ts_event_ns"]
                event = _ns_stamp(raw_event, receipt=False)
                if type(raw_event) is not int or raw_event > raw_received:
                    raise ValueError("market event received before occurrence")
            elif kind == "market_quote":
                raise ValueError("market quote event clock missing")
            normalized.append({
                "quote_id": stable_hash(("raw-market-receipt-v1", pin, row["seq"], ticker)),
                "ticker": ticker, "kind": {
                    "market_quote": "QUOTE", "market_gap": "GAP", "market_withdrawal": "WITHDRAWAL",
                }[kind],
                "event_ts_utc": event.isoformat(), "received_ts_utc": received.isoformat(),
                "bid": row.get("bid") if kind == "market_quote" else None,
                "ask": row.get("ask") if kind == "market_quote" else None,
            })
            if len(normalized) > _MAX_ROWS:
                raise ValueError("expanded market quote roster bound")
    # Reuse the same causal, crossed-market and monotonicity checks as drafting.
    from .paper_cost_draft import _quote_index

    _quote_index(normalized, through=through)
    return normalized, through


@dataclass(frozen=True, slots=True)
class NormalizationReceipt:
    source_sha256: str
    fee_source_sha256: str
    quote_source_sha256: str
    fee_rows: int
    quote_rows: int
    authority: str = "UNSIGNED_RESEARCH_SOURCE"
    raw_semantics_verified: bool = True
    provider_authenticity_verified: bool = False
    authorizes_orders: bool = False


def _cost_source_material(
    admission: PaperOutcomeAdmission, *, outcome_draft: Path, outcome_draft_pin: str,
    cost_policy: Path, cost_policy_pin: str, fee_source: Path, fee_pin: str,
    quote_source: Path, quote_pin: str, collected: datetime,
    coverage_source: Path | None = None, coverage_pin: str | None = None,
) -> tuple[dict[str, object], NormalizationReceipt]:
    collected = _aware_utc(collected)
    outcome = verify_reviewed_outcomes(
        admission, draft_path=outcome_draft, draft_pin=outcome_draft_pin,
    )
    policy = _load_cost_policy(
        _bounded_bytes(cost_policy, 65536), cost_policy_pin, outcome.trust_sha256,
    )
    _, records = read_verified_paper_records(admission.journal_path)
    if not records or records[0].get("kind") != "session_start":
        raise ValueError("cost source session identity missing")
    day = date.fromisoformat(_text(records[0].get("session_date")))
    capture, view = replay_venue_artifact(
        admission.source_artifact_path, outcome.source_artifact_sha256,
        account=outcome.account_ref, day=day,
    )
    if capture.blockers or outcome.source_id != "alpaca-equity-paper":
        raise ValueError("cost source requires complete Alpaca paper archive")
    entry_orders = {label.venue_order_id for label in outcome.labels if label.venue_order_id}
    if entry_orders != {order.venue_id for order in view.orders if order.side == "buy"}:
        raise ValueError("cost source signed entry roster mismatch")
    all_fees = parse_fee_statement(
        fee_source, fee_pin, account=outcome.account_ref, day=day,
        orders={order.venue_id for order in view.orders},
    )
    tickers = {label.ticker for label in outcome.labels}
    quotes, through = parse_market_receipts(
        quote_source, quote_pin, source_id=policy.market_source_id, day=day, tickers=tickers,
        collected_by=collected,
    )
    if (
        outcome.reviewed_ts_utc is None or outcome.observed_through_ts_utc is None
        or not through <= collected <= admission.as_of or collected < outcome.reviewed_ts_utc
        or through > outcome.observed_through_ts_utc
        or policy.market_source_id == outcome.source_id
        or len({fee_pin, quote_pin, outcome.journal_sha256, outcome.export_sha256,
                outcome.source_artifact_sha256}) != 5
    ):
        raise ValueError("cost source provenance or chronology")
    fees = [row for row in all_fees if row["venue_order_id"] in entry_orders]
    if (coverage_source is None) != (coverage_pin is None):
        raise ValueError("coverage source and independent pin required together")
    coverage = None
    if coverage_source is not None and coverage_pin is not None:
        coverage = _unique_json(pinned_bytes(coverage_source, coverage_pin, limit=65536))
        _fields(coverage, {"session_date", "covered_from_ts_utc", "covered_through_ts_utc",
                           "expected_initial_routes", "journal_complete", "ingress_complete",
                           "no_feed_gaps"})
        if coverage["session_date"] != day.isoformat() or coverage_pin in {
            fee_pin, quote_pin, outcome.journal_sha256, outcome.export_sha256,
            outcome.source_artifact_sha256,
        }:
            raise ValueError("coverage source identity or session")
    data: dict[str, object] = {
        "schema": "scorpion.paper-cost-source.v3", "authority": "RESEARCH_ONLY",
        "account_ref": outcome.account_ref, "market_source_id": policy.market_source_id,
        "journal_sha256": outcome.journal_sha256, "outcome_export_sha256": outcome.export_sha256,
        "fee_source_sha256": fee_pin, "quote_source_sha256": quote_pin,
        "observed_through_ts_utc": through.isoformat(), "collected_ts_utc": collected.isoformat(),
        "complete_fee_export": True, "fees": fees, "quotes": quotes, "session_coverage": coverage,
        "normalization": {"fee_format": "scorpion.order-fees.csv.v1",
                          "quote_format": "scorpion.databento-receipt-journal.v1",
                          "coverage_source_sha256": coverage_pin},
    }
    raw = canonical_json(data).encode()
    return data, NormalizationReceipt(
        hashlib.sha256(raw).hexdigest(), fee_pin, quote_pin, len(fees), len(quotes),
    )


def prepare_cost_source(
    admission: PaperOutcomeAdmission, *, outcome_draft: Path, outcome_draft_pin: str,
    cost_policy: Path, cost_policy_pin: str, fee_source: Path, fee_pin: str,
    quote_source: Path, quote_pin: str, collected: datetime, output: Path,
    coverage_source: Path | None = None, coverage_pin: str | None = None,
) -> NormalizationReceipt:
    material, receipt = _cost_source_material(
        admission, outcome_draft=outcome_draft, outcome_draft_pin=outcome_draft_pin,
        cost_policy=cost_policy, cost_policy_pin=cost_policy_pin, fee_source=fee_source,
        fee_pin=fee_pin, quote_source=quote_source, quote_pin=quote_pin, collected=collected,
        coverage_source=coverage_source, coverage_pin=coverage_pin,
    )
    _private_write(output, canonical_json(material).encode())
    return receipt


def verify_cost_source_material(
    data: dict[str, Any], admission: PaperOutcomeAdmission, *, outcome_draft: Path,
    outcome_draft_pin: str, cost_policy: Path, cost_policy_pin: str,
    fee_source: Path, quote_source: Path,
    coverage_source: Path | None = None,
) -> None:
    normalization = data.get("normalization")
    if not isinstance(normalization, dict):
        raise ValueError("raw normalization identity missing")
    coverage_pin = normalization.get("coverage_source_sha256")
    if coverage_pin is not None:
        coverage_pin = _text(coverage_pin)
    expected, _ = _cost_source_material(
        admission, outcome_draft=outcome_draft, outcome_draft_pin=outcome_draft_pin,
        cost_policy=cost_policy, cost_policy_pin=cost_policy_pin, fee_source=fee_source,
        fee_pin=_text(data["fee_source_sha256"]), quote_source=quote_source,
        quote_pin=_text(data["quote_source_sha256"]), collected=_stamp(data["collected_ts_utc"]),
        coverage_source=coverage_source, coverage_pin=coverage_pin,
    )
    if canonical_json(expected) != canonical_json(data):
        raise ValueError("normalized cost source differs from raw evidence")


@dataclass(frozen=True, slots=True)
class RawAccountReceipt:
    source_artifact_sha256: str
    kind: str
    account_id: str
    session_date: date
    cutoff: datetime
    started_at: datetime
    completed_at: datetime
    requests: int
    authority: str = "PAPER_READ_ONLY"
    authorizes_orders: bool = False
    certifies_completeness: bool = False


def _aware_utc(stamp: datetime) -> datetime:
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("raw collector clock must be timezone aware")
    return stamp.astimezone(UTC)


def _scope(day: date, cutoff: datetime, started: datetime, completed: datetime, kind: str) -> None:
    hours = session_hours(day)
    if (
        hours is None or any(stamp.tzinfo is None or stamp.utcoffset() is None
                             for stamp in (cutoff, started, completed))
        or not cutoff <= started <= completed <= started + timedelta(seconds=120)
        or kind not in {"opening", "activities", "activity_revision"}
    ):
        raise ValueError("raw account capture phase or chronology")
    if kind == "activity_revision":
        if not hours[1] <= cutoff <= started <= completed <= hours[1] + timedelta(days=7):
            raise ValueError("raw account revision window exceeds seven days")
    elif (
        started.astimezone(MARKET_TZ).date() != day
        or completed.astimezone(MARKET_TZ).date() != day
        or (kind == "opening" and not cutoff == started <= completed < hours[0])
        or (kind == "activities" and cutoff < hours[1])
    ):
        raise ValueError("raw account capture phase or chronology")


def _opening(get: Callable[[str], Any], account: str, day: date, cutoff: datetime) -> VenuePass:
    view = _read_pass(get, account, day, cutoff)
    if view.orders or view.positions or view.fills or view.blocked:
        raise ValueError("opening account requires flat unused unblocked scope")
    return view


def _activities(
    get: Callable[[str], Any], account: str, day: date, cutoff: datetime,
) -> tuple[dict[str, Any], ...]:
    # Native activity rows commonly omit account_id. Bind each complete pass
    # to an explicit account response before accepting any activity bytes.
    identity = get("/v2/account")
    if (
        not isinstance(identity, dict) or identity.get("id") != account
        or identity.get("currency") != "USD"
    ):
        raise ValueError("account activity collector identity mismatch")
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=MARKET_TZ)
    params: dict[str, str | int] = {
        "after": (midnight-timedelta(microseconds=1)).astimezone(UTC).isoformat(),
        "until": cutoff.isoformat(), "direction": "asc", "page_size": 100,
    }
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _ in range(20):
        page = get(_query("/v2/account/activities", params))
        if not isinstance(page, list) or len(page) > 100:
            raise ValueError("account activity page bound")
        for row in page:
            if not isinstance(row, dict) or row.get("account_id") not in (None, account):
                raise ValueError("account activity scope")
            identity = _text(row.get("id"))
            if identity in seen:
                raise ValueError("duplicate account activity")
            seen.add(identity)
            result.append(row)
        if len(page) < 100:
            return tuple(result)
        params["page_token"] = _text(result[-1]["id"])
    raise ValueError("account activity pagination exhausted")


def _capture[T](
    *, account: str, day: date, cutoff: datetime, kind: str, output: Path,
    reader: Callable[[Callable[[str], Any]], T], transport: Transport,
    clock: Callable[[], datetime],
) -> RawAccountReceipt:
    started = _aware_utc(clock())
    _scope(day, cutoff, started, started, kind)
    key = os.environ.get("SCORPION_ALPACA_PAPER_KEY", "").strip()
    secret = os.environ.get("SCORPION_ALPACA_PAPER_SECRET", "").strip()
    if not key or not secret or output.exists():
        raise ValueError("raw collector credentials missing or output already exists")
    responses: list[dict[str, object]] = []
    total = 0
    before = time.monotonic()

    def get(path: str) -> Any:
        nonlocal total
        if time.monotonic() - before > 120 or len(responses) >= 48:
            raise ValueError("raw account collector time or response bound")
        request = urllib.request.Request(ORIGIN + path, method="GET", headers={
            "APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json",
        })
        status, raw = transport(request, 3.0)
        total += len(raw)
        if status != 200 or total > 16 * 1024 * 1024:
            raise ValueError("raw account GET failed or byte bound")
        responses.append({"path": path, "sha256": hashlib.sha256(raw).hexdigest(),
                          "body_b64": base64.b64encode(raw).decode("ascii")})
        return _json(raw)

    first, second = reader(get), reader(get)
    completed = _aware_utc(clock())
    _scope(day, cutoff, started, completed, kind)
    if first != second or time.monotonic() - before > 120:
        raise ValueError("raw account double read conflict")
    raw = canonical_json({
        "schema": "scorpion.alpaca-paper-account-source.v1", "authority": "PAPER_READ_ONLY",
        "kind": kind, "account_id": account, "session_date": day, "cutoff": cutoff,
        "started_at": started, "completed_at": completed, "responses": responses,
    }).encode()
    _private_write(output, raw)
    return RawAccountReceipt(hashlib.sha256(raw).hexdigest(), kind, account, day, cutoff,
                             started, completed, len(responses))


def collect_opening_artifact(
    *, account_id: str, session_date: date, output: Path, transport: Transport = _send,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RawAccountReceipt:
    account = _uuid(account_id)
    cutoff = _aware_utc(clock())
    # One captured start clock is shared with the opening reader.
    first_clock = True

    def scoped_clock() -> datetime:
        nonlocal first_clock
        if first_clock:
            first_clock = False
            return cutoff
        return clock()

    return _capture(account=account, day=session_date, cutoff=cutoff, kind="opening", output=output,
                    reader=lambda get: _opening(get, account, session_date, cutoff),
                    transport=transport, clock=scoped_clock)


def collect_account_activity_artifact(
    *, account_id: str, session_date: date, cutoff: datetime, output: Path,
    transport: Transport = _send, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RawAccountReceipt:
    account = _uuid(account_id)
    cutoff = _aware_utc(cutoff)
    return _capture(account=account, day=session_date, cutoff=cutoff, kind="activities",
                    output=output, reader=lambda get: _activities(get, account, session_date, cutoff),
                    transport=transport, clock=clock)


def collect_activity_revision_artifact(
    *, account_id: str, session_date: date, cutoff: datetime, output: Path,
    transport: Transport = _send, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RawAccountReceipt:
    """Recapture the entire creation-time window, including later fee postings.

    The later window is bounded to seven days and retains all activity types.
    This observes revisions; it cannot establish that future corrections cease.
    """
    account = _uuid(account_id)
    cutoff = _aware_utc(cutoff)
    return _capture(account=account, day=session_date, cutoff=cutoff, kind="activity_revision",
                    output=output, reader=lambda get: _activities(get, account, session_date, cutoff),
                    transport=transport, clock=clock)


def _replay[T](
    path: Path, pin: str, *, account: str, day: date, kind: str,
    reader: Callable[[Callable[[str], Any], datetime], T],
) -> tuple[RawAccountReceipt, T]:
    data = _unique_json(pinned_bytes(path, pin))
    _fields(data, {"schema", "authority", "kind", "account_id", "session_date", "cutoff",
                   "started_at", "completed_at", "responses"})
    if (
        data["schema"] != "scorpion.alpaca-paper-account-source.v1"
        or data["authority"] != "PAPER_READ_ONLY" or data["kind"] != kind
        or data["account_id"] != account or data["session_date"] != day.isoformat()
    ):
        raise ValueError("raw account archive identity")
    cutoff, started, completed = (_time(data[k]) for k in ("cutoff", "started_at", "completed_at"))
    _scope(day, cutoff, started, completed, kind)
    rows = data["responses"]
    if not isinstance(rows, list) or len(rows) > 48:
        raise ValueError("raw account response bound")
    cursor = total = 0

    def get(path: str) -> Any:
        nonlocal cursor, total
        if cursor >= len(rows) or not isinstance(rows[cursor], dict):
            raise ValueError("raw account response missing")
        row = rows[cursor]
        cursor += 1
        _fields(row, {"path", "sha256", "body_b64"})
        if row["path"] != path or not isinstance(row["body_b64"], str):
            raise ValueError("raw account request sequence")
        body = base64.b64decode(row["body_b64"], validate=True)
        total += len(body)
        if total > 16 * 1024 * 1024 or hashlib.sha256(body).hexdigest() != row["sha256"]:
            raise ValueError("raw account response hash or bound")
        return _json(body)

    first, second = reader(get, cutoff), reader(get, cutoff)
    if first != second or cursor != len(rows):
        raise ValueError("raw account archive conflict or extra responses")
    return RawAccountReceipt(pin, kind, account, day, cutoff, started, completed, cursor), first


def replay_opening_artifact(
    path: Path, pin: str, *, account: str, day: date,
) -> tuple[RawAccountReceipt, VenuePass]:
    data = _unique_json(pinned_bytes(path, pin))
    if data.get("schema") == "scorpion.alpaca-paper-opening-source.v1":
        receipt, view = replay_venue_artifact(path, pin, account=account, day=day, opening=True)
        return RawAccountReceipt(
            pin, "opening", account, day, receipt.started_at, receipt.started_at,
            receipt.completed_at, receipt.requests,
        ), view
    return _replay(path, pin, account=account, day=day, kind="opening",
                   reader=lambda get, cutoff: _opening(get, account, day, cutoff))


def replay_account_activity_artifact(
    path: Path, pin: str, *, account: str, day: date,
) -> tuple[RawAccountReceipt, tuple[dict[str, Any], ...]]:
    return _replay(path, pin, account=account, day=day, kind="activities",
                   reader=lambda get, cutoff: _activities(get, account, day, cutoff))


def replay_activity_revision_artifact(
    path: Path, pin: str, *, account: str, day: date,
) -> tuple[RawAccountReceipt, tuple[dict[str, Any], ...]]:
    return _replay(path, pin, account=account, day=day, kind="activity_revision",
                   reader=lambda get, cutoff: _activities(get, account, day, cutoff))


def validate_account_activity(
    rows: tuple[dict[str, Any], ...], *, account: str, day: date, cutoff: datetime,
    fills: tuple[ObservedFill, ...], fees: list[dict[str, object]],
) -> None:
    """Exact full-fill roster and net fee conservation; reject any other movement."""
    observed: list[ObservedFill] = []
    fee_net = Decimal(0)
    explicit_by_order = {
        str(row["venue_order_id"]): _nonnegative_money(row["rebates_usd"])
        - _nonnegative_money(row["fees_usd"]) for row in fees
    }
    allocated: dict[str, Decimal] = {}
    unallocated = False
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=MARKET_TZ)
    for row in rows:
        if row.get("activity_type") == "FILL":
            fill = _fill(row, account)
            if not midnight <= fill.when <= cutoff:
                raise ValueError("account fill outside session cutoff")
            observed.append(fill)
        elif row.get("activity_type") == "FEE":
            if row.get("currency") not in (None, "USD"):
                raise ValueError("account fee currency unsupported")
            when = _text(row.get("date"))
            # Nontrade activities can expose a calendar date, not a timestamp.
            if when != day.isoformat():
                stamp = _stamp(when)
                if not midnight <= stamp <= cutoff:
                    raise ValueError("account fee outside session cutoff")
            amount = _text(row.get("net_amount"))
            sign = -1 if amount.startswith("-") else 1
            amount_value = sign * paper_money(amount[1:] if sign < 0 else amount)
            fee_net += amount_value
            order_id = row.get("order_id")
            if order_id is None:
                unallocated = True
            else:
                order_id = _text(order_id)
                if order_id not in explicit_by_order:
                    raise ValueError("raw account fee has unknown order identity")
                allocated[order_id] = allocated.get(order_id, Decimal(0)) + amount_value
        else:
            raise ValueError("unsupported nontrade cash or position activity")
    if sorted(observed, key=lambda f: f.identity) != sorted(fills, key=lambda f: f.identity):
        raise ValueError("full account activity fill roster mismatch")
    explicit_net = sum((_nonnegative_money(row["rebates_usd"])
                        - _nonnegative_money(row["fees_usd"]) for row in fees), Decimal(0))
    if fee_net != explicit_net:
        raise ValueError("raw account fees disagree with explicit statement")
    if not unallocated and any(allocated.get(key, Decimal(0)) != amount
                               for key, amount in explicit_by_order.items()):
        raise ValueError("raw account order fees disagree with explicit allocation")


@dataclass(frozen=True, slots=True)
class MarketCaptureReceipt:
    source_artifact_sha256: str
    source_id: str
    session_date: date
    normalized_quote_rows: int
    observed_through_ts_utc: datetime
    authority: str = "PAPER_READ_ONLY"
    provider_authenticity_verified: bool = False
    authorizes_orders: bool = False


async def collect_market_receipts(
    *, source_id: str, session_date: date, tickers: tuple[str, ...], output: Path,
) -> MarketCaptureReceipt:
    """Explicit separate pre-open Databento capture with original receipt clocks.

    Captures privately then publishes complete bytes and receipt. An interrupted
    capture cannot leave a final artifact that looks sealed. There is no
    historical substitution or venue-worker credential access.
    """
    from .session_service import journal_receipt_path

    started = datetime.now(UTC)
    hours = session_hours(session_date)
    if (
        hours is None or not source_id.strip() or source_id == "alpaca-equity-paper"
        or started.astimezone(MARKET_TZ).date() != session_date or started > hours[0]
        or not tickers or len(tickers) > 100 or len(set(tickers)) != len(tickers)
        or any(not ticker.isascii() or not ticker.isupper() or not ticker.isalpha()
               or len(ticker) > 10 for ticker in tickers)
        or output.exists() or journal_receipt_path(output).exists()
    ):
        raise ValueError("independent market capture scope, start time or output")
    with tempfile.TemporaryDirectory(prefix=".paper-market-", dir=output.parent) as directory:
        temporary = Path(directory) / "observations.jsonl"
        await _collect_market_into(source_id, session_date, tickers, started, hours[1], temporary)
        raw = _bounded_bytes(temporary, _MAX_BYTES)
        pin = hashlib.sha256(raw).hexdigest()
        rows, through = parse_market_receipts(temporary, pin, source_id=source_id,
                                              day=session_date, tickers=set(tickers))
        seal = _bounded_bytes(journal_receipt_path(temporary), 65536)
        _private_write(output, raw)
        _private_write(journal_receipt_path(output), seal)
    return MarketCaptureReceipt(pin, source_id, session_date, len(rows), through)


async def _collect_market_into(
    source_id: str, day: date, tickers: tuple[str, ...], started: datetime,
    until: datetime, output: Path,
) -> None:
    import asyncio
    from contextlib import suppress

    from .databento_feed import DatabentoFeed, DatabentoLiveClient
    from .fastpath import QuoteCache
    from .session_service import Journal

    journal = Journal(output)
    count = 0
    task: asyncio.Task[None] | None = None
    try:
        journal.submit({
            "kind": "market_source_start", "authority": "PAPER_READ_ONLY", "source_id": source_id,
            "session_date": day.isoformat(), "dataset": "XNAS.ITCH", "schema": "mbp-1",
            "tickers": list(tickers), "ts_utc": started.isoformat(),
        })

        def observe(row: dict[str, object]) -> None:
            nonlocal count
            count += 1
            if count > _MAX_ROWS:
                raise ValueError("independent market capture record bound")
            journal.submit(row)

        feed = DatabentoFeed(DatabentoLiveClient(), QuoteCache(), tickers, on_observation=observe)
        task = asyncio.create_task(feed.run())
        timeout = max(0.0, (until-datetime.now(UTC)).total_seconds())
        done, _ = await asyncio.wait({task}, timeout=timeout)
        if done:
            await task
            raise ValueError("independent market capture ended before closing boundary")
        observed_through = datetime.now(UTC)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        completed = datetime.now(UTC)
        journal.submit({
            "kind": "market_source_end", "authority": "PAPER_READ_ONLY", "source_id": source_id,
            "observed_through_ts_utc": observed_through.isoformat(), "ts_utc": completed.isoformat(),
        })
    finally:
        try:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        finally:
            journal.close()
