"""Fixed-origin Tradovate REST transport. Demo canary write, live GET only.

No credential persistence, redirects, retries, arbitrary URL or live POST.
A successful HTTP response is not proof of exchange acknowledgement or fill.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from .apex_futures import identifier, integer
from .apex_venue_types import Order, Policy, Position, Probe, Read
from .provenance import stable_hash

MAX_BYTES = 4 << 20
ORIGINS = {"DEMO": "https://demo.tradovateapi.com/v1/",
           "LIVE_READ_ONLY": "https://live.tradovateapi.com/v1/"}
GET_PATHS = ("account/list", "contract/find", "position/list", "order/list")


class TransportFailure(RuntimeError):
    """Sanitized transport error; never include response content or credentials."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        return None


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for k, v in items:
        if k in result:
            raise ValueError("duplicate JSON property")
        result[k] = v
    return result


def _constant(_: str) -> Any:
    raise ValueError("nonfinite broker JSON")


@dataclass(frozen=True, slots=True)
class Response:
    payload: object
    sha256: str


class Reader(Protocol):
    def get(self, path: str, query: dict[str, str] | None = None) -> Response: ...


@dataclass(frozen=True, slots=True)
class DemoOrder:
    account_id: int
    account_name: str
    venue_symbol: str
    side: int
    quantity: int
    limit_ticks: int
    client_id: str

    def __post_init__(self) -> None:
        integer(self.account_id, 1, 2**63-1)
        for v in (self.account_name, self.venue_symbol, self.client_id):
            identifier(v)
        if (not re.fullmatch(r"(MNQ|MES)[HMUZ][0-9]", self.venue_symbol)
                or type(self.side) is not int or self.side not in (-1, 1)
                or type(self.quantity) is not int or self.quantity != 1):
            raise ValueError("one-micro demo canary only")
        integer(self.limit_ticks, 1, 10_000_000)

    def payload(self) -> dict[str, object]:
        return {"accountId": self.account_id, "accountSpec": self.account_name,
                "symbol": self.venue_symbol, "action": "Buy" if self.side == 1 else "Sell",
                "orderQty": self.quantity, "orderType": "Limit",
                # Quarter-point prices are exactly representable in binary.
                "price": self.limit_ticks/4, "timeInForce": "Day",
                "clOrdId": self.client_id, "isAutomated": True}


class Client:
    def __init__(self, environment: str, token: str, timeout_seconds: int = 5) -> None:
        if environment not in ORIGINS:
            raise ValueError("unsupported venue environment")
        if (not 8 <= len(token) <= 16384 or not token.isascii()
                or any(not 33 <= ord(c) <= 126 for c in token)):
            raise ValueError("invalid access token")
        self._environment = environment
        self._token = token
        self._timeout = integer(timeout_seconds, 1, 15)
        self._opener = build_opener(ProxyHandler({}),
                                    HTTPSHandler(context=ssl.create_default_context()),
                                    NoRedirect())

    @property
    def environment(self) -> str:
        return self._environment

    def _request(self, method: str, path: str, query: dict[str, str] | None,
                 body: dict[str, object] | None) -> Response:
        if method == "GET":
            if path not in GET_PATHS or body is not None:
                raise ValueError("read endpoint outside allowlist")
            if path == "contract/find":
                if query is None or set(query) != {"name"}:
                    raise ValueError("exact contract lookup only")
            elif query is not None:
                raise ValueError("unexpected query")
        elif (method != "POST" or self.environment != "DEMO"
              or path not in ("order/placeorder", "order/placeOSO", "order/cancelOrder",
                              "order/liquidatePosition") or query is not None or body is None):
            raise ValueError("live or unsupported venue write denied")
        url = ORIGINS[self.environment]+path
        if query:
            url += "?"+urlencode(query)
        encoded = None if body is None else json.dumps(body, allow_nan=False,
                                                       separators=(",", ":")).encode()
        request = Request(url, data=encoded, method=method,
                          headers={"Authorization": "Bearer "+self._token,
                                   "Accept": "application/json",
                                   "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if (response.status != 200 or response.geturl() != url
                        or response.headers.get_content_type() != "application/json"):
                    raise TransportFailure("unexpected venue response")
                raw = response.read(MAX_BYTES+1)
        except (HTTPError, URLError, TimeoutError, OSError):
            raise TransportFailure("venue request failed; write outcome may be unknown") from None
        if len(raw) > MAX_BYTES:
            raise TransportFailure("venue response too large")
        try:
            data = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
        except (ValueError, UnicodeError):
            raise TransportFailure("venue JSON invalid") from None
        return Response(data, hashlib.sha256(raw).hexdigest())

    def get(self, path: str, query: dict[str, str] | None = None) -> Response:
        return self._request("GET", path, query, None)

    def place_demo(self, order: DemoOrder) -> Response:
        if self.environment != "DEMO":
            raise ValueError("live writes disabled")
        return self._request("POST", "order/placeorder", None, order.payload())


    def place_demo_bracket(self, order: DemoOrder, stop_ticks: int, target_ticks: int) -> Response:
        integer(stop_ticks, 1, 10_000_000)
        integer(target_ticks, 1, 10_000_000)
        if ((order.limit_ticks-stop_ticks)*order.side <= 0
                or (target_ticks-order.limit_ticks)*order.side <= 0):
            raise ValueError("invalid protective bracket geometry")
        side = "Sell" if order.side == 1 else "Buy"
        payload = order.payload()
        payload["bracket1"] = {"action": side, "orderType": "Stop",
                               "stopPrice": stop_ticks/4}
        payload["bracket2"] = {"action": side, "orderType": "Limit",
                               "price": target_ticks/4}
        return self._request("POST", "order/placeOSO", None, payload)

    def cancel_demo(self, order_id: int) -> Response:
        return self._request("POST", "order/cancelOrder", None,
                             {"orderId": integer(order_id, 1, 2**63-1), "isAutomated": True})

    def liquidate_demo(self, account_id: int, contract_id: int) -> Response:
        return self._request("POST", "order/liquidatePosition", None,
                             {"accountId": integer(account_id, 1, 2**63-1),
                              "contractId": integer(contract_id, 1, 2**63-1),
                              "admin": False})


def _objects(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or len(payload) > 10000:
        raise TransportFailure("provider list shape")
    if any(not isinstance(x, dict) for x in payload):
        raise TransportFailure("provider list item shape")
    return payload


def _positions(p: Policy, payload: object) -> tuple[Position, ...]:
    rows = []
    for x in _objects(payload):
        owner = integer(x.get("accountId"), 1, 2**63-1)
        if owner == p.account_id:
            rows.append(Position(integer(x.get("contractId"), 1, 2**63-1),
                                 integer(x.get("netPos"), -10000, 10000)))
    if len({r.contract_id for r in rows}) != len(rows):
        raise TransportFailure("duplicate venue position")
    return tuple(sorted(rows, key=lambda r: r.contract_id))


def _orders(p: Policy, payload: object) -> tuple[Order, ...]:
    rows = []
    for x in _objects(payload):
        owner = integer(x.get("accountId"), 1, 2**63-1)
        if owner == p.account_id:
            action, status, client_id = x.get("action"), x.get("ordStatus"), x.get("clOrdId")
            if (not isinstance(action, str) or not isinstance(status, str)
                    or (client_id is not None and not isinstance(client_id, str))):
                raise TransportFailure("provider order field types")
            side = {"Buy": 1, "Sell": -1}.get(action, 0)
            rows.append(Order(integer(x.get("id"), 1, 2**63-1),
                              integer(x.get("contractId"), 1, 2**63-1), side, status, client_id))
    if len({r.order_id for r in rows}) != len(rows):
        raise TransportFailure("duplicate venue order")
    return tuple(sorted(rows, key=lambda r: r.order_id))


def collect(p: Policy, reader: Reader, clock: Callable[[], int]) -> Probe:
    reads: list[Read] = []

    def get(name: str, path: str, query: dict[str, str] | None = None) -> object:
        start = clock()
        response = reader.get(path, query)
        end = clock()
        reads.append(Read(name, start, end, response.sha256))
        return response.payload

    accounts = _objects(get("account", "account/list"))
    account = [a for a in accounts if integer(a.get("id"), 1, 2**63-1) == p.account_id]
    if len(account) != 1 or account[0].get("name") != p.account_name:
        raise TransportFailure("configured account not returned")
    if account[0].get("active") is not True:
        raise TransportFailure("account not declared active")
    for m in p.mappings:
        obj = get(f"contract-{m.symbol}", "contract/find", {"name": m.venue_symbol})
        if (not isinstance(obj, dict) or obj.get("name") != m.venue_symbol
                or type(obj.get("id")) is not int or obj["id"] != m.contract_id):
            raise TransportFailure("dated contract mapping mismatch")
    pa = _positions(p, get("positions-a", "position/list"))
    oa = _orders(p, get("orders-a", "order/list"))
    pb = _positions(p, get("positions-b", "position/list"))
    ob = _orders(p, get("orders-b", "order/list"))
    fields = (stable_hash(p), p.environment, p.account_id, reads[0].start_ms,
              reads[-1].end_ms, tuple(reads), p.mappings, pb, ob, pa == pb and oa == ob)
    return Probe(*fields, stable_hash(("apex-venue-probe-v1", fields)))
