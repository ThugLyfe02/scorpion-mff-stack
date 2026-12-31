"""Read-only OPRA CMBP-1 capture using the official optional Databento Live client.

Only explicitly named raw OCC symbols are subscribed. No replay, order book guesses,
broker connections or automatic changes to subscription scope. Vendor event/receipt
nanoseconds and local receipt are distinct. Session failures become evidence.
"""

from __future__ import annotations

import importlib
import os
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..opra_bridge import contract_key_from_occ_symbol
from .ledger import Event, IntegrityError, Lake, digest, utc
from .runtime_feed import canonical_contract

UNDEF_PRICE = (1 << 63) - 1
UNDEF_TIMESTAMP = (1 << 64) - 1
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _ns_time(ns: int) -> datetime:
    if type(ns) is not int or not 0 < ns < UNDEF_TIMESTAMP:
        raise ValueError("invalid provider timestamp")
    return EPOCH + timedelta(microseconds=ns // 1000)


@dataclass(frozen=True, slots=True)
class QuoteFeedPolicy:
    source: str
    raw_symbols: tuple[str, ...]
    entitled: bool
    max_age_seconds: int = 15

    def contracts(self) -> dict[str, str]:
        if (
            self.entitled is not True
            or not self.source.strip()
            or not 1 <= len(self.raw_symbols) <= 1000
            or not 1 <= self.max_age_seconds <= 3600
        ):
            raise ValueError("explicit data entitlement and bounded raw-symbol scope required")
        result = {s: canonical_contract(contract_key_from_occ_symbol(s)) for s in self.raw_symbols}
        if len(result) != len(self.raw_symbols) or len(set(result.values())) != len(result):
            raise ValueError("duplicate provider symbols or canonical contracts")
        return result


class LiveQuoteRecorder:
    """Pure SDK record adapter, injectable in tests without provider credentials."""

    def __init__(self, lake: Lake, policy: QuoteFeedPolicy):
        self.lake, self.policy = lake, policy
        self.allowed = policy.contracts()
        self.identities: dict[int, str] = {}
        self.session = uuid.uuid4().hex
        self.audit_counter = 0

    def audit(self, action: str, *, now: datetime | None = None, count: int = 0) -> None:
        self.audit_counter += 1
        stamp = utc(now or datetime.now(UTC))
        kind = (
            "INCIDENT" if action not in {"START", "STOP", "HEARTBEAT"} else "OBSERVATION_CHECKPOINT"
        )
        event = Event(
            kind,
            f"quote-session:{self.policy.source}",
            f"{self.session}:{self.audit_counter}",
            self.policy.source,
            stamp,
            stamp,
            "OBSERVED",
            {
                "action": action,
                "session": self.session,
                "quote_count": count,
                "subscription_hash": digest(self.allowed),
                "execution_authority": False,
            },
        )
        # actual append time inside the transaction; do not backdate it
        self.lake.append([event], now=now)

    def map_symbol(self, instrument_id: int, raw_symbol: str) -> None:
        if type(instrument_id) is not int or instrument_id <= 0:
            raise IntegrityError("invalid provider instrument ID")
        try:
            contract = canonical_contract(contract_key_from_occ_symbol(raw_symbol))
        except ValueError as exc:
            raise IntegrityError("unsupported provider symbol mapping") from exc
        if contract not in self.allowed.values():
            raise IntegrityError("mapping outside explicit subscription")
        if instrument_id in self.identities and self.identities[instrument_id] != contract:
            raise IntegrityError("instrument ID remapped within session")
        self.identities[instrument_id] = contract

    def _append(
        self,
        kind: str,
        subject: str,
        identity: str,
        occurred: str,
        payload: dict[str, Any],
        now: datetime | None,
    ) -> bool:
        # Retry exact duplicates without moving original receipt/availability.
        with self.lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            stamp = utc(now or datetime.now(UTC))
            prior = db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id=?",
                (self.policy.source, identity),
            ).fetchone()
            available = str(prior["available"]) if prior else stamp
            event = Event(
                kind, self.policy.source, identity, subject, occurred, available, "OBSERVED", payload
            )
            Lake._insert(db, event.body(), stamp)
            db.commit()
            return prior is None

    def record(self, record: Any, *, now: datetime | None = None) -> str:
        """Convert actual CMBP-1 fields. Invalid/unmapped/late quotes are negative data."""
        receipt = now or datetime.now(UTC)
        if receipt.tzinfo is None:
            raise ValueError("local receipt must be timezone-aware")
        stamp = utc(receipt)
        iid = int(record.instrument_id)
        subject = self.identities.get(iid)
        if subject is None:
            raise IntegrityError("unmapped market data record; pause rather than guess")
        # Provider identity based on native ns and raw fields, never local receipt time.
        fields: dict[str, Any] = {
            "instrument_id": iid,
            "publisher_id": int(record.publisher_id),
            "ts_event_ns": int(record.ts_event),
            "ts_recv_ns": int(record.ts_recv),
            "action": str(record.action),
            "side": str(record.side),
            "bid_fixed9": int(record.bid_px_00),
            "ask_fixed9": int(record.ask_px_00),
            "bid_depth": int(record.bid_sz_00),
            "ask_depth": int(record.ask_sz_00),
            "trade_price_fixed9": int(record.price),
            "trade_size": int(record.size),
            "flags": int(record.flags),
        }
        identity = digest([subject, fields])
        with self.lake.connection() as db:
            prior = db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id=?",
                (self.policy.source, identity),
            ).fetchone()
            if prior:
                verified = Lake._record(prior)
                verified.verify(verified.previous)
                if verified.body["payload"]["provider_fields"] != fields:
                    raise IntegrityError("conflicting provider record")
                return "DUPLICATE"
        reason = None
        occurred = stamp
        try:
            event_time = _ns_time(fields["ts_event_ns"])
            vendor_time = _ns_time(fields["ts_recv_ns"])
            occurred = utc(event_time)
            if not event_time <= vendor_time <= receipt:
                reason = "PROVIDER_CLOCK_INVERSION"
            elif receipt - event_time > timedelta(seconds=self.policy.max_age_seconds):
                reason = "STALE_PROVIDER_QUOTE"
        except (ValueError, OverflowError):
            reason = "INVALID_PROVIDER_TIMESTAMP"
        bid, ask = fields["bid_fixed9"], fields["ask_fixed9"]
        if reason is None and (
            not 0 < bid <= ask < UNDEF_PRICE
            or not 0 <= fields["bid_depth"] < (1 << 32)
            or not 0 <= fields["ask_depth"] < (1 << 32)
            # Reject replay snapshots and bad timestamp/book flags.
            or fields["flags"] & 44
        ):
            reason = "INVALID_OR_UNCERTAIN_TOP_OF_BOOK"
        if reason:
            # Keep the native timestamp and data-quality reason. Do not fabricate
            # usable quotes or rely on an invalid occurred field for availability.
            self._append(
                "REJECTION",
                subject,
                identity,
                min(occurred, stamp),
                {"reason": reason, "provider_fields": fields},
                now,
            )
            return "REJECTED"
        payload = {
            "bid": bid / 1e9,
            "ask": ask / 1e9,
            "bid_depth": fields["bid_depth"],
            "ask_depth": fields["ask_depth"],
            "provider_fields": fields,
            "dataset": "OPRA.PILLAR",
            "schema": "cmbp-1",
        }
        return (
            "QUOTE"
            if self._append("QUOTE", subject, identity, occurred, payload, now)
            else "DUPLICATE"
        )


def consume_records(
    recorder: LiveQuoteRecorder,
    records: Iterable[Any],
    *,
    mapping_type: type[Any],
    quote_type: type[Any],
    error_type: type[Any],
    system_type: type[Any],
    stop_file: Path,
    max_records: int = 0,
) -> dict[str, int]:
    if max_records < 0:
        raise ValueError("invalid record budget")
    counts = {"quotes": 0, "rejected": 0, "duplicates": 0, "mapping": 0}
    recorder.audit("START")
    last_pulse = time.monotonic() - 30

    def pulse() -> None:
        nonlocal last_pulse
        if time.monotonic() - last_pulse >= 30:
            recorder.audit("HEARTBEAT", count=counts["quotes"])
            last_pulse = time.monotonic()

    try:
        for frame in records:
            if stop_file.exists():
                break
            if isinstance(frame, error_type):
                # Do not log provider error text: could contain account details.
                raise IntegrityError("provider error; operator intervention required")
            if isinstance(frame, system_type):
                # Heartbeat and subscription acknowledgement are expected.
                # Other messages can indicate uncertain coverage.
                if int(frame.code) not in {0, 1}:
                    raise IntegrityError("provider system warning; coverage uncertain")
                if int(frame.code) == 0:
                    pulse()
                continue
            if isinstance(frame, mapping_type):
                recorder.map_symbol(int(frame.instrument_id), str(frame.stype_in_symbol))
                counts["mapping"] += 1
                continue
            if not isinstance(frame, quote_type):
                raise IntegrityError("unexpected record type for pinned schema")
            result = recorder.record(frame)
            pulse()
            counts[
                {"QUOTE": "quotes", "REJECTED": "rejected", "DUPLICATE": "duplicates"}[result]
            ] += 1
            if (
                max_records
                and sum(counts[key] for key in ("quotes", "rejected", "duplicates")) >= max_records
            ):
                break
        else:
            if not stop_file.exists():
                raise IntegrityError("provider stream ended without explicit stop")
    except Exception:
        recorder.audit("FEED_INTERRUPTED", count=counts["quotes"])
        raise
    recorder.audit("STOP", count=counts["quotes"])
    return counts


def run_databento(
    lake: Lake,
    policy: QuoteFeedPolicy,
    *,
    stop_file: Path,
    max_records: int = 0,
) -> dict[str, int]:
    """Actual authenticated SDK adapter; never contact provider without explicit opt-in."""
    policy.contracts()
    if stop_file.exists():
        return {"quotes": 0, "rejected": 0, "duplicates": 0, "mapping": 0}
    key = os.environ.get("DATABENTO_API_KEY", "")
    if not key.strip():
        raise ValueError("DATABENTO_API_KEY must be injected by operator secret store")
    db: Any = importlib.import_module("databento")
    client = db.Live(key=key, heartbeat_interval_s=10, reconnect_policy="none")
    try:
        client.subscribe(
            dataset="OPRA.PILLAR",
            schema="cmbp-1",
            symbols=list(policy.raw_symbols),
            stype_in="raw_symbol",
        )
        return consume_records(
            LiveQuoteRecorder(lake, policy),
            client,
            mapping_type=db.SymbolMappingMsg,
            quote_type=db.CMBP1Msg,
            error_type=db.ErrorMsg,
            system_type=db.SystemMsg,
            stop_file=stop_file,
            max_records=max_records,
        )
    finally:
        client.stop()
