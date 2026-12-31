"""Anonymous, receipt-aware tape analytics. No parent-order identity or forecast.

Normalized records must come from a licensed adapter with a reviewed venue and
condition mapping. A TRF report is not proof of an ATS execution. Corrections are
revisions, not additional volume. Quotes must predate both trade event and receipt.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .institutional_filings import MAX_NS, text_id
from .market_intelligence_assets import integer

MAX_EVENTS = 100_000
MAX_PRICE = 10**15
MAX_SIZE = 10**9
NS_SECOND = 10**9
CONDITIONS = frozenset({"REGULAR", "ODD_LOT", "AVERAGE_PRICE", "EXTENDED_HOURS",
                        "COMPLEX", "LATE", "UNKNOWN"})
VENUE_CLASSES = frozenset({"LIT", "OFF_EXCHANGE", "OPTION_EXCHANGE", "UNKNOWN"})


def symbol(value: object) -> str:
    return text_id(value, r"[A-Z0-9][A-Z0-9._:-]{0,63}")


@dataclass(frozen=True, slots=True)
class Quote:
    instrument: str
    event_ns: int
    known_ns: int
    bid_nano: int
    ask_nano: int
    bid_size: int
    ask_size: int

    def __post_init__(self) -> None:
        symbol(self.instrument)
        integer(self.event_ns, 1, MAX_NS)
        integer(self.known_ns, self.event_ns, MAX_NS)
        integer(self.bid_nano, 1, MAX_PRICE)
        integer(self.ask_nano, self.bid_nano, MAX_PRICE)
        integer(self.bid_size, 1, MAX_SIZE)
        integer(self.ask_size, 1, MAX_SIZE)


@dataclass(frozen=True, slots=True)
class Print:
    identity: str
    instrument: str
    venue: str
    event_ns: int
    known_ns: int
    price_nano: int
    size: int
    condition: str
    revision: int = 0
    cancelled: bool = False
    reported_side: str = "UNKNOWN"

    def __post_init__(self) -> None:
        text_id(self.identity, r"[A-Za-z0-9_.:-]{1,96}")
        symbol(self.instrument)
        symbol(self.venue)
        integer(self.event_ns, 1, MAX_NS)
        integer(self.known_ns, self.event_ns, MAX_NS)
        integer(self.price_nano, 1, MAX_PRICE)
        integer(self.size, 1, MAX_SIZE)
        integer(self.revision, 0, 1000)
        if (self.condition not in CONDITIONS or type(self.cancelled) is not bool
                or self.reported_side not in ("BUY", "SELL", "UNKNOWN")):
            raise ValueError("print semantics")
        if self.cancelled and self.revision == 0:
            raise ValueError("orphan cancellation")


@dataclass(frozen=True, slots=True)
class Classified:
    trade: Print
    venue_class: str
    side: str
    reason: str
    midpoint_deviation_bps: Fraction | None


def effective_prints(prints: tuple[Print, ...], as_of_ns: int) -> tuple[Print, ...]:
    """Preserve first and correction knowledge time; no future correction leakage."""
    integer(as_of_ns, 1, MAX_NS)
    if len(prints) > MAX_EVENTS:
        raise ValueError("print bound")
    versions: dict[str, Print] = {}
    for trade in sorted(prints, key=lambda t: (t.known_ns, t.identity, t.revision)):
        if trade.known_ns > as_of_ns:
            continue
        prior = versions.get(trade.identity)
        if prior is None:
            if trade.revision != 0:
                raise ValueError("orphan trade correction")
        elif (trade.revision != prior.revision+1 or trade.known_ns <= prior.known_ns
              or trade.instrument != prior.instrument or trade.venue != prior.venue
              or trade.event_ns != prior.event_ns or prior.cancelled):
            raise ValueError("conflicting trade revision")
        versions[trade.identity] = trade
    return tuple(sorted((t for t in versions.values() if not t.cancelled),
                        key=lambda t: (t.known_ns, t.identity)))


class QuoteHistory:
    """Bounded temporal join; no arrival-after-trade or event-after-trade quote."""

    def __init__(self) -> None:
        self.times: dict[str, list[int]] = defaultdict(list)
        self.rows: dict[str, dict[int, Quote | None]] = defaultdict(dict)

    def add(self, quote: Quote) -> None:
        rows = self.rows[quote.instrument]
        times = self.times[quote.instrument]
        if quote.event_ns not in rows:
            times.insert(bisect_left(times, quote.event_ns), quote.event_ns)
            rows[quote.event_ns] = quote
        elif rows[quote.event_ns] is not None:
            prior = rows[quote.event_ns]
            assert prior is not None
            if (prior.bid_nano, prior.ask_nano, prior.bid_size, prior.ask_size) != (
                quote.bid_nano, quote.ask_nano, quote.bid_size, quote.ask_size,
            ):
                rows[quote.event_ns] = None  # ambiguous event-time quote; do not fall back

    def at(self, trade: Print, age_ns: int) -> Quote | None:
        times = self.times.get(trade.instrument, [])
        i = bisect_right(times, trade.event_ns)-1
        if i < 0 or trade.event_ns-times[i] > age_ns:
            return None
        return self.rows[trade.instrument][times[i]]


def classify(prints: tuple[Print, ...], quotes: tuple[Quote, ...], *,
             venue_map: dict[str, str], as_of_ns: int, max_quote_age_ns: int,
             max_report_delay_ns: int) -> tuple[Classified, ...]:
    integer(max_quote_age_ns, 1, 60*NS_SECOND)
    integer(max_report_delay_ns, 1, 60*NS_SECOND)
    if len(quotes) > MAX_EVENTS or not venue_map or len(venue_map) > 256:
        raise ValueError("quote/venue bound")
    for venue, category in venue_map.items():
        symbol(venue)
        if category not in VENUE_CLASSES:
            raise ValueError("unknown venue mapping")
    for t in prints:
        if t.venue not in venue_map:
            raise ValueError("unmapped venue")
    available = sorted((q for q in quotes if q.known_ns <= as_of_ns),
                       key=lambda q: (q.known_ns, q.event_ns, q.instrument))
    history = QuoteHistory()
    cursor = 0
    result = []
    for t in effective_prints(prints, as_of_ns):
        # A correction with later knowledge must not import a quote unavailable
        # at original print receipt. Revision side always unknown instead.
        while cursor < len(available) and available[cursor].known_ns < t.known_ns:
            history.add(available[cursor])
            cursor += 1
        category = venue_map[t.venue]
        q = history.at(t, max_quote_age_ns)
        side = "UNKNOWN"
        reason = "MISSING_STALE_OR_CONFLICTING_QUOTE"
        deviation = None
        if t.revision:
            reason = "CORRECTED_PRINT"
        elif t.known_ns-t.event_ns > max_report_delay_ns:
            reason = "REPORTING_DELAY"
        elif t.condition not in ("REGULAR", "ODD_LOT"):
            reason = "CONDITION_EXCLUDED"
        elif category == "UNKNOWN":
            reason = "VENUE_UNKNOWN"
        elif q is not None and q.bid_nano < q.ask_nano:
            midpoint_twice = q.bid_nano+q.ask_nano
            deviation = Fraction((2*t.price_nano-midpoint_twice)*10_000, midpoint_twice)
            if not q.bid_nano <= t.price_nano <= q.ask_nano:
                reason = "OUTSIDE_OBSERVED_SPREAD"
            elif t.reported_side != "UNKNOWN":
                side, reason = t.reported_side, "SOURCE_REPORTED_SIDE"
            elif 2*t.price_nano == midpoint_twice:
                reason = "MIDPOINT_AMBIGUOUS"
            else:
                side = "BUY" if 2*t.price_nano > midpoint_twice else "SELL"
                reason = "QUOTE_TEST_ESTIMATE"
        result.append(Classified(t, category, side, reason, deviation))
    return tuple(result)


def _fraction(num: int, den: int) -> dict[str, int] | None:
    if not den:
        return None
    f = Fraction(num, den)
    return {"numerator": f.numerator, "denominator": f.denominator}


def metrics(rows: tuple[Classified, ...], *, as_of_ns: int, windows_ns: tuple[int, ...],
            block_shares: int, block_notional_usd: int) -> list[dict[str, Any]]:
    integer(block_shares, 1, MAX_SIZE)
    integer(block_notional_usd, 1, 10**12)
    if not windows_ns or len(windows_ns) > 8 or len(set(windows_ns)) != len(windows_ns):
        raise ValueError("window roster")
    result = []
    for window in sorted(windows_ns):
        integer(window, 1, 7*86400*NS_SECOND)
        groups: dict[str, list[Classified]] = defaultdict(list)
        for row in rows:
            if as_of_ns-window < row.trade.event_ns <= as_of_ns and row.trade.known_ns <= as_of_ns:
                groups[row.trade.instrument].append(row)
        for instrument, group in sorted(groups.items()):
            off = [r for r in group if r.venue_class == "OFF_EXCHANGE"]
            lit = [r for r in group if r.venue_class == "LIT"]
            known = [r for r in off if r.side != "UNKNOWN"]
            off_volume = sum(r.trade.size for r in off)
            lit_volume = sum(r.trade.size for r in lit)
            counts: dict[str, int] = defaultdict(int)
            for r in off:
                counts[r.reason] += 1
            known_volume = sum(r.trade.size for r in known)
            signed = sum(r.trade.size*(1 if r.side == "BUY" else -1) for r in known)
            unknown = [r for r in group if r.venue_class == "UNKNOWN"]
            result.append({"instrument": instrument, "window_ns": window,
                           "off_exchange_volume": off_volume, "lit_volume": lit_volume,
                           "unmapped_class_volume": sum(r.trade.size for r in unknown),
                           "off_to_lit_observed_ratio": _fraction(off_volume, lit_volume),
                           "off_exchange_block_volume": sum(
                               r.trade.size for r in off if r.trade.size >= block_shares
                               or r.trade.size*r.trade.price_nano >= block_notional_usd*10**9),
                           "classified_off_exchange_volume": known_volume,
                           "classification_coverage": _fraction(known_volume, off_volume),
                           "estimated_signed_volume": signed if known_volume else None,
                           "signed_volume_identification_bounds": [
                               signed-(off_volume-known_volume), signed+(off_volume-known_volume)],
                           "classification_reasons": dict(sorted(counts.items())),
                           "buyer_identity": None, "directional_intent_verified": False})
    return result


def sweep_candidates(rows: tuple[Classified, ...], *, interval_ns: int,
                     min_venues: int) -> list[dict[str, Any]]:
    """Disjoint, fixed first-event anchored clusters; never assert ISO or common parent."""
    integer(interval_ns, 1, NS_SECOND)
    integer(min_venues, 2, 32)
    groups: dict[str, list[Classified]] = defaultdict(list)
    for row in rows:
        if row.venue_class == "OPTION_EXCHANGE":
            groups[row.trade.instrument].append(row)
    result = []
    for instrument, group in sorted(groups.items()):
        ordered = sorted(group, key=lambda r: (r.trade.event_ns, r.trade.identity))
        start = 0
        while start < len(ordered):
            stop = start+1
            while (stop < len(ordered)
                   and ordered[stop].trade.event_ns-ordered[start].trade.event_ns <= interval_ns):
                stop += 1
            cohort = ordered[start:stop]
            sides = {r.side for r in cohort}
            venues = {r.trade.venue for r in cohort}
            if len(venues) >= min_venues:
                result.append({"instrument": instrument, "first_event_ns": cohort[0].trade.event_ns,
                               "known_ns": max(r.trade.known_ns for r in cohort),
                               "venue_count": len(venues),
                               "contracts": sum(r.trade.size for r in cohort),
                               "side_candidate": next(iter(sides)) if len(sides) == 1 else "UNKNOWN",
                               "complex_or_unclassified": any(r.side == "UNKNOWN" for r in cohort),
                               "common_parent_verified": False, "iso_verified": False,
                               "hedge_status": "UNKNOWN"})
            start = stop
    return result
