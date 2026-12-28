"""Anonymous market DNA and descriptive impact/recovery observations.

Only frozen nonoverlapping windows are admitted. Features use the end-of-window
knowledge cutoff; subsequent marks use each separately declared horizon cutoff.
No named counterparty attribution, causal impact, or inferred executions.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .institutional_filings import MAX_NS
from .institutional_flow import NS_SECOND, Print, Quote, classify, symbol
from .market_intelligence_assets import integer, opaque
from .provenance import stable_hash

MAX_WINDOWS = 2048
MAX_ROWS = 100_000
HORIZONS = (1*NS_SECOND, 5*NS_SECOND, 60*NS_SECOND)


def ratio(n: int, d: int) -> dict[str, int] | None:
    if not d:
        return None
    value = Fraction(n, d)
    return {"numerator": value.numerator, "denominator": value.denominator}


def quantiles(values: list[int]) -> dict[str, int] | None:
    """Nearest-rank integer empirical quantiles, no interpolation."""
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    return {name: ordered[(p*n+99)//100-1] for name, p in (
        ("p10", 10), ("p50", 50), ("p90", 90), ("p99", 99))}


@dataclass(frozen=True, slots=True)
class Window:
    identity: str
    instrument: str
    leakage_group: str
    start_ns: int
    end_ns: int

    def __post_init__(self) -> None:
        opaque(self.identity)
        symbol(self.instrument)
        opaque(self.leakage_group)
        integer(self.start_ns, 1, MAX_NS)
        integer(self.end_ns, self.start_ns+1, min(MAX_NS, self.start_ns+86400*NS_SECOND))


class AsOfQuotes:
    """A point-in-time index for one instrument, explicit conflicting latest quote."""

    def __init__(self, quotes: tuple[Quote, ...]) -> None:
        if len(quotes) > MAX_ROWS:
            raise ValueError("quotes bound")
        self.rows = sorted(quotes, key=lambda q: (q.known_ns, q.event_ns, q.bid_nano, q.ask_nano))
        self.receipts = [q.known_ns for q in self.rows]

    def at(self, cutoff: int, age: int) -> Quote | None:
        i = bisect_right(self.receipts, cutoff)
        best: Quote | None = None
        conflict = False
        # Use knowledge time to bound candidates, event time to choose the
        # latest available market state. A late old quote cannot supersede it.
        j = i-1
        while j >= 0:
            q = self.rows[j]
            if q.known_ns < cutoff-age:
                break
            if q.event_ns >= cutoff-age:
                if best is None or q.event_ns > best.event_ns:
                    best, conflict = q, False
                elif q.event_ns == best.event_ns and (
                    q.bid_nano, q.ask_nano, q.bid_size, q.ask_size
                ) != (best.bid_nano, best.ask_nano, best.bid_size, best.ask_size):
                    conflict = True
            j -= 1
        if best is None or conflict or best.bid_nano >= best.ask_nano:
            return None
        return best


def _bps(before: int, after: int) -> int:
    return (after-before)*10_000//before


def _features(trades: tuple[Any, ...]) -> dict[str, Any]:
    totals: dict[str, int] = defaultdict(int)
    sides: dict[str, int] = defaultdict(int)
    sizes, delays = [], []
    stamps = []
    venues = set()
    for item in trades:
        trade = item.trade
        totals[item.venue_class] += trade.size
        sides[item.side] += trade.size
        sizes.append(trade.size)
        delays.append(trade.known_ns-trade.event_ns)
        stamps.append(trade.known_ns)
        venues.add(trade.venue)
    times = sorted(stamps)
    gaps = [b-a for a, b in zip(times, times[1:], strict=False)]
    total = sum(totals.values())
    known = sides["BUY"]+sides["SELL"]
    signed = sides["BUY"]-sides["SELL"]
    return {"observed_prints": len(trades), "observed_volume": total,
            "venue_classes": dict(sorted(totals.items())), "venue_count": len(venues),
            "classified_share": ratio(known, total),
            "off_exchange_share": ratio(totals["OFF_EXCHANGE"], total),
            "estimated_signed_share": ratio(signed, known),
            "signed_volume_bounds": [signed-(total-known), signed+(total-known)],
            "print_size_quantiles": quantiles(sizes), "receipt_delay_ns": quantiles(delays),
            "interarrival_ns": quantiles(gaps), "parent_order_verified": False}


def analyze_windows(windows: tuple[Window, ...], prints: tuple[Print, ...], quotes: tuple[Quote, ...],
                    *, venue_map: dict[str, str], as_of_ns: int,
                    quote_age_ns: int, report_delay_ns: int, data_class: str) -> dict[str, Any]:
    integer(as_of_ns, 1, MAX_NS)
    if data_class not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("atlas data class")
    integer(quote_age_ns, 1, 60*NS_SECOND)
    integer(report_delay_ns, 1, 60*NS_SECOND)
    if not windows or len(windows) > MAX_WINDOWS or len(prints)+len(quotes) > MAX_ROWS:
        raise ValueError("atlas input bound")
    if len({w.identity for w in windows}) != len(windows):
        raise ValueError("duplicate window")
    # No repeated observation windows or outcome horizons, even under a new ID.
    by_instrument: dict[str, list[Window]] = defaultdict(list)
    by_group: dict[str, list[Window]] = defaultdict(list)
    for w in windows:
        if w.end_ns+max(HORIZONS) > as_of_ns:
            raise ValueError("window outcome horizon not elapsed")
        by_instrument[w.instrument].append(w)
        by_group[w.leakage_group].append(w)
    for group in (*by_instrument.values(), *by_group.values()):
        ordered = sorted(group, key=lambda w: w.start_ns)
        for left, right in zip(ordered, ordered[1:], strict=False):
            if right.start_ns <= left.end_ns+max(HORIZONS):
                raise ValueError("overlapping window or outcome horizon")
    print_groups: dict[str, list[Print]] = defaultdict(list)
    quote_groups: dict[str, list[Quote]] = defaultdict(list)
    for t in prints:
        if t.instrument not in by_instrument:
            raise ValueError("undeclared print instrument")
        print_groups[t.instrument].append(t)
    for q in quotes:
        if q.instrument not in by_instrument:
            raise ValueError("undeclared quote instrument")
        quote_groups[q.instrument].append(q)
    print_times = {}
    quote_times = {}
    for instrument in by_instrument:
        print_groups[instrument].sort(key=lambda item: item.event_ns)
        quote_groups[instrument].sort(key=lambda item: item.event_ns)
        print_times[instrument] = [item.event_ns for item in print_groups[instrument]]
        quote_times[instrument] = [item.event_ns for item in quote_groups[instrument]]
    result = []
    cohorts: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    counts: dict[str, int] = defaultdict(int)
    groups: dict[str, set[str]] = defaultdict(set)
    for w in sorted(windows, key=lambda x: (x.instrument, x.start_ns)):
        # Include correction records for original window events only. Include
        # pre-window quotes for the join but never post-window receipt.
        pt, qt = print_times[w.instrument], quote_times[w.instrument]
        selected = tuple(print_groups[w.instrument][bisect_left(pt, w.start_ns):
                                                    bisect_right(pt, w.end_ns)])
        lower = w.start_ns-max(quote_age_ns, report_delay_ns)
        upper = w.end_ns+max(HORIZONS)
        history = tuple(quote_groups[w.instrument][bisect_left(qt, lower):bisect_right(qt, upper)])
        rows = classify(selected, history, venue_map=venue_map, as_of_ns=w.end_ns,
                        max_quote_age_ns=quote_age_ns, max_report_delay_ns=report_delay_ns)
        features = _features(rows)
        known = sum(t.trade.size for t in rows if t.side != "UNKNOWN")
        signed = sum(t.trade.size*(1 if t.side == "BUY" else -1)
                     for t in rows if t.side != "UNKNOWN")
        total = features["observed_volume"]
        # Require >=80% directional classification and nonzero net direction.
        # This is estimated signed flow, never institutional intent.
        direction = (None if not total or known*5 < total*4 or signed == 0
                     else (1 if signed > 0 else -1))
        cohort = "UNKNOWN" if direction is None else ("POSITIVE" if direction == 1 else "NEGATIVE")
        counts[cohort] += 1
        groups[cohort].add(w.leakage_group)
        index = AsOfQuotes(history)
        start, end = index.at(w.start_ns, quote_age_ns), index.at(w.end_ns, quote_age_ns)
        before = None if start is None else start.bid_nano+start.ask_nano
        base = None if end is None else end.bid_nano+end.ask_nano
        initial = None if before is None or base is None else _bps(before, base)
        marks = []
        for horizon in HORIZONS:
            after = index.at(w.end_ns+horizon, quote_age_ns)
            move = (None if after is None or base is None
                    else _bps(base, after.bid_nano+after.ask_nano))
            signed_move = None if move is None or direction is None else direction*move
            if signed_move is not None:
                cohorts[cohort][horizon].append(signed_move)
            # Recovery toward starting midpoint (not causal recovery). Null
            # when baseline has no displacement or horizon quote is absent.
            recovery = None
            if before is not None and base is not None and before != base and after is not None:
                recovery = ratio(abs(base-before)-abs(after.bid_nano+after.ask_nano-before),
                                 abs(base-before))
            marks.append({"horizon_ns": horizon, "midpoint_change_bps": move,
                          "signed_followthrough_bps": signed_move, "recovery_fraction": recovery})
        # Visible source digest uses raw eligible input, not policy or derived features.
        visible = stable_hash({"prints": sorted((t for t in selected if t.known_ns <= w.end_ns),
                                                key=lambda t: (t.identity, t.revision)),
                               "quotes": sorted((q for q in history if q.known_ns <= w.end_ns),
                                                key=stable_hash)})
        result.append({"window": w.identity, "instrument": w.instrument,
                       "leakage_group": w.leakage_group, "start_ns": w.start_ns, "end_ns": w.end_ns,
                       "outcome_end_ns": w.end_ns+max(HORIZONS), "source_sha256": visible,
                       "fingerprint": features, "estimated_direction": direction,
                       "within_window_midpoint_change_bps": initial, "observed_markouts": marks})
    summaries = []
    for cohort, count in sorted(counts.items()):
        for horizon in HORIZONS:
            values = cohorts[cohort][horizon]
            summaries.append({"cohort": cohort, "horizon_ns": horizon, "windows": count,
                              "known": len(values), "unknown": count-len(values),
                              "declared_groups": len(groups[cohort]),
                              "signed_markout_quantiles": quantiles(values) if len(values) >= 5
                              and len(groups[cohort]) >= 5 and len(values) == count else None})
    report = {"schema": "scorpion.institutional-evidence-atlas.v1", "authority": "RESEARCH_ONLY",
              "as_of_ns": as_of_ns, "data_class": data_class, "windows": result, "cohorts": summaries,
              "causal_impact_verified": False, "source_authenticity_verified": False,
              "coverage_complete": False, "authorizes_orders": False,
              "certifies_performance": False, "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}
