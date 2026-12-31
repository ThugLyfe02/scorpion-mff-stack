"""Read-only bridge from Databento normalized records and existing OPRA events.

A vendor capture timestamp is not local knowledge time. Source mapping is
explicit and externally pinned by the caller. No automatic purchase/subscription,
condition inference from publisher code, or market data redistribution.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .institutional_filings import MAX_NS
from .institutional_flow import MAX_PRICE, Print, Quote, symbol
from .market_intelligence_assets import integer
from .microstructure import AggressorSide, MarketEventKind, OptionMarketEvent


@dataclass(frozen=True, slots=True)
class Publisher:
    publisher_id: int
    venue: str
    venue_class: str

    def __post_init__(self) -> None:
        from .institutional_flow import VENUE_CLASSES

        integer(self.publisher_id, 1, 65535)
        symbol(self.venue)
        if self.venue_class not in VENUE_CLASSES:
            raise ValueError("publisher class")


def mapping(rows: tuple[Publisher, ...]) -> dict[int, Publisher]:
    if not rows or len(rows) > 256 or len({r.publisher_id for r in rows}) != len(rows):
        raise ValueError("publisher map roster")
    return {r.publisher_id: r for r in rows}


def _knowledge(event_ns: int, capture_ns: int, known_ns: int) -> int:
    integer(event_ns, 1, MAX_NS)
    integer(capture_ns, event_ns, MAX_NS)
    return integer(known_ns, capture_ns, MAX_NS)


def _nano(value: Decimal) -> int:
    if not value.is_finite() or not 0 < value <= Decimal(MAX_PRICE)/10**9:
        raise ValueError("price range")
    scaled = value*10**9
    if scaled != scaled.to_integral_value():
        raise ValueError("non-nanounit price")
    return integer(int(scaled), 1, MAX_PRICE)


def normalize_databento_trade(row: dict[str, Any], *, instrument: str, identity: str,
                              publishers: dict[int, Publisher], known_ns: int,
                              reviewed_condition: str = "UNKNOWN") -> Print:
    """DBN trades field bridge. Separate licensed sale-condition source required.

    Identity is supplied by the capture adapter; sequence alone may not be unique
    across publishers, channels or sessions. Raw corrections require their own
    reviewed protocol adapter and are not silently counted here.
    """
    if row["action"] != "T" or row["flags"] != 0:
        # Conservative: even benign flag combinations require an explicit
        # reviewed schema/flags adapter instead of guessing.
        raise ValueError("unreviewed trade action or flags")
    publisher = publishers.get(integer(row["publisher_id"], 1, 65535))
    if publisher is None:
        raise ValueError("publisher mapping missing")
    integer(row["instrument_id"], 1, 2**32-1)
    integer(row["sequence"], 0, 2**32-1)
    side = {"A": "SELL", "B": "BUY", "N": "UNKNOWN"}.get(row["side"])
    if side is None:
        raise ValueError("unrecognized side")
    knowledge = _knowledge(row["ts_event"], row["ts_recv"], known_ns)
    return Print(identity, instrument, publisher.venue, row["ts_event"], knowledge,
                 row["price"], row["size"], reviewed_condition, reported_side=side)


def normalize_opra(event: OptionMarketEvent, *, instrument: str,
                   publishers: dict[int, Publisher], known_ns: int, identity: str,
                   consolidated_quote_publisher: int,
                   reviewed_condition: str = "UNKNOWN") -> Quote | Print:
    """Adapt existing typed OPRA events; quote feed must be designated consolidated."""
    if event.source != "OPRA":
        raise ValueError("OPRA source mismatch")
    knowledge = _knowledge(event.ts_event_ns, event.ts_recv_ns, known_ns)
    if event.kind == MarketEventKind.QUOTE:
        if (event.publisher_id != consolidated_quote_publisher or event.bid is None
                or event.ask is None or event.bid_size is None or event.ask_size is None):
            raise ValueError("complete consolidated quote required")
        return Quote(instrument, event.ts_event_ns, knowledge, _nano(event.bid), _nano(event.ask),
                     event.bid_size, event.ask_size)
    publisher = publishers.get(event.publisher_id)
    if (publisher is None or publisher.venue_class != "OPTION_EXCHANGE"
            or event.trade_price is None or event.trade_size is None):
        raise ValueError("unmapped option trade or incomplete execution")
    side = "UNKNOWN"
    if event.aggressor_side == AggressorSide.BUY:
        side = "BUY"
    elif event.aggressor_side == AggressorSide.SELL:
        side = "SELL"
    return Print(identity, instrument, publisher.venue, event.ts_event_ns, knowledge,
                 _nano(event.trade_price), event.trade_size, reviewed_condition, reported_side=side)
