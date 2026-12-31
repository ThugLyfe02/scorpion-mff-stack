"""Exhaustive bounded cross-order synthetic interleavings and fault witnesses."""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .hive_fastlane_bundle import canonical, read_report
from .hive_lifecycle_modelcheck import QUANTITIES, Word, events, language
from .hive_paper_audit import Audit, Event, Intent, Observation, State, audit

type AuditFn = Callable[[tuple[Intent, ...], tuple[Event, ...], tuple[Observation, ...]], Audit]
MAX_WITNESSES = 16
TERMINAL = frozenset({State.FILLED, State.CANCELLED, State.REJECTED})


@dataclass(frozen=True, slots=True)
class Case:
    variant: str
    intents: tuple[Intent, ...]
    events: tuple[Event, ...]
    snapshot: tuple[Observation, ...]
    expected: tuple[Observation, ...]
    reason: str
    processed: int
    duplicates: int = 0


def interleavings(left: Word, right: Word) -> Iterator[tuple[Event, ...]]:
    """All order-preserving shuffles, with unique globally scoped event IDs."""
    a = events(left)
    b = events(right)
    size = len(a) + len(b)
    for positions in itertools.combinations(range(size), len(a)):
        selected = set(positions)
        ai = iter(a)
        bi = iter(b)
        yield tuple(
            replace(
                next(ai) if i in selected else next(bi),
                sequence=i + 1, event_id=f"event-{i + 1}",
                order_id="alpha" if i in selected else "beta",
            )
            for i in range(size)
        )


def cases() -> Iterator[Case]:
    """Expected states are the independent product of two valid languages."""
    for left_q, right_q in itertools.product(QUANTITIES, repeat=2):
        intents = (Intent("alpha", left_q), Intent("beta", right_q))
        for (left, a), (right, b) in itertools.product(
            sorted(language(left_q).items()), sorted(language(right_q).items()),
        ):
            expected = (Observation("alpha", a.state, a.filled),
                        Observation("beta", b.state, b.filled))
            complete = all(o.state in TERMINAL for o in expected)
            reason = "MATCHED" if complete else "UNRESOLVED_ORDER"
            for stream in interleavings(left, right):
                n = len(stream)
                base = Case("base", intents, stream, expected, expected, reason, n)
                yield base
                yield replace(base, variant="reverse_rosters",
                              intents=intents[::-1], snapshot=expected[::-1])
                if stream:
                    retry = replace(stream[0], sequence=n + 1)
                    yield replace(base, variant="exact_retry", events=(*stream, retry),
                                  processed=n + 1, duplicates=1)
                    # Event identifiers are global, not scoped by order. Reusing
                    # a receipt ID for another order must block even after terminal.
                    collision = replace(retry, order_id=(
                        "beta" if retry.order_id == "alpha" else "alpha"
                    ))
                    yield replace(base, variant="cross_order_collision",
                                  events=(*stream, collision), reason="CONFLICTING_EVENT_ID")
                if complete:
                    yield replace(base, variant="missing_snapshot", snapshot=expected[:1],
                                  reason="SNAPSHOT_ROSTER_MISMATCH")
                    wrong = replace(expected[1], filled=expected[1].filled + 1)
                    yield replace(base, variant="wrong_snapshot", snapshot=(expected[0], wrong),
                                  reason="SNAPSHOT_STATE_MISMATCH")


def matches(case: Case, actual: Audit) -> bool:
    return (
        actual.reason == case.reason and actual.processed == case.processed
        and actual.duplicates == case.duplicates and actual.observations == case.expected
        and actual.authority == "SYNTHETIC_REVIEW_ONLY"
        and actual.disposition == ("MATCHED_SYNTHETIC" if case.reason == "MATCHED" else "BLOCKED")
    )


def row(case: Case, actual: Audit) -> dict[str, object]:
    """A complete synthetic reproducer; no private market or provider data."""
    return {
        "case": asdict(case), "actual": asdict(actual), "passed": matches(case, actual),
    }


def run(check: AuditFn = audit) -> dict[str, object]:
    total = failed = 0
    variants: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    witnesses: list[dict[str, object]] = []
    transcript = hashlib.sha256()
    for case in cases():
        actual = check(case.intents, case.events, case.snapshot)
        result = row(case, actual)
        total += 1
        variants[case.variant] += 1
        reasons[case.reason] += 1
        transcript.update(json.dumps(result, sort_keys=True, separators=(",", ":")).encode())
        transcript.update(b"\n")
        if not result["passed"]:
            failed += 1
            if len(witnesses) < MAX_WITNESSES:
                witnesses.append({**result, "witness_id": hashlib.sha256(
                    canonical(result["case"]),
                ).hexdigest()})
    return {
        "schema": "hive-cross-order-modelcheck-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED", "quantities": list(QUANTITIES),
        "total": total, "passed": total - failed, "failed": failed,
        "variant_counts": dict(sorted(variants.items())),
        "reason_counts": dict(sorted(reasons.items())),
        "transcript_sha256": transcript.hexdigest(), "failure_witnesses": witnesses,
        "exhaustive_within_declared_domain": True,
    }


def replay_witness(witness: dict[str, object], check: AuditFn = audit) -> dict[str, object]:
    """Reconstruct a known case from the frozen domain; ignore archived verdict details."""
    if set(witness) != {"case", "actual", "passed", "witness_id"} or witness["passed"] is not False:
        raise ValueError("expected archived failure witness")
    case_bytes = canonical(witness["case"])
    pin = hashlib.sha256(case_bytes).hexdigest()
    if witness["witness_id"] != pin:
        raise ValueError("witness case digest differs")
    for case in cases():
        if canonical(asdict(case)) != case_bytes:
            continue
        actual = check(case.intents, case.events, case.snapshot)
        return {
            "schema": "hive-cross-order-witness-replay-v1",
            "authority": "SYNTHETIC_REVIEW_ONLY", "witness_id": pin,
            "archived_failure_authenticity_verified": False,
            "result": "NO_LONGER_REPRODUCES" if matches(case, actual) else "REPRODUCED_FAILURE",
            "current": row(case, actual),
        }
    raise ValueError("witness not in frozen model domain")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--witness", type=Path)
    args = parser.parse_args()
    if args.witness is not None:
        try:
            result = replay_witness(read_report(args.witness))
        except (ValueError, OSError, RecursionError):
            raise SystemExit("CROSS_ORDER_WITNESS_REFUSED") from None
        print(json.dumps(result, sort_keys=True))
        if result["result"] == "REPRODUCED_FAILURE":
            raise SystemExit(1)
        return
    report = run()
    print(json.dumps(report, sort_keys=True))
    if report["failed"] != 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
