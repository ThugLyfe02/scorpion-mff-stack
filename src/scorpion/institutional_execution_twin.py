"""Offline displayed-book counterfactuals under explicit structural assumptions.

Never submit orders. This replays one normalized venue/instrument sequence and
compares passive queue sensitivity and aggressive displayed depth consumption.
The hypothetical order does not modify the historical book; no fill is proven.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .institutional_book import MAX_BOOK_EVENTS, Book, BookEvent
from .institutional_filings import MAX_NS
from .institutional_flow import MAX_PRICE, MAX_SIZE, NS_SECOND, symbol
from .market_intelligence_assets import integer, opaque
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Scenario:
    identity: str
    stream: str
    instrument: str
    decision_ns: int
    delay_ns: int
    wait_ns: int
    side: str
    quantity: int
    limit_nano: int
    max_book_age_ns: int
    fee_per_unit_nano: int

    def __post_init__(self) -> None:
        opaque(self.identity)
        symbol(self.stream)
        symbol(self.instrument)
        integer(self.decision_ns, 1, MAX_NS)
        integer(self.delay_ns, 1, 60*NS_SECOND)
        integer(self.wait_ns, 1, 60*NS_SECOND)
        if self.decision_ns+self.delay_ns+self.wait_ns > MAX_NS:
            raise ValueError("scenario time overflow")
        if self.side not in ("BUY", "SELL"):
            raise ValueError("scenario side")
        integer(self.quantity, 1, MAX_SIZE)
        integer(self.limit_nano, 1, MAX_PRICE)
        integer(self.max_book_age_ns, 1, 60*NS_SECOND)
        integer(self.fee_per_unit_nano, 0, MAX_PRICE)


def _fraction(x: Fraction) -> dict[str, int]:
    return {"numerator": x.numerator, "denominator": x.denominator}


def _touch(book: Book, side: str) -> int | None:
    prices = [price for s, price in book.levels if s == side]
    if not prices:
        return None
    return max(prices) if side == "BID" else min(prices)


def _aggressive(book: Book, scenario: Scenario) -> dict[str, Any]:
    opposing = "ASK" if scenario.side == "BUY" else "BID"
    prices = sorted((p for s, p in book.levels if s == opposing),
                    reverse=opposing == "BID")
    remaining = scenario.quantity
    value = 0
    levels = []
    for price in prices:
        if ((scenario.side == "BUY" and price > scenario.limit_nano)
                or (scenario.side == "SELL" and price < scenario.limit_nano)):
            break
        take = min(remaining, sum(book.levels[(opposing, price)].values()))
        if take:
            levels.append({"price_nano": price, "quantity": take})
            value += price*take
            remaining -= take
        if not remaining:
            break
    filled = scenario.quantity-remaining
    return {"displayed_quantity": filled, "unfilled_quantity": remaining,
            "levels": levels, "vwap_nano": _fraction(Fraction(value, filled)) if filled else None,
            "hypothetical_fee_nano": filled*scenario.fee_per_unit_nano}


def evaluate(scenario: Scenario, events: tuple[BookEvent, ...], *, as_of_ns: int) -> dict[str, Any]:
    """Replay a fixed scenario. A gap, reset, crossed book or timing ambiguity abstains.

    Passive sensitivity uses observed subsequent opposite executions at the
    specified price, not touch/quote changes. Cancellation-credit and no-credit
    differ only on original ahead IDs. Neither is a physical fill bound.
    """
    integer(as_of_ns, 1, MAX_NS)
    if len(events) > MAX_BOOK_EVENTS:
        raise ValueError("execution twin event bound")
    arrival = scenario.decision_ns+scenario.delay_ns
    end = arrival+scenario.wait_ns
    if end > as_of_ns:
        raise ValueError("scenario horizon not elapsed")
    if any((e.stream, e.instrument) != (scenario.stream, scenario.instrument) for e in events):
        raise ValueError("mixed stream in scenario")
    # Hash only evidence visible by end; not the future tape.
    known = tuple(e for e in events if e.known_ns <= end)
    outcome: dict[str, Any] = {"scenario": scenario.identity, "instrument": scenario.instrument,
                              "stream": scenario.stream, "arrival_ns": arrival, "end_ns": end,
                              "scenario_sha256": stable_hash(scenario),
                              "visible_evidence_sha256": stable_hash(known),
                              "actual_fills_verified": False, "authorizes_orders": False,
                              "queue_priority_verified": False, "market_impact_modeled": False,
                              "aggressive": None, "passive": None}
    book = Book(stream=scenario.stream, instrument=scenario.instrument, replenishment_ns=100_000)
    # The event stream is expected to be in normalized sequence order. Do not
    # sort away gaps or reorder messages to produce a convenient book.
    future = []
    prefix_closed = False
    try:
        for event in known:
            if event.known_ns == arrival or event.event_ns == arrival:
                raise ValueError("arrival timestamp ordering ambiguous")
            if event.known_ns < arrival:
                if prefix_closed:
                    raise ValueError("receipt order regression")
                book.apply(event)
            else:
                prefix_closed = True
                if event.event_ns < arrival:
                    raise ValueError("pre-arrival event learned after arrival")
                future.append(event)
        if (not book.initialized or arrival-book.event_ns > scenario.max_book_age_ns
                or book.view()["book_state"] != "UNCROSSED"):
            raise ValueError("arrival book unavailable")
        b, a = _touch(book, "BID"), _touch(book, "ASK")
        assert b is not None and a is not None
        opposite = a if scenario.side == "BUY" else b
        marketable = (scenario.limit_nano >= opposite if scenario.side == "BUY"
                      else scenario.limit_nano <= opposite)
        if marketable:
            # Validate the entire declared post-arrival event stream so a
            # gap cannot be hidden by switching to aggressive mode.
            candidate = _aggressive(book, scenario)
            for event in future:
                if event.action == "RESET":
                    raise ValueError("reset during scenario")
                book.apply(event)
            outcome.update({"status": "DISPLAYED_DEPTH_SCENARIO", "aggressive": candidate})
            return outcome
        resting = "BID" if scenario.side == "BUY" else "ASK"
        key = (resting, scenario.limit_nano)
        initial = dict(book.levels.get(key, {}))
        # Restrict passive replay to an observed resting level at entry.
        # Better-than-touch or absent levels require endogenous book dynamics.
        if not initial:
            raise ValueError("passive level was not displayed")
        original_ahead = sum(initial.values())
        ahead_no_credit = ahead_credit = original_ahead
        fills_no_credit = fills_credit = 0
        seen_exec = 0
        for event in future:
            if event.action == "RESET":
                raise ValueError("reset during scenario")
            at_level = (event.side, event.price_nano) == key
            if at_level and event.action in ("EXECUTE", "CANCEL"):
                original = initial.get(event.order_id, 0)
                if event.action == "EXECUTE":
                    # If an execution hits a later ID while earlier observed
                    # IDs remain, FIFO is not supported by this history.
                    if original == 0 and sum(initial.values()) > 0:
                        raise ValueError("observed FIFO inconsistency")
                    if original:
                        # Enforce order within the original visible queue.
                        first = next(iter(initial))
                        if first != event.order_id:
                            raise ValueError("observed FIFO inconsistency")
                    seen_exec += event.quantity
                    consumed = min(ahead_no_credit, event.quantity)
                    ahead_no_credit -= consumed
                    fills_no_credit = min(scenario.quantity,
                                          fills_no_credit+event.quantity-consumed)
                    consumed = min(ahead_credit, event.quantity)
                    ahead_credit -= consumed
                    fills_credit = min(scenario.quantity, fills_credit+event.quantity-consumed)
                elif original:
                    ahead_credit = max(0, ahead_credit-min(original, event.quantity))
                if original:
                    remaining = original-event.quantity
                    if remaining < 0:
                        raise ValueError("original order over-reduction")
                    if remaining:
                        initial[event.order_id] = remaining
                    else:
                        del initial[event.order_id]
            book.apply(event)
            # If the historical opposite touch crosses the hypothetical
            # limit or the reconstructed book is no longer uncrossed, the
            # exogenous arrival assumptions are no longer supported.
            if book.view()["book_state"] != "UNCROSSED":
                raise ValueError("book became incomplete or crossed")
            opposing = _touch(book, "ASK" if resting == "BID" else "BID")
            if opposing is None or (resting == "BID" and opposing <= scenario.limit_nano) or (
                resting == "ASK" and opposing >= scenario.limit_nano
            ):
                raise ValueError("hypothetical price became marketable")
        if not future or end-book.event_ns > scenario.max_book_age_ns:
            raise ValueError("insufficient observation through horizon")
        outcome.update({"status": "PASSIVE_QUEUE_SENSITIVITY",
                        "passive": {"displayed_ahead_at_arrival": original_ahead,
                                    "same_price_observed_execution_quantity": seen_exec,
                                    "no_cancellation_credit_quantity": fills_no_credit,
                                    "cancellation_credit_quantity": fills_credit,
                                    "limit_nano": scenario.limit_nano,
                                    "no_credit_fee_nano": fills_no_credit*scenario.fee_per_unit_nano,
                                    "credit_fee_nano": fills_credit*scenario.fee_per_unit_nano}})
    except ValueError:
        outcome["status"] = "ABSTAIN_INSUFFICIENT_OR_INCONSISTENT_BOOK"
    return outcome
