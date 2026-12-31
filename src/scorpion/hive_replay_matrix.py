"""Bounded generated synthetic lifecycle matrix. No connectivity or execution."""
from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import asdict, dataclass, replace
from random import Random

from .hive_paper_audit import Action, Event, Intent, Observation, State, audit


@dataclass(frozen=True, slots=True)
class Fixture:
    intents: tuple[Intent, ...]
    events: tuple[Event, ...]
    snapshot: tuple[Observation, ...]


def fixture(seed: int, orders: int) -> Fixture:
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("invalid seed")
    if type(orders) is not int or not 1 <= orders <= 64:
        raise ValueError("invalid roster size")
    rng = Random(seed)
    intents: list[Intent] = []
    snapshot: list[Observation] = []
    queues: list[deque[tuple[Action, int]]] = []
    # Terminal facts are chosen before forming the event transcript.
    for index in range(orders):
        key = f"synthetic-{index}"
        quantity = rng.randint(2, 50)
        intents.append(Intent(key, quantity))
        kind = State.FILLED if index == 0 else rng.choice(
            (State.FILLED, State.CANCELLED, State.REJECTED),
        )
        if kind == State.FILLED:
            partial = rng.randint(1, quantity - 1)
            queue = [
                (Action.ACCEPT, 0), (Action.FILL, partial),
                (Action.FILL, quantity - partial),
            ]
            filled = quantity
        elif kind == State.CANCELLED:
            filled = rng.randint(1, quantity - 1)
            queue = [
                (Action.ACCEPT, 0), (Action.CANCEL_REQUEST, 0),
                (Action.FILL, filled), (Action.CANCEL_CONFIRMED, 0),
            ]
        else:
            filled = 0
            queue = [(Action.REJECT, 0)]
        snapshot.append(Observation(key, kind, filled))
        queues.append(deque(queue))
    events: list[Event] = []
    active = list(range(orders))
    while active:
        index = rng.choice(active)
        action, amount = queues[index].popleft()
        seq = len(events) + 1
        events.append(Event(seq, f"e-{seq}", intents[index].order_id, action, amount))
        if not queues[index]:
            active.remove(index)
    # Snapshot order intentionally differs from receipt order.
    rng.shuffle(snapshot)
    return Fixture(tuple(intents), tuple(events), tuple(snapshot))


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    sample: Fixture
    expected: str
    duplicates: int = 0


def cases(sample: Fixture) -> tuple[Case, ...]:
    events = sample.events
    first = events[0]
    last = events[-1]
    seq = len(events) + 1
    target = sample.intents[0]
    full_fill_index = next(
        i for i, e in enumerate(events)
        if e.order_id == target.order_id and e.action == Action.FILL
    )
    overfill = replace(events[full_fill_index], quantity=target.quantity + 1)
    broken = (*events[:full_fill_index], overfill, *events[full_fill_index + 1:])
    wrong = replace(sample.snapshot[0], filled=sample.snapshot[0].filled + 1)
    return (
        Case("baseline", sample, "MATCHED"),
        Case("exact_retry", replace(
            sample, events=(*events, replace(first, sequence=seq)),
        ), "MATCHED", 1),
        Case("receipt_gap", replace(sample, events=events[1:]), "SEQUENCE_GAP_OR_REORDER"),
        Case("snapshot_missing", replace(
            sample, snapshot=sample.snapshot[1:],
        ), "SNAPSHOT_ROSTER_MISMATCH"),
        Case("snapshot_disagreement", replace(
            sample, snapshot=(wrong, *sample.snapshot[1:]),
        ), "SNAPSHOT_STATE_MISMATCH"),
        Case("conflicting_retry", replace(sample, events=(
            *events, replace(first, sequence=seq, action=Action.FILL, quantity=1),
        )), "CONFLICTING_EVENT_ID"),
        Case("late_terminal_event", replace(sample, events=(
            *events, Event(seq, f"e-{seq}", last.order_id, Action.FILL, 1),
        )), "NEW_EVENT_AFTER_TERMINAL"),
        Case("overfill", replace(sample, events=broken), "OVERFILL"),
    )


@dataclass(frozen=True, slots=True)
class Result:
    seed: int
    case: str
    expected: str
    observed: str
    expected_duplicates: int
    observed_duplicates: int
    snapshot_matches: bool
    evidence_digest: str
    passed: bool


def evaluate(seed: int, case: Case) -> Result:
    sample = case.sample
    actual = audit(sample.intents, sample.events, sample.snapshot)
    matches = actual.observations == tuple(sorted(sample.snapshot, key=lambda x: x.order_id))
    expected_disposition = "MATCHED_SYNTHETIC" if case.expected == "MATCHED" else "BLOCKED"
    passed = (
        actual.reason == case.expected
        and actual.disposition == expected_disposition
        and actual.authority == "SYNTHETIC_REVIEW_ONLY"
        and actual.duplicates == case.duplicates
        and (case.expected != "MATCHED" or (matches and actual.processed == len(sample.events)))
    )
    return Result(
        seed, case.name, case.expected, actual.reason, case.duplicates,
        actual.duplicates, matches, actual.evidence_digest, passed,
    )


def run_matrix(seeds: int = 64, orders: int = 16) -> dict[str, object]:
    if type(seeds) is not int or not 1 <= seeds <= 256:
        raise ValueError("seed count out of bounds")
    if type(orders) is not int or not 1 <= orders <= 64:
        raise ValueError("roster size out of bounds")
    results: list[Result] = []
    receipts = 0
    for seed in range(seeds):
        for case in cases(fixture(seed, orders)):
            receipts += len(case.sample.events)
            results.append(evaluate(seed, case))
    rows = [asdict(result) for result in results]
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    passed = sum(result.passed for result in results)
    return {
        "schema": "hive-replay-matrix-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "seed_count": seeds,
        "orders_per_seed": orders,
        "candidate_event_rows": receipts,
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "results": rows,
        "evidence_digest": hashlib.sha256(encoded).hexdigest(),
    }


def main() -> None:
    report = run_matrix()
    print(json.dumps(report, sort_keys=True))
    if report["failed"] != 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
