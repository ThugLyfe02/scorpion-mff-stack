"""Offline exact cash, inventory and reservation conservation for synthetic spot trades.

Not a trading engine; no execution, market access, or promotion authority.
All amounts are integer cents; positions are whole units in a single currency.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from itertools import permutations
from typing import Literal

from .hive_fastlane_bundle import digest

Side = Literal["BUY", "SELL"]
Kind = Literal["RESERVE", "FILL", "CANCEL"]
MAX = 10**15
MAX_ROWS = 10_000


def _nonnegative(value: int) -> bool:
    return type(value) is int and 0 <= value <= MAX


def _identifier(value: str) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 64 and value.isascii() and value.isalnum()


@dataclass(frozen=True, slots=True)
class Snapshot:
    cash: int
    positions: tuple[tuple[str, int], ...]
    reserved_cash: int
    reserved_positions: tuple[tuple[str, int], ...]

    def __post_init__(self) -> None:
        if not _nonnegative(self.cash) or not _nonnegative(self.reserved_cash):
            raise ValueError("invalid cash")
        for entries in (self.positions, self.reserved_positions):
            if type(entries) is not tuple or len(entries) > MAX_ROWS:
                raise ValueError("invalid inventory")
            if any(not _identifier(k) or not _nonnegative(v) or v == 0 for k, v in entries):
                raise ValueError("invalid inventory entry")
            if tuple(sorted(dict(entries).items())) != entries:
                raise ValueError("inventory must be unique and sorted")


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    symbol: str
    side: Side
    quantity: int
    limit: int
    fee_per_unit_cap: int

    def __post_init__(self) -> None:
        if (not _identifier(self.order_id) or not _identifier(self.symbol)
                or self.side not in ("BUY", "SELL")
                or not all(_nonnegative(v) for v in
                           (self.quantity, self.limit, self.fee_per_unit_cap))
                or not self.quantity or not self.limit
                or self.quantity * (self.limit + self.fee_per_unit_cap) > MAX):
            raise ValueError("invalid order declaration")
        if self.side == "SELL" and self.fee_per_unit_cap > self.limit:
            raise ValueError("sale fees cannot exceed minimum proceeds")


@dataclass(frozen=True, slots=True)
class Event:
    sequence: int
    event_id: str
    order_id: str
    kind: Kind
    quantity: int = 0
    price: int = 0
    fee: int = 0

    def __post_init__(self) -> None:
        if (not _nonnegative(self.sequence) or not self.sequence
                or not _identifier(self.event_id) or not _identifier(self.order_id)
                or self.kind not in ("RESERVE", "FILL", "CANCEL")
                or not all(_nonnegative(v) for v in (self.quantity, self.price, self.fee))):
            raise ValueError("invalid event")
        if self.kind == "FILL":
            if not self.quantity or not self.price or self.quantity * self.price + self.fee > MAX:
                raise ValueError("invalid fill")
        elif self.quantity or self.price or self.fee:
            raise ValueError("unexpected non-fill quantities")


def _inventory(values: dict[str, int]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted((k, v) for k, v in values.items() if v))


def audit(
    initial: Snapshot, orders: tuple[Order, ...], events: tuple[Event, ...],
    observed: tuple[Snapshot, ...],
) -> dict[str, object]:
    """Compare each independently supplied post-event snapshot to exact conservation.

    Every declaration must be used and terminal. Reject missing observations,
    incomplete reservations, duplicated IDs and oversubscribed exposure.
    """
    def result(reason: str, prefix: int) -> dict[str, object]:
        return {"matched": reason == "MATCHED", "reason": reason, "prefix": prefix}

    if (len(orders) > MAX_ROWS or len(events) > MAX_ROWS or len(observed) != len(events)
            or initial.reserved_cash or initial.reserved_positions
            or not orders or not events):
        return result("SCOPE_OR_COVERAGE", 0)
    declared = {o.order_id: o for o in orders}
    if len(declared) != len(orders):
        return result("DUPLICATE_ORDER", 0)
    cash = initial.cash
    inventory = dict(initial.positions)
    remaining: dict[str, int] = {}
    seen: set[str] = set()
    active_cash = 0
    active_inventory: dict[str, int] = {}
    for i, (event, snapshot) in enumerate(zip(events, observed, strict=True), 1):
        if event.sequence != i or event.event_id in seen:
            return result("EVENT_IDENTITY", i)
        seen.add(event.event_id)
        order = declared.get(event.order_id)
        if order is None:
            return result("UNKNOWN_ORDER", i)
        oid, symbol = order.order_id, order.symbol
        old = remaining.get(oid)
        unit_reserve = order.limit + order.fee_per_unit_cap
        if event.kind == "RESERVE":
            if old is not None:
                return result("DOUBLE_RESERVE", i)
            remaining[oid] = order.quantity
            delta = order.quantity
        elif old is None or old == 0:
            return result("NOT_ACTIVE", i)
        elif event.kind == "CANCEL":
            delta = -old
            remaining[oid] = 0
        else:
            if (event.quantity > old or event.fee > event.quantity * order.fee_per_unit_cap
                    or (order.side == "BUY" and event.price > order.limit)
                    or (order.side == "SELL" and event.price < order.limit)):
                return result("FILL_OUTSIDE_DECLARATION", i)
            delta = -event.quantity
            remaining[oid] = old + delta
            gross = event.quantity * event.price
            if order.side == "BUY":
                cash -= gross + event.fee
                inventory[symbol] = inventory.get(symbol, 0) + event.quantity
            else:
                cash += gross - event.fee
                inventory[symbol] = inventory.get(symbol, 0) - event.quantity
        if order.side == "BUY":
            active_cash += delta * unit_reserve
        else:
            active_inventory[symbol] = active_inventory.get(symbol, 0) + delta
        if (not _nonnegative(cash) or not _nonnegative(active_cash) or active_cash > cash
                or any(not _nonnegative(v) for v in inventory.values())
                or any(not _nonnegative(v) or v > inventory.get(k, 0)
                       for k, v in active_inventory.items())):
            return result("INSUFFICIENT_RESOURCES", i)
        expected = Snapshot(cash, _inventory(inventory), active_cash, _inventory(active_inventory))
        if expected != snapshot:
            return result("SNAPSHOT_MISMATCH", i)
    if set(remaining) != set(declared) or any(remaining.values()):
        return result("INCOMPLETE_TERMINAL_COVERAGE", len(events))
    return result("MATCHED", len(events))


def synthetic_review() -> dict[str, object]:
    """Independent fixed arithmetic oracle; permute two concurrent order paths."""
    initial = Snapshot(10_000, (("X", 5),), 0, ())
    orders = (Order("B", "Y", "BUY", 2, 100, 3), Order("S", "X", "SELL", 2, 200, 4))
    legs: tuple[tuple[tuple[str, str, Kind, int, int, int], ...], ...] = (
        (("BR", "B", "RESERVE", 0, 0, 0), ("BF", "B", "FILL", 1, 90, 2),
         ("BC", "B", "CANCEL", 0, 0, 0)),
        (("SR", "S", "RESERVE", 0, 0, 0), ("SF", "S", "FILL", 2, 205, 8)),
    )
    # Oracle is indexed by number of completed events on each independent leg.
    buy_cash = (0, 0, -92, -92)
    buy_inventory = (0, 0, 1, 1)
    buy_reserve = (0, 206, 103, 0)
    sell_cash = (0, 0, 402)
    sell_inventory = (5, 5, 3)
    sell_reserve = (0, 2, 0)
    cases = mutations = failures = 0
    for schedule in sorted(set(permutations((0, 0, 0, 1, 1)))):
        counts = [0, 0]
        events: list[Event] = []
        observed: list[Snapshot] = []
        for seq, leg in enumerate(schedule, 1):
            eid, oid, kind, qty, price, fee = legs[leg][counts[leg]]
            events.append(Event(seq, eid, oid, kind, qty, price, fee))
            counts[leg] += 1
            b, s = counts
            observed.append(Snapshot(
                10_000 + buy_cash[b] + sell_cash[s],
                _inventory({"X": sell_inventory[s], "Y": buy_inventory[b]}),
                buy_reserve[b], _inventory({"X": sell_reserve[s]}),
            ))
        cases += 1
        failures += int(not audit(initial, orders, tuple(events), tuple(observed))["matched"])
        for i, original in enumerate(observed):
            for changed in (
                replace(original, cash=original.cash + 1),
                replace(original, reserved_cash=original.reserved_cash + 1),
                replace(original, positions=_inventory({**dict(original.positions), "Z": 1})),
                replace(original, reserved_positions=_inventory(
                    {**dict(original.reserved_positions), "Z": 1},
                )),
            ):
                mutated = tuple(observed[:i] + [changed] + observed[i + 1:])
                mutations += 1
                failures += int(bool(audit(initial, orders, tuple(events), mutated)["matched"]))
    body = {
        "schema": "hive-portfolio-conservation-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "scope": "LONG_ONLY_SINGLE_CURRENCY_WHOLE_UNIT_SPOT", "valid_interleavings": cases,
        "snapshot_mutations": mutations, "failed": failures,
        "external_readiness": "NOT_TESTED", "authorizes_orders": False,
    }
    return {**body, "report_sha256": digest(body)}


if __name__ == "__main__":
    report = synthetic_review()
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(1 if report["failed"] else 0)
