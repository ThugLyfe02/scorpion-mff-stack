"""Read-only Alpaca paper verification for isolated options credentials.

Fixed HTTPS origin, bounded responses, no redirects, no POST/DELETE or live fallback.
An authenticated broker read is not submission authorization or proof of execution.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .options_king_campaign import paper_account_admitted
from .options_paper_ledger import Observation, validate_symbol

ORIGIN = "https://paper-api.alpaca.markets"
_MAX_BYTES = 1_048_576
Transport = Callable[[urllib.request.Request, float], tuple[int, bytes]]


class PaperProbeError(ValueError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str,
    ) -> None:
        return None


def _send(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return int(response.status), response.read(_MAX_BYTES + 1)
    except (OSError, urllib.error.URLError, TimeoutError):
        raise PaperProbeError("paper read unavailable") from None


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise PaperProbeError("duplicate response field")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise PaperProbeError("nonfinite response")


def _money(value: object, *, allow_zero: bool = False) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise PaperProbeError("invalid broker monetary field")
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        raise PaperProbeError("invalid broker monetary field") from None
    if not parsed.is_finite() or parsed < 0 or (not allow_zero and parsed == 0):
        raise PaperProbeError("invalid broker monetary field")
    return parsed


@dataclass(frozen=True, slots=True)
class VerifiedContract:
    symbol: str
    underlying: str
    expiry: date
    side: str
    strike: Decimal
    evidence_sha256: str


@dataclass(frozen=True, slots=True)
class AccountEvidence:
    account_id: str
    equity: Decimal
    buying_power: Decimal
    evidence_sha256: str


class OptionsPaperProbe:
    """Only the owner-provisioned isolated options paper account is accepted."""

    def __init__(self, expected_account: str, *, transport: Transport = _send) -> None:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,128}", expected_account):
            raise PaperProbeError("account pin required")
        self._account = expected_account
        self._key = os.environ.get("SCORPION_OPTIONS_ALPACA_PAPER_KEY", "").strip()
        self._secret = os.environ.get("SCORPION_OPTIONS_ALPACA_PAPER_SECRET", "").strip()
        if not self._key or not self._secret:
            raise PaperProbeError("dedicated options paper credentials required")
        self._transport = transport

    def _read(self, path: str) -> tuple[object, str]:
        # The only caller paths are fixed account and validated OCC contract.
        request = urllib.request.Request(
            ORIGIN + path, method="GET",
            headers={"APCA-API-KEY-ID": self._key,
                     "APCA-API-SECRET-KEY": self._secret, "Accept": "application/json"},
        )
        status, raw = self._transport(request, 3.0)
        if status != 200 or not isinstance(raw, bytes) or len(raw) > _MAX_BYTES:
            raise PaperProbeError("paper response refused or out of bounds")
        try:
            data = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            raise PaperProbeError("invalid paper JSON") from None
        return data, hashlib.sha256(raw).hexdigest()

    def _get(self, path: str) -> tuple[dict[str, object], str]:
        data, digest = self._read(path)
        if not isinstance(data, dict):
            raise PaperProbeError("invalid paper response object")
        return data, digest

    def account(self) -> AccountEvidence:
        account, digest = self._get("/v2/account")
        if not paper_account_admitted(account, self._account):
            raise PaperProbeError("paper account pin or options permission mismatch")
        return AccountEvidence(
            self._account, _money(account.get("equity")),
            _money(account.get("options_buying_power"), allow_zero=True), digest,
        )

    def contract(self, symbol: str, session_date: date) -> VerifiedContract:
        validate_symbol(symbol)
        # Verify account before accepting externally reported contract metadata.
        self.account()
        data, digest = self._get("/v2/options/contracts/" + symbol)
        root, raw_expiry, side, strike = symbol[:-15], symbol[-15:-9], symbol[-9], symbol[-8:]
        expiry = date(2000 + int(raw_expiry[:2]), int(raw_expiry[2:4]), int(raw_expiry[4:]))
        expected_side = "call" if side == "C" else "put"
        expected_strike = Decimal(strike) / 1000
        if (
            expiry <= session_date
            or data.get("symbol") != symbol
            or data.get("underlying_symbol") != root
            or data.get("root_symbol") != root
            or data.get("status") != "active"
            or data.get("tradable") is not True
            or data.get("size") != "100"
            or data.get("multiplier") != "100"
            or data.get("expiration_date") != expiry.isoformat()
            or data.get("type") != expected_side
            or _money(data.get("strike_price")) != expected_strike
        ):
            raise PaperProbeError("contract identity, deliverable, expiry or multiplier mismatch")
        return VerifiedContract(symbol, root, expiry, expected_side, expected_strike, digest)


    def order(self, client_id: str) -> Observation:
        """Read one reviewed campaign order by exact ID; never retry or infer absence."""
        if not re.fullmatch(r"ok-[a-f0-9]{40}", client_id):
            raise PaperProbeError("invalid campaign client id")
        self.account()
        data, digest = self._get("/v2/orders:by_client_order_id?client_order_id=" + client_id)
        return decode_order(self._account, client_id, data, digest)


def decode_order(
    account: str, client_id: str, data: dict[str, object], digest: str,
) -> Observation:
    """Validate one provider order against the campaign-only single-leg schema."""
    if not re.fullmatch(r"ok-[a-f0-9]{40}", client_id):
        raise PaperProbeError("invalid campaign client id")
    side = data.get("side")
    symbol = data.get("symbol")
    broker_id = data.get("id")
    if (
        data.get("client_order_id") != client_id or data.get("asset_class") != "us_option"
        or data.get("type") != "limit" or data.get("time_in_force") != "day"
        or data.get("order_class") not in (None, "", "simple")
        or data.get("legs") not in (None, [])
        or data.get("extended_hours") is not False
        or not isinstance(symbol, str) or not isinstance(broker_id, str)
        or side not in ("buy", "sell")
        or data.get("position_intent") != ("buy_to_open" if side == "buy" else "sell_to_close")
    ):
        raise PaperProbeError("unsupported or mismatched option order")
    states = {
        "new": "WORKING", "accepted": "WORKING", "pending_new": "WORKING",
        "partially_filled": "PARTIAL", "filled": "FILLED", "canceled": "CANCELLED",
        "expired": "EXPIRED", "rejected": "REJECTED",
    }
    state = states.get(str(data.get("status")))
    if state is None:
        raise PaperProbeError("unrecognized order status")
    qty = _money(data.get("qty"))
    filled = _money(data.get("filled_qty"), allow_zero=True)
    limit_price = _money(data.get("limit_price"))
    cents = limit_price * 100
    if any(x != x.to_integral_value() for x in (qty, filled, cents)):
        raise PaperProbeError("fractional order or non-cent premium refused")
    if filled > 0:
        avg = _money(data.get("filled_avg_price"))
        if (side == "buy" and avg > limit_price) or (side == "sell" and avg < limit_price):
            raise PaperProbeError("fill exceeds limit bound")
    return Observation(
        account, client_id, broker_id, "sha256:" + digest, symbol, str(side),
        int(qty), int(cents), int(filled), state,
    )
