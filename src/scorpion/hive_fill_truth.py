"""Read-only frozen-roster execution evidence reconciliation; no broker transport.

Two supplied observations must agree. This does not authenticate their origin.
Price units are integer micro-USD per share; option premiums have an explicit
100-share multiplier. Limit orders and whole units only; no futures.
No position, short-sale, margin or broker entitlement verification.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from itertools import permutations
from pathlib import Path
from typing import Any, Literal, cast

from .hive_fastlane_bundle import digest, read_report

MAX = 10**15
MAX_NS = 2**63 - 1
MAX_ROWS = 4096
Asset = Literal["EQUITY", "STANDARD_OPTION"]
Side = Literal["BUY", "SELL"]
Status = Literal["FILLED", "CANCELLED", "REJECTED", "EXPIRED"]


def _int(value: int, minimum: int = 0) -> bool:
    return type(value) is int and minimum <= value <= MAX


def _clock(value: int) -> bool:
    return type(value) is int and 1 <= value <= MAX_NS


def _account(value: str) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _id(value: str) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= 128
            and value.isascii() and value.isprintable() and value == value.strip())


@dataclass(frozen=True, slots=True)
class Intent:
    order_id: str
    instrument: str
    asset: Asset
    side: Side
    quantity: int
    reference: int
    limit: int
    decision_ns: int
    deadline_ns: int

    def __post_init__(self) -> None:
        if (not _id(self.order_id) or not _id(self.instrument)
                or self.asset not in ("EQUITY", "STANDARD_OPTION")
                or self.side not in ("BUY", "SELL")
                or not all(_int(x, 1) for x in (
                    self.quantity, self.reference, self.limit,
                )) or not _clock(self.decision_ns) or not _clock(self.deadline_ns)
                or self.decision_ns >= self.deadline_ns
                or self.quantity * max(self.reference, self.limit) * self.multiplier > MAX):
            raise ValueError("invalid frozen intent")

    @property
    def multiplier(self) -> int:
        return 100 if self.asset == "STANDARD_OPTION" else 1


@dataclass(frozen=True, slots=True)
class Fill:
    fill_id: str
    order_id: str
    instrument: str
    side: Side
    quantity: int
    price: int
    event_ns: int

    def __post_init__(self) -> None:
        if (not _id(self.fill_id) or not _id(self.order_id)
                or not _id(self.instrument) or self.side not in ("BUY", "SELL")
                or not all(_int(x, 1) for x in (self.quantity, self.price))
                or not _clock(self.event_ns)
                or self.quantity * self.price > MAX):
            raise ValueError("invalid fill")


@dataclass(frozen=True, slots=True)
class Terminal:
    order_id: str
    status: Status
    filled: int
    terminal_ns: int

    def __post_init__(self) -> None:
        if (not _id(self.order_id) or self.status not in (
                "FILLED", "CANCELLED", "REJECTED", "EXPIRED",
                ) or not _int(self.filled) or not _clock(self.terminal_ns)):
            raise ValueError("invalid terminal observation")


@dataclass(frozen=True, slots=True)
class Observation:
    account_pin: str
    source: Literal["NATIVE", "INDEPENDENT"]
    observed_ns: int
    fills: tuple[Fill, ...]
    terminal: tuple[Terminal, ...]

    def __post_init__(self) -> None:
        if (not _account(self.account_pin) or self.source not in ("NATIVE", "INDEPENDENT")
                or not _clock(self.observed_ns) or len(self.fills) > MAX_ROWS
                or len(self.terminal) > MAX_ROWS):
            raise ValueError("observation bound")


@dataclass(frozen=True, slots=True)
class Plan:
    account_pin: str
    data_class: Literal["SYNTHETIC", "DECLARED_PAPER"]
    frozen_ns: int
    close_ns: int
    max_observation_delay_ns: int
    intents: tuple[Intent, ...]

    def __post_init__(self) -> None:
        if (not _account(self.account_pin)
                or self.data_class not in ("SYNTHETIC", "DECLARED_PAPER")
                or not all(_clock(x) for x in (
                    self.frozen_ns, self.close_ns, self.max_observation_delay_ns,
                )) or not 1 <= len(self.intents) <= MAX_ROWS
                or self.close_ns <= self.frozen_ns
                or self.close_ns + self.max_observation_delay_ns > MAX_NS
                or len({x.order_id for x in self.intents}) != len(self.intents)
                or any(not self.frozen_ns <= x.decision_ns < x.deadline_ns <= self.close_ns
                       for x in self.intents)):
            raise ValueError("invalid frozen campaign")

    @property
    def pin(self) -> str:
        return digest(asdict(self))


def _pin(obs: Observation) -> str:
    return digest(asdict(obs))


def assess(plan: Plan, expected_plan: str, first: Observation, first_pin: str,
           second: Observation, second_pin: str) -> dict[str, object]:
    """Require complete terminal roster and matching per-fill identity and economics.

    Input pins bind supplied bytes semantically, not the source or the account.
    Fees and unfilled opportunity costs are not known and are never fabricated.
    """
    def report(reason: str, *, orders: int = 0, fills: int = 0,
               groups: dict[str, dict[str, int]] | None = None) -> dict[str, object]:
        body = {
            "schema": "hive-fill-truth-v1", "authority": "RESEARCH_REVIEW_ONLY",
            "data_class": plan.data_class, "plan_sha256": plan.pin,
            "native_sha256": _pin(first), "independent_sha256": _pin(second),
            "disposition": reason, "matched_orders": orders, "matched_fills": fills,
            "diagnostics": groups or {}, "source_authenticity_verified": False,
            "account_identity_verified": False, "fees_included": False,
            "unfilled_opportunity_cost_included": False,
            "authorizes_orders": False, "authorizes_training": False,
        }
        return {**body, "report_sha256": digest(body)}

    if expected_plan != plan.pin or first_pin != _pin(first) or second_pin != _pin(second):
        return report("PIN_MISMATCH")
    if (first.source != "NATIVE" or second.source != "INDEPENDENT"
            or first.account_pin != plan.account_pin or second.account_pin != plan.account_pin):
        return report("DECLARED_SOURCE_OR_ACCOUNT_MISMATCH")
    if any(not plan.close_ns <= o.observed_ns <= plan.close_ns + plan.max_observation_delay_ns
           for o in (first, second)):
        return report("OBSERVATION_WINDOW")
    declared = {x.order_id: x for x in plan.intents}
    for o in (first, second):
        if len({x.fill_id for x in o.fills}) != len(o.fills):
            return report("DUPLICATE_FILL")
        if len({x.order_id for x in o.terminal}) != len(o.terminal):
            return report("DUPLICATE_TERMINAL")
        if {x.order_id for x in o.terminal} != set(declared):
            return report("TERMINAL_ROSTER_MISMATCH")
        if any(x.order_id not in declared for x in o.fills):
            return report("UNKNOWN_FILL")
    left = {x.fill_id: x for x in first.fills}
    right = {x.fill_id: x for x in second.fills}
    terminal = {x.order_id: x for x in first.terminal}
    if left != right or terminal != {x.order_id: x for x in second.terminal}:
        return report("OBSERVERS_DISAGREE")

    quantities: Counter[str] = Counter()
    cost: Counter[str] = Counter()
    notional: Counter[str] = Counter()
    count: Counter[str] = Counter()
    latency: dict[str, list[int]] = defaultdict(list)
    for fill in left.values():
        intent = declared[fill.order_id]
        end = terminal[fill.order_id]
        if (fill.instrument, fill.side) != (intent.instrument, intent.side):
            return report("INSTRUMENT_OR_SIDE_MISMATCH")
        if not intent.decision_ns <= fill.event_ns <= min(intent.deadline_ns, end.terminal_ns):
            return report("FILL_OUTSIDE_WINDOW")
        if (intent.side == "BUY" and fill.price > intent.limit
                or intent.side == "SELL" and fill.price < intent.limit):
            return report("LIMIT_VIOLATION")
        units = fill.quantity * intent.multiplier
        if units * fill.price > MAX:
            return report("NOTIONAL_BOUND")
        quantities[intent.order_id] += fill.quantity
        signed = fill.price - intent.reference
        cost[intent.asset] += units * (signed if intent.side == "BUY" else -signed)
        notional[intent.asset] += units * intent.reference
        count[intent.asset] += 1
        latency[intent.asset].append(fill.event_ns - intent.decision_ns)

    groups: dict[str, dict[str, int]] = {}
    for oid, intent in declared.items():
        end = terminal[oid]
        total = quantities[oid]
        if not intent.decision_ns <= end.terminal_ns <= plan.close_ns:
            return report("TERMINAL_OUTSIDE_WINDOW")
        if (total != end.filled or total > intent.quantity
                or (end.status == "FILLED") != (total == intent.quantity)
                or (end.status == "REJECTED" and total != 0)):
            return report("QUANTITY_OR_STATUS_MISMATCH")
        group = groups.setdefault(intent.asset, {
            "orders": 0, "full_orders": 0, "partial_orders": 0, "zero_fill_orders": 0,
        })
        group["orders"] += 1
        group["full_orders" if total == intent.quantity else
              "partial_orders" if total else "zero_fill_orders"] += 1
    for asset, group in groups.items():
        group.update({
            "fill_events": count[asset], "reference_notional_microusd": notional[asset],
            "signed_price_difference_microusd": cost[asset],
        })
        if latency[asset]:
            group["maximum_decision_to_fill_ns"] = max(latency[asset])
    return report("MATCHED_DECLARED_FILLS" if left else "NO_FILL_EVIDENCE",
                  orders=len(declared), fills=len(left), groups=groups)


def synthetic_review() -> dict[str, object]:
    plan = Plan("1" * 64, "SYNTHETIC", 1, 100, 20, (
        Intent("A", "OPT1", "STANDARD_OPTION", "BUY", 2, 90, 110, 10, 70),
        Intent("B", "STOCK1", "EQUITY", "SELL", 3, 100, 90, 20, 80),
    ))
    fills = (Fill("f1", "A", "OPT1", "BUY", 1, 100, 30), Fill("f2", "B", "STOCK1", "SELL", 1, 95, 40),
             Fill("f3", "B", "STOCK1", "SELL", 2, 105, 50))
    ends = (Terminal("A", "CANCELLED", 1, 65), Terminal("B", "FILLED", 3, 60))
    baseline = Observation(plan.account_pin, "NATIVE", 105, fills, ends)
    independent = replace(baseline, source="INDEPENDENT")
    cases = rejected = failures = 0
    expected = assess(plan, plan.pin, baseline, _pin(baseline), independent, _pin(independent))
    groups = expected["diagnostics"]
    oracle = {
        "STANDARD_OPTION": {"orders": 1, "full_orders": 0, "partial_orders": 1,
                            "zero_fill_orders": 0, "fill_events": 1,
                            "reference_notional_microusd": 9000,
                            "signed_price_difference_microusd": 1000,
                            "maximum_decision_to_fill_ns": 20},
        "EQUITY": {"orders": 1, "full_orders": 1, "partial_orders": 0,
                   "zero_fill_orders": 0, "fill_events": 2,
                   "reference_notional_microusd": 300,
                   "signed_price_difference_microusd": -5,
                   "maximum_decision_to_fill_ns": 30},
    }
    failures += int(groups != oracle)
    for rows in permutations(fills):
        for terminal in permutations(ends):
            candidate = Observation(plan.account_pin, "INDEPENDENT", 106, rows, terminal)
            result = assess(plan, plan.pin, baseline, _pin(baseline), candidate, _pin(candidate))
            cases += 1
            failures += int(result["diagnostics"] != oracle
                            or result["disposition"] != expected["disposition"])
    for changed in (
        replace(independent, fills=fills[:-1]),
        replace(independent, fills=fills + (fills[0],)),
        replace(independent, fills=(replace(fills[0], price=101), *fills[1:])),
        replace(independent, terminal=ends[:-1]),
        replace(independent, observed_ns=121),
    ):
        result = assess(plan, plan.pin, baseline, _pin(baseline), changed, _pin(changed))
        accepted = result["disposition"] == "MATCHED_DECLARED_FILLS"
        rejected += int(not accepted)
        failures += int(accepted)
    body = {"schema": "hive-fill-truth-synthetic-v1", "valid_permutations": cases,
            "mutations_rejected": rejected, "failed": failures, "oracle": expected,
            "authority": "SYNTHETIC_REVIEW_ONLY", "authorizes_orders": False}
    return {**body, "report_sha256": digest(body)}


def _rows(value: Any, kind: type[Intent] | type[Fill] | type[Terminal]) -> tuple[Any, ...]:
    if not isinstance(value, list) or len(value) > MAX_ROWS:
        raise ValueError("invalid input rows")
    return tuple(kind(**row) for row in value)


def load_plan(path: Path) -> Plan:
    body = cast(dict[str, Any], read_report(path))
    return Plan(**{**body, "intents": _rows(body["intents"], Intent)})


def load_observation(path: Path) -> Observation:
    body = cast(dict[str, Any], read_report(path))
    return Observation(**{**body, "fills": _rows(body["fills"], Fill),
                          "terminal": _rows(body["terminal"], Terminal)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command")
    review = sub.add_parser("review")
    for name in ("plan", "native", "independent"):
        review.add_argument("--" + name, type=Path, required=True)
        review.add_argument("--" + name + "-pin", required=True)
    args = parser.parse_args()
    try:
        if args.command == "review":
            result = assess(load_plan(args.plan), args.plan_pin,
                            load_observation(args.native), args.native_pin,
                            load_observation(args.independent), args.independent_pin)
            success = result["disposition"] == "MATCHED_DECLARED_FILLS"
        else:
            result = synthetic_review()
            success = result["failed"] == 0
        print(json.dumps(result, sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        print("FILL_TRUTH_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None
    raise SystemExit(0 if success else 1)


if __name__ == "__main__":
    main()
