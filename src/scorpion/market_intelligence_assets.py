"""Offline, point-in-time research asset pipeline; no trading or data acquisition.

All prices are integer micro-USD per quoted unit, not exchange ticks. Economic
marks are conservative bid/ask counterfactuals, never actual fills or alpha.
Inputs are independently byte-pinned by the caller, not authenticated here.
"""
from __future__ import annotations

import argparse
import hashlib
import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from .basilisk_learning_yield import Trial, compare
from .execution_meta_labels import _fields, _unique_json
from .institutional_evidence_vault import _read
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

MARKETS = frozenset({"EQUITY", "FUTURE", "OPTION"})
REGIMES = frozenset({"TREND", "RANGE", "STRESS", "UNKNOWN"})
DELAYS = (0, 1000, 5000)
CLIPS = (1, 2, 4)
MAX_STUDIES = 2000
MAX_QUOTES = 100_000
MAX_MS = 4_102_444_800_000
MIN_GROUP = 5
BOUND = 10**12


def integer(value: object, low: int = 0, high: int = BOUND) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("bounded integer required")
    return value


def opaque(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("opaque pseudonym required")
    return value


def digest(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("digest required")
    return value


@dataclass(frozen=True, slots=True)
class Study:
    identity: str
    strategy: str
    caller: str
    instrument: str
    market: str
    regime: str
    regime_ms: int
    known_ms: int
    exit_ms: int
    direction: int
    quantity: int
    multiplier: int
    fee_per_unit_micro: int
    pair: str | None

    def __post_init__(self) -> None:
        for value in (self.identity, self.strategy, self.caller, self.instrument):
            opaque(value)
        if self.pair is not None:
            opaque(self.pair)
        if self.market not in MARKETS or self.regime not in REGIMES:
            raise ValueError("market or regime scope")
        integer(self.known_ms, 1, MAX_MS)
        integer(self.regime_ms, 1, self.known_ms)
        integer(self.exit_ms, self.known_ms+1, min(MAX_MS, self.known_ms+86_400_000))
        if type(self.direction) is not int or self.direction not in (-1, 1):
            raise ValueError("direction")
        integer(self.quantity, 1, 100_000)
        integer(self.multiplier, 1, 100_000)
        integer(self.fee_per_unit_micro, 0, 100_000_000)


@dataclass(frozen=True, slots=True)
class Quote:
    instrument: str
    event_ms: int
    receipt_ms: int
    bid_micro: int
    ask_micro: int
    bid_size: int
    ask_size: int

    def __post_init__(self) -> None:
        opaque(self.instrument)
        integer(self.event_ms, 1, MAX_MS)
        integer(self.receipt_ms, self.event_ms, MAX_MS)
        integer(self.bid_micro, 1, BOUND)
        integer(self.ask_micro, self.bid_micro, BOUND)
        integer(self.bid_size, 0, 10_000_000)
        integer(self.ask_size, 0, 10_000_000)

    @property
    def economy(self) -> tuple[int, int, int, int]:
        return self.bid_micro, self.ask_micro, self.bid_size, self.ask_size


class QuoteIndex:
    """Receipt-ordered prefix maxima, including conflicting equal-event timestamps.

    A late old quote cannot displace a newer event; a conflicting same-event
    revision makes the prefix unknown until strictly newer event evidence exists.
    Lookup uses bisect rather than rescanning the tape for every experiment.
    """

    def __init__(self, quotes: tuple[Quote, ...], *, as_of: int) -> None:
        self.as_of = integer(as_of, 1, MAX_MS)
        if len(quotes) > MAX_QUOTES:
            raise ValueError("quote bound")
        groups: dict[str, list[Quote]] = defaultdict(list)
        for quote in quotes:
            if quote.receipt_ms > as_of:
                raise ValueError("future receipt outside research cutoff")
            groups[quote.instrument].append(quote)
        self.series: dict[str, tuple[list[int], list[Quote | None]]] = {}
        for instrument, group in groups.items():
            clocks: list[int] = []
            snapshots: list[Quote | None] = []
            best: Quote | None = None
            conflict = False
            for q in sorted(group, key=lambda row: (row.receipt_ms, row.event_ms, row.economy)):
                if best is None or q.event_ms > best.event_ms:
                    best, conflict = q, False
                elif q.event_ms == best.event_ms and q.economy != best.economy:
                    conflict = True
                # All receipts exactly at cutoff are included by bisect_right.
                clocks.append(q.receipt_ms)
                snapshots.append(None if conflict else best)
            self.series[instrument] = clocks, snapshots

    def at(self, instrument: str, cutoff: int, max_age: int) -> Quote | None:
        integer(cutoff, 1, self.as_of)
        integer(max_age, 1, 60_000)
        indexed = self.series.get(instrument)
        if indexed is None:
            return None
        clocks, snapshots = indexed
        i = bisect_right(clocks, cutoff)-1
        if i < 0:
            return None
        selected = snapshots[i]
        if selected is None or cutoff-selected.event_ms > max_age:
            return None
        return selected


@dataclass(frozen=True, slots=True)
class Mark:
    status: str
    mark_micro: int | None = None
    mark_bps: int | None = None


def mark(study: Study, index: QuoteIndex, *, as_of: int, max_age: int,
         delay: int, clip: int, haircut_bps: int) -> Mark:
    """Conservative displayed-size screen and normalized mark; no queue/market-impact claim."""
    if as_of != index.as_of:
        raise ValueError("mark/index cutoff mismatch")
    integer(delay, 0, 86_400_000)
    integer(clip, 1, 100)
    integer(haircut_bps, 1, 10_000)
    integer(max_age, 1, 60_000)
    at = study.known_ms+delay
    if at >= study.exit_ms:
        return Mark("INAPPLICABLE_DELAY")
    if study.exit_ms > as_of:
        return Mark("PENDING_EXIT")
    entry = index.at(study.instrument, at, max_age)
    exit_ = index.at(study.instrument, study.exit_ms, max_age)
    if entry is None or exit_ is None:
        return Mark("MISSING_OR_CONFLICTING_QUOTE")
    if study.direction == 1:
        begin, end, available = entry.ask_micro, exit_.bid_micro, min(
            entry.ask_size, exit_.bid_size,
        )
    else:
        begin, end, available = entry.bid_micro, exit_.ask_micro, min(
            entry.bid_size, exit_.ask_size,
        )
    qty = study.quantity*clip
    if qty > available*haircut_bps//10_000:
        return Mark("DISPLAYED_DEPTH_INSUFFICIENT")
    # Fee is a declared U.S. micro-dollar round-trip cost per contract/share.
    gross = study.direction*(end-begin)*study.multiplier
    net = gross-study.fee_per_unit_micro
    # Floor even negative bps: never round an adverse mark up toward zero.
    return Mark("QUOTE_MARK_ONLY", net*qty, net*10_000//(begin*study.multiplier))


def _mean(values: list[int]) -> dict[str, int] | None:
    if not values:
        return None
    value = Fraction(sum(values), len(values))
    return {"numerator": value.numerator, "denominator": value.denominator}


def _summary(marks: list[Mark]) -> dict[str, object]:
    known = [m.mark_bps for m in marks if m.mark_bps is not None]
    total = len(marks)
    # Never advertise complete-case averages or sign rates as fixed-cohort results.
    eligible = total >= MIN_GROUP and len(known) == total
    return {"total": total, "known": len(known), "unknown": total-len(known),
            "mean_bps": _mean(known) if eligible else None,
            "positive_count": sum(x > 0 for x in known) if eligible else None,
            "status": "COMPLETE_DESCRIPTIVE" if eligible else "INSUFFICIENT_OR_INCOMPLETE"}


def _difference(a: list[Mark], b: list[Mark], *, paired: bool) -> dict[str, object]:
    if paired and len(a) != len(b):
        raise ValueError("paired roster conflict")
    one = [m.mark_bps for m in a if m.mark_bps is not None]
    two = [m.mark_bps for m in b if m.mark_bps is not None]
    matched = len(a) >= MIN_GROUP and len(b) >= MIN_GROUP
    complete = matched and len(one) == len(a) and len(two) == len(b)
    delta = Fraction(sum(two), len(two))-Fraction(sum(one), len(one)) if complete else None
    return {"baseline_total": len(a), "comparison_total": len(b),
            "baseline_known": len(one), "comparison_known": len(two),
            "paired_scope": paired, "delta_bps": None if delta is None else {
                "numerator": delta.numerator, "denominator": delta.denominator,
            }, "status": "COMPLETE_DESCRIPTIVE" if complete else "INSUFFICIENT_OR_INCOMPLETE"}


def _trial(value: dict[str, Any]) -> Trial:
    _fields(value, {"identity", "domain", "baseline_cost", "candidate_cost",
                    "baseline_success", "candidate_success"})
    opaque(value["identity"])
    if value["domain"] not in MARKETS:
        raise ValueError("research trial domain")
    return Trial(**value)


def _plan(plan: dict[str, Any]) -> tuple[tuple[Study, ...], tuple[Trial, ...]]:
    _fields(plan, {"schema", "authority", "data_class", "registered_ms", "split_ms",
                   "max_quote_age_ms", "studies", "research_trials"})
    if (plan["schema"], plan["authority"]) != ("scorpion.market-study-plan.v1", "RESEARCH_ONLY"):
        raise ValueError("plan authority")
    if plan["data_class"] not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("source classification")
    registered = integer(plan["registered_ms"], 1, MAX_MS)
    integer(plan["split_ms"], 1, MAX_MS)
    integer(plan["max_quote_age_ms"], 1, 60_000)
    rows = plan["studies"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_STUDIES:
        raise ValueError("study roster bound")
    studies = tuple(Study(**row) for row in rows)
    if len({s.identity for s in studies}) != len(studies):
        raise ValueError("duplicate study")
    if plan["data_class"] == "DECLARED_PROSPECTIVE" and any(
        registered > s.known_ms for s in studies
    ):
        raise ValueError("prospective declaration postdates decision")
    # A pseudonymous instrument cannot silently change its market or contract multiplier.
    mapping: dict[str, tuple[str, int]] = {}
    for s in studies:
        if mapping.setdefault(s.instrument, (s.market, s.multiplier)) != (s.market, s.multiplier):
            raise ValueError("instrument definition drift")
    raw_trials = plan["research_trials"]
    if not isinstance(raw_trials, list) or len(raw_trials) > MAX_STUDIES:
        raise ValueError("trial roster bound")
    trials = tuple(_trial(row) for row in raw_trials)
    return studies, trials


def analyze(plan: dict[str, Any], tape: dict[str, Any], *, plan_pin: str,
            tape_pin: str, as_of: int) -> dict[str, Any]:
    """Compute the seven internal asset projections from one fixed roster."""
    digest(plan_pin)
    digest(tape_pin)
    integer(as_of, 1, MAX_MS)
    studies, trials = _plan(plan)
    if plan["registered_ms"] > as_of:
        raise ValueError("plan not available at analysis cutoff")
    _fields(tape, {"schema", "authority", "quotes"})
    if (tape["schema"], tape["authority"]) != ("scorpion.market-quote-tape.v1", "RESEARCH_ONLY"):
        raise ValueError("tape scope")
    if not isinstance(tape["quotes"], list) or len(tape["quotes"]) > MAX_QUOTES:
        raise ValueError("tape roster bound")
    quotes = tuple(Quote(**row) for row in tape["quotes"])
    instruments = {s.instrument for s in studies}
    if any(q.instrument not in instruments for q in quotes):
        raise ValueError("foreign quote instrument")
    index = QuoteIndex(quotes, as_of=as_of)
    age = plan["max_quote_age_ms"]
    baseline: dict[str, Mark] = {}
    archive: list[dict[str, Any]] = []
    delay_marks: dict[int, list[Mark]] = defaultdict(list)
    capacity_marks: dict[int, list[Mark]] = defaultdict(list)
    strategies: dict[tuple[str, str, str], tuple[list[Mark], list[Mark]]] = {}
    callers: dict[tuple[str, str, str], list[Mark]] = defaultdict(list)
    caller_delayed: dict[tuple[str, str, str], list[Mark]] = defaultdict(list)
    pairs: dict[str, list[Study]] = defaultdict(list)
    for s in sorted(studies, key=lambda row: row.identity):
        delays = {d: mark(s, index, as_of=as_of, max_age=age, delay=d, clip=1,
                          haircut_bps=10_000) for d in DELAYS}
        capacity = {c: mark(s, index, as_of=as_of, max_age=age, delay=0, clip=c,
                            haircut_bps=5000) for c in CLIPS}
        base = delays[0]
        baseline[s.identity] = base
        for d, value in delays.items():
            delay_marks[d].append(value)
        for c, value in capacity.items():
            capacity_marks[c].append(value)
        key = (s.strategy, s.market, s.regime)
        early, late = strategies.setdefault(key, ([], []))
        (early if s.known_ms < plan["split_ms"] else late).append(base)
        caller_key = (s.caller, s.market, s.regime)
        callers[caller_key].append(base)
        caller_delayed[caller_key].append(delays[1000])
        if s.pair is not None:
            pairs[s.pair].append(s)
        archive.append({"study": s.identity, "strategy": s.strategy, "caller": s.caller,
                        "market": s.market, "regime": s.regime,
                        "known_ms": s.known_ms, "exit_ms": s.exit_ms,
                        "baseline": base, "delays": delays, "capacity": capacity})
    transfer: dict[tuple[str, str], tuple[list[Mark], list[Mark]]] = {}
    for pair in pairs.values():
        if len(pair) != 2:
            raise ValueError("pair roster requires exactly two predeclared studies")
        a, b = sorted(pair, key=lambda x: x.market)
        if (a.market == b.market or (a.strategy, a.regime, a.direction, a.known_ms, a.exit_ms)
                != (b.strategy, b.regime, b.direction, b.known_ms, b.exit_ms)):
            raise ValueError("incomparable cross-market pair")
        left, right = transfer.setdefault((a.market, b.market), ([], []))
        left.append(baseline[a.identity])
        right.append(baseline[b.identity])
    yield_rows = []
    for result in compare(trials) if trials else ():
        yield_rows.append({
            "domain": result.domain, "pairs": result.pairs,
            "baseline_yield": {"numerator": result.baseline_yield.numerator,
                               "denominator": result.baseline_yield.denominator},
            "candidate_yield": {"numerator": result.candidate_yield.numerator,
                                "denominator": result.candidate_yield.denominator},
            "paired_success_delta": result.paired_success_delta,
            "cost_saved": result.cost_saved, "regressions": result.regressions,
        })
    report: dict[str, Any] = {
        "schema": "scorpion.market-intelligence-assets.v1", "authority": "RESEARCH_ONLY",
        "data_class": plan["data_class"], "as_of_ms": as_of, "plan_sha256": plan_pin,
        "tape_sha256": tape_pin, "canonical_plan_sha256": stable_hash(plan),
        "canonical_tape_sha256": stable_hash(tape), "study_count": len(studies),
        "memory": archive,
        "decay": [{"strategy": k[0], "market": k[1], "regime": k[2],
                   **_difference(a, b, paired=False)} for k, (a, b) in sorted(strategies.items())],
        "counterfactual": [{"delay_ms": d, **_difference(delay_marks[0], delay_marks[d],
                                                        paired=True)} for d in DELAYS],
        "caller_fingerprints": [
            {"caller": key[0], "market": key[1], "regime": key[2],
             "baseline": _summary(marks),
             "one_second_delta": _difference(marks, caller_delayed[key], paired=True)}
            for key, marks in sorted(callers.items())
        ],
        "capacity": [{"clip": c, "displayed_depth_haircut_bps": 5000,
                      **_summary(capacity_marks[c])} for c in CLIPS],
        "transfer": [{"baseline_market": k[0], "comparison_market": k[1],
                      **_difference(a, b, paired=True)}
                     for k, (a, b) in sorted(transfer.items())],
        "research_economics": yield_rows, "research_trial_ids": sorted(t.identity for t in trials),
        "source_authenticity_verified": False, "certifies_performance": False,
        "certifies_capacity": False, "certifies_causal_transfer": False,
        "authorizes_orders": False, "authorizes_promotion": False,
        "authorizes_data_redistribution": False,
    }
    # Normalize dataclasses and numeric dict keys for immutable on-disk serialization.
    normalized = _unique_json(canonical_json(report).encode())
    return {**normalized, "report_sha256": stable_hash(normalized)}


def verify_report(report: dict[str, Any]) -> None:
    """Check byte-independent report integrity and non-authorities, not source custody."""
    if (report.get("schema"), report.get("authority")) != (
        "scorpion.market-intelligence-assets.v1", "RESEARCH_ONLY",
    ):
        raise ValueError("report scope")
    for name in ("source_authenticity_verified", "certifies_performance", "certifies_capacity",
                 "certifies_causal_transfer", "authorizes_orders", "authorizes_promotion",
                 "authorizes_data_redistribution"):
        if report.get(name) is not False:
            raise ValueError("report authority mismatch")
    pin = digest(report.get("report_sha256"))
    if stable_hash({k: v for k, v in report.items() if k != "report_sha256"}) != pin:
        raise ValueError("report integrity mismatch")
    rows = report.get("memory")
    if not isinstance(rows, list) or len(rows) != integer(report.get("study_count"), 1, MAX_STUDIES):
        raise ValueError("report roster mismatch")
    if len({opaque(row["study"]) for row in rows}) != len(rows):
        raise ValueError("duplicate study report")
    trials = report.get("research_trial_ids")
    if not isinstance(trials, list) or len(trials) > MAX_STUDIES:
        raise ValueError("report research trial roster")
    if [opaque(x) for x in trials] != sorted(set(trials)):
        raise ValueError("duplicate or unordered research trial report")
    integer(report.get("as_of_ms"), 1, MAX_MS)
    for name in ("plan_sha256", "tape_sha256", "canonical_plan_sha256", "canonical_tape_sha256"):
        digest(report.get(name))


def pinned(path: Path, pin: str, limit: int) -> dict[str, Any]:
    raw = _read(path, limit, private=True)
    if hashlib.sha256(raw).hexdigest() != digest(pin):
        raise ValueError("source byte pin mismatch")
    return _unique_json(raw)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("plan", "tape"):
        parser.add_argument("--"+label, type=Path, required=True)
        parser.add_argument("--"+label+"-sha256", required=True)
    parser.add_argument("--as-of-ms", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = analyze(pinned(args.plan, args.plan_sha256, 4 << 20),
                         pinned(args.tape, args.tape_sha256, 32 << 20),
                         plan_pin=args.plan_sha256, tape_pin=args.tape_sha256,
                         as_of=args.as_of_ms)
        publish_private_artifact(args.out, canonical_json(report).encode(), limit=16 << 20)
        print(canonical_json({"status": "RESEARCH_REPORT_WRITTEN",
                              "report_sha256": report["report_sha256"],
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"RESEARCH_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
