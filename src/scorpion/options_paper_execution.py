"""One-shot operator-signed options PAPER dispatch, separate from the equity worker.

No scheduler, strategy selection, live endpoint, automatic retry, or signing key.
An uncertain mutation remains reserved until independent broker reconciliation.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from .config import MARKET_TZ
from .fail_safe_control import NoTradeSafetyLatch
from .options_king_campaign import paper_account_admitted
from .options_paper_history import HistoryApproval, zero_fill_history
from .options_paper_ledger import Observation, OptionPaperLedger, validate_symbol
from .options_paper_probe import (
    ORIGIN,
    OptionsPaperProbe,
    PaperProbeError,
    Transport,
    _money,
    _send,
    decode_order,
)
from .paper_storage_safety import require_paper_storage_runtime
from .provenance import canonical_json, stable_hash
from .session_calendar import session_hours

if TYPE_CHECKING:
    from .screenshot_dispatch_gate import FreshProof, ScreenshotDispatchGate

OPTIONS_EXECUTION_COMPONENT = "options-king-paper-exec"
_BUYS = frozenset({"ENTRY", "DIP", "REENTRY"})
_OPEN = frozenset({"WORKING", "PARTIAL"})


@dataclass(frozen=True, slots=True)
class DispatchPermit:
    account: str
    client_id: str
    operation: str
    book_sha256: str
    safety_sha256: str
    issued_at: datetime
    expires_at: datetime
    signature: bytes

    def payload(self) -> dict[str, object]:
        return {
            "schema": "scorpion.options-paper-dispatch.v1",
            "authority": "PAPER_ONLY",
            "origin": ORIGIN,
            "account": self.account,
            "client_id": self.client_id,
            "operation": self.operation,
            "book_sha256": self.book_sha256,
            "safety_sha256": self.safety_sha256,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }

    def verify(self, key: bytes, now: datetime) -> str:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        if (
            len(key) != 32 or len(self.signature) != 64
            or self.operation not in ("SUBMIT", "CANCEL")
            or not re.fullmatch(r"ok-[a-f0-9]{40}", self.client_id)
            or any(not re.fullmatch(r"[a-f0-9]{64}", x)
                   for x in (self.book_sha256, self.safety_sha256))
            or any(x.utcoffset() is None for x in (now, self.issued_at, self.expires_at))
            or not self.issued_at <= now < self.expires_at
            or not timedelta(0) < self.expires_at - self.issued_at <= timedelta(seconds=30)
        ):
            raise PaperProbeError("invalid or expired dispatch permit")
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(
                self.signature, canonical_json(self.payload()).encode(),
            )
        except (InvalidSignature, ValueError):
            raise PaperProbeError("dispatch signature refused") from None
        return stable_hash(self.payload())


def _integer(value: object) -> int:
    money = _money(value, allow_zero=True)
    if money != money.to_integral_value() or money > 10**12:
        raise PaperProbeError("invalid whole position quantity")
    return int(money)


def _match(row: dict[str, object], order: Observation) -> bool:
    return (
        row["intent_id"], row["broker_id"], row["symbol"],
        "buy" if row["action"] in _BUYS else "sell",
        row["qty"], row["limit_cents"], row["filled"], row["state"],
    ) == (
        order.client_id, order.broker_id, order.symbol, order.side,
        order.quantity, order.limit_cents, order.filled, order.state,
    )


class OptionsPaperExecution:
    """Dedicated account only; supply an independently pinned reviewer public key."""

    def __init__(
        self, ledger: OptionPaperLedger, reviewer_key: bytes, *,
        latch: NoTradeSafetyLatch, transport: Transport = _send,
        screenshot_gate: ScreenshotDispatchGate | None = None,
    ) -> None:
        if len(reviewer_key) != 32:
            raise PaperProbeError("reviewer public key required")
        if transport is _send:
            require_paper_storage_runtime()
        self.ledger = ledger
        self._reviewer_key = reviewer_key
        self._latch = latch
        self._probe = OptionsPaperProbe(ledger.account, transport=transport)
        self._transport = transport
        self._screenshot_gate = screenshot_gate

    def _require_latch(self, expected: str) -> None:
        state = self._latch.state(OPTIONS_EXECUTION_COMPONENT)
        if (not state.execution_allowed or stable_hash(state) != expected
                or not self._latch.verify_integrity(OPTIONS_EXECUTION_COMPONENT).valid):
            raise PaperProbeError("options safety latch closed or unverified")

    def _account(self) -> Decimal:
        data, _ = self._probe._get("/v2/account")
        if (not paper_account_admitted(data, self.ledger.account)
                or data.get("trade_suspended_by_user") is not False):
            raise PaperProbeError("account unavailable or suspended")
        return _money(data.get("options_buying_power"), allow_zero=True)

    def _read_book(
        self, rows: tuple[dict[str, object], ...],
    ) -> Decimal:
        """Reconcile the complete bounded campaign-account history and inventory."""
        buying_power = self._account()
        by_id = {str(row["intent_id"]): row for row in rows}
        if any(row["state"] == "UNKNOWN" for row in rows):
            raise PaperProbeError("unknown order blocks further dispatch")
        seen_open: set[str] = set()
        legacy: list[object] = []
        for path, open_only in (
            ("/v2/orders?status=all&limit=500&nested=false", False),
            ("/v2/orders?status=open&limit=500&nested=false", True),
        ):
            data, digest = self._probe._read(path)
            if not isinstance(data, list) or len(data) >= 500:
                raise PaperProbeError("order roster incomplete")
            seen: set[str] = set()
            for item in data:
                if not isinstance(item, dict) or not isinstance(item.get("client_order_id"), str):
                    raise PaperProbeError("malformed order roster")
                identity: str = item["client_order_id"]
                row = by_id.get(identity)
                if row is None and not open_only:
                    legacy.append(item)
                    continue
                if row is None or identity in seen:
                    raise PaperProbeError("foreign or duplicate order")
                order = decode_order(self.ledger.account, identity, item, digest)
                if not _match(row, order) or (open_only and order.state not in _OPEN):
                    raise PaperProbeError("order roster differs from ledger")
                seen.add(identity)
            if open_only:
                seen_open = seen
            elif seen != {str(row["intent_id"]) for row in rows if row["broker_id"] is not None}:
                raise PaperProbeError("complete campaign-order roster mismatch")
        if zero_fill_history(legacy) != self.ledger.history_pin():
            raise PaperProbeError("prior opening history changed or not admitted")
        if seen_open != {str(row["intent_id"]) for row in rows if row["state"] in _OPEN}:
            raise PaperProbeError("working order roster incomplete")
        expected: dict[str, int] = {}
        for row in rows:
            symbol = str(row["symbol"])
            quantity = int(str(row["filled"]))
            expected[symbol] = expected.get(symbol, 0) + (
                quantity if row["action"] in _BUYS else -quantity
            )
        if any(qty < 0 for qty in expected.values()):
            raise PaperProbeError("negative ledger inventory")
        raw, _ = self._probe._read("/v2/positions")
        if not isinstance(raw, list) or len(raw) >= 500:
            raise PaperProbeError("position roster incomplete")
        actual: dict[str, int] = {}
        for item in raw:
            if (not isinstance(item, dict) or item.get("asset_class") != "us_option"
                    or item.get("side") != "long" or not isinstance(item.get("symbol"), str)):
                raise PaperProbeError("foreign or unsupported position")
            symbol = validate_symbol(item["symbol"])
            qty = _integer(item.get("qty"))
            if symbol in actual or not qty:
                raise PaperProbeError("duplicate or empty position")
            actual[symbol] = qty
        if actual != {symbol: qty for symbol, qty in expected.items() if qty}:
            raise PaperProbeError("position roster differs from ledger")
        return buying_power

    def admit_opening_history(self, approval: HistoryApproval) -> None:
        """Independently signed, terminal zero-fill legacy baseline; no broker mutation."""
        approval.verify(self._reviewer_key, datetime.now(UTC))
        if approval.account != self.ledger.account:
            raise PaperProbeError("history approval account mismatch")
        expected = (approval.history_sha256, approval.count)
        for _ in range(2):
            self._account()
            rows, _ = self._probe._read("/v2/orders?status=all&limit=500&nested=false")
            if zero_fill_history(rows) != expected:
                raise PaperProbeError("signed history does not match provider")
            for path in ("/v2/orders?status=open&limit=500&nested=false", "/v2/positions"):
                value, _ = self._probe._read(path)
                if value != []:
                    raise PaperProbeError("account not opening-flat")
        self.ledger.pin_opening_history(*expected)

    def _clock(self, now: datetime, *, buy: bool) -> None:
        raw, _ = self._probe._get("/v2/clock")
        value = raw.get("timestamp")
        if not isinstance(value, str):
            raise PaperProbeError("broker timestamp missing")
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        hours = session_hours(now.astimezone(MARKET_TZ).date())
        if (
            raw.get("is_open") is not True or stamp.utcoffset() is None
            or abs(stamp - now) > timedelta(seconds=5) or hours is None
            or not hours[0] <= now < hours[1]
            or (buy and now >= hours[1] - timedelta(minutes=5))
        ):
            raise PaperProbeError("market clock or entry cutoff refused")

    def _mutate(self, method: str, path: str, payload: dict[str, object] | None) -> None:
        # Paths and methods are derived only from a durably claimed ledger operation.
        request = urllib.request.Request(
            ORIGIN + path, method=method,
            data=None if payload is None else json.dumps(payload, allow_nan=False).encode(),
            headers={"APCA-API-KEY-ID": self._probe._key,
                     "APCA-API-SECRET-KEY": self._probe._secret,
                     "Content-Type": "application/json"},
        )
        status, _ = self._transport(request, 3.0)
        if status not in ((200, 201) if method == "POST" else (200, 204)):
            raise PaperProbeError("mutation outcome uncertain; reconcile independently")

    def dispatch(self, permit: DispatchPermit) -> None:
        """One authorized mutation; even HTTP success leaves UNKNOWN until GET evidence.

        Operator must verify source, quote, exclusivity, policy and safety authorization
        before signing. No code path in this class generates such authorization.
        """
        now = datetime.now(UTC)
        permit_hash = permit.verify(self._reviewer_key, now)
        self._require_latch(permit.safety_sha256)
        rows, commitment = self.ledger.execution_view()
        if permit.account != self.ledger.account or permit.book_sha256 != commitment:
            raise PaperProbeError("permit scope or ledger commitment mismatch")
        row = next((r for r in rows if r["intent_id"] == permit.client_id), None)
        if row is None:
            raise PaperProbeError("unknown dispatch order")
        submit = permit.operation == "SUBMIT"
        tagged = submit and "screenshot_binding" in row
        if tagged and self._screenshot_gate is None:
            raise PaperProbeError("screenshot final gate is required")
        buy = row["action"] in _BUYS
        if row["state"] not in (("REVIEWED",) if submit else _OPEN):
            raise PaperProbeError("dispatch state refused")
        symbol = validate_symbol(str(row["symbol"]))
        if submit:
            self._probe.contract(symbol, now.astimezone(MARKET_TZ).date())
        start = time.monotonic()
        first = self._read_book(rows)
        second = self._read_book(rows)
        if first != second or time.monotonic() - start > 15:
            raise PaperProbeError("account changed or reconciliation expired")
        cost = Decimal(int(str(row["qty"]))) * (
            Decimal(int(str(row["limit_cents"]))) * 100 + Decimal(int(str(row["fee_cents"])))
        ) / 100
        if submit and buy and cost > second:
            raise PaperProbeError("insufficient options buying power")
        # Verify the clock after slow reads; do not use the initial timestamp.
        self._clock(datetime.now(UTC), buy=submit and buy)
        permit.verify(self._reviewer_key, datetime.now(UTC))
        if submit:
            path, method = "/v2/orders", "POST"
            payload: dict[str, object] | None = {
                "symbol": symbol, "qty": str(row["qty"]), "type": "limit",
                "side": "buy" if buy else "sell", "time_in_force": "day",
                "position_intent": "buy_to_open" if buy else "sell_to_close",
                "extended_hours": False, "client_order_id": permit.client_id,
                "limit_price": format(Decimal(int(str(row["limit_cents"]))) / 100, ".2f"),
            }
        else:
            broker_id = str(row["broker_id"])
            try:
                if str(UUID(broker_id)) != broker_id:
                    raise ValueError
            except ValueError:
                raise PaperProbeError("broker cancellation identity refused") from None
            path, method, payload = "/v2/orders/" + broker_id, "DELETE", None
        # A tagged entry uses the same signed permit and durable claim, plus
        # an independent quote obtained after all slow broker reconciliation.
        from contextlib import AbstractContextManager

        gate: AbstractContextManager[FreshProof | None] = nullcontext(None)
        if tagged:
            assert self._screenshot_gate is not None
            gate = self._screenshot_gate.prove(row)
        with gate as proof:
            permit.verify(self._reviewer_key, datetime.now(UTC))
            self._require_latch(permit.safety_sha256)
            if proof is not None:
                proof.require_fresh()
            if proof is None:
                self.ledger.claim_dispatch(
                    permit.client_id, permit.operation, commitment, permit_hash,
                )
            else:
                self.ledger.claim_dispatch(
                    permit.client_id, permit.operation, commitment, permit_hash,
                    screenshot_quote_sha256=proof.quote_sha256,
                    screenshot_quote_receipt=proof.receipt.journal_record(),
                )
            # If the claim took too long, do not send; remain UNKNOWN for review.
            permit.verify(self._reviewer_key, datetime.now(UTC))
            self._require_latch(permit.safety_sha256)
            if proof is not None:
                proof.require_fresh()
            try:
                self._mutate(method, path, payload)
            except Exception:
                raise PaperProbeError("mutation outcome uncertain; reconcile independently") from None

    def reconcile(self, client_id: str) -> bool:
        """No automatic resend, even if the provider returns 404."""
        return self.ledger.observe(self._probe.order(client_id))


