"""Bounded, independent language-based model check of the synthetic audit."""
from __future__ import annotations

import hashlib
import itertools
import json
from collections import Counter
from dataclasses import dataclass

from .hive_paper_audit import Action, Event, Intent, Observation, State, audit

# The alphabet is deliberately independent of the audit's transition table.
type Word = tuple[str, ...]
ALPHABET = ("A", "R", "C", "X", "F1", "F2", "F3")
QUANTITIES = (1, 2)
DEPTH = 5
MAX_WITNESSES = 16


@dataclass(frozen=True, slots=True)
class Expected:
    state: State
    filled: int


def compositions(total: int) -> tuple[Word, ...]:
    """All ordered positive partitions of a small total, encoded as fill words."""
    if not 0 <= total <= 2:
        raise ValueError("composition total outside model")
    if total == 0:
        return ((),)
    return tuple(
        (f"F{first}", *tail)
        for first in range(1, total + 1)
        for tail in compositions(total - first)
    )


def language(quantity: int) -> dict[Word, Expected]:
    """Construct valid histories from grammar, not from incremental transitions.

    An accepted order can contain a positive fill partition. One cancellation
    request may occur anywhere before completion; confirmation ends a partial
    fill history. A rejection is legal as an alternative to acceptance.
    """
    if type(quantity) is not int or quantity not in QUANTITIES:
        raise ValueError("quantity outside model")
    words = {(): Expected(State.PLANNED, 0), ("R",): Expected(State.REJECTED, 0)}
    for filled in range(quantity + 1):
        for partition in compositions(filled):
            words[("A", *partition)] = Expected(
                State.FILLED if filled == quantity else State.OPEN, filled,
            )
            # Cancellation can precede any fill, including the final fill,
            # but cannot follow completion of the full order.
            stop = len(partition) if filled < quantity else len(partition) - 1
            for index in range(stop + 1):
                word = ("A", *partition[:index], "C", *partition[index:])
                words[word] = Expected(
                    State.FILLED if filled == quantity else State.CANCEL_PENDING, filled,
                )
                if filled < quantity:
                    words[(*word, "X")] = Expected(State.CANCELLED, filled)
    return words


def expectation(word: Word, quantity: int, valid: dict[Word, Expected]) -> tuple[
    str, int, Expected
]:
    """Identify the first word outside the accepted language."""
    for length in range(1, len(word) + 1):
        if word[:length] in valid:
            continue
        previous = valid[word[:length - 1]]
        letter = word[length - 1]
        if previous.state in (State.FILLED, State.CANCELLED, State.REJECTED):
            reason = "NEW_EVENT_AFTER_TERMINAL"
        elif (
            letter.startswith("F") and previous.state in (State.OPEN, State.CANCEL_PENDING)
            and previous.filled + int(letter[1:]) > quantity
        ):
            reason = "OVERFILL"
        else:
            reason = "INVALID_TRANSITION"
        return reason, length - 1, previous
    outcome = valid[word]
    terminal = outcome.state in (State.FILLED, State.CANCELLED, State.REJECTED)
    return ("MATCHED" if terminal else "UNRESOLVED_ORDER"), len(word), outcome


def events(word: Word) -> tuple[Event, ...]:
    actions = {
        "A": Action.ACCEPT, "R": Action.REJECT, "C": Action.CANCEL_REQUEST,
        "X": Action.CANCEL_CONFIRMED,
    }
    return tuple(
        Event(
            index, str(index), "model-order",
            Action.FILL if letter.startswith("F") else actions[letter],
            int(letter[1:]) if letter.startswith("F") else 0,
        )
        for index, letter in enumerate(word, 1)
    )


def run() -> dict[str, object]:
    counts: Counter[str] = Counter()
    failed = total = 0
    witnesses: list[dict[str, object]] = []
    transcript = hashlib.sha256()
    for quantity in QUANTITIES:
        valid = language(quantity)
        intent = (Intent("model-order", quantity),)
        for depth in range(DEPTH + 1):
            for word in itertools.product(ALPHABET, repeat=depth):
                reason, processed, outcome = expectation(word, quantity, valid)
                expected = (Observation("model-order", outcome.state, outcome.filled),)
                actual = audit(intent, events(word), expected)
                counts[reason] += 1
                total += 1
                success = (
                    actual.reason == reason and actual.processed == processed
                    and actual.observations == expected and actual.duplicates == 0
                    and actual.authority == "SYNTHETIC_REVIEW_ONLY"
                    and actual.disposition == ("MATCHED_SYNTHETIC" if reason == "MATCHED"
                                              else "BLOCKED")
                )
                row = {
                    "quantity": quantity, "word": word, "expected_reason": reason,
                    "actual_reason": actual.reason, "expected_processed": processed,
                    "actual_processed": actual.processed, "expected_state": outcome.state,
                    "expected_filled": outcome.filled,
                    "actual_states": [(o.state, o.filled) for o in actual.observations],
                    "actual_disposition": actual.disposition,
                    "actual_authority": actual.authority, "actual_duplicates": actual.duplicates,
                    "passed": success,
                }
                transcript.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode())
                transcript.update(b"\n")
                if not success:
                    failed += 1
                    if len(witnesses) < MAX_WITNESSES:
                        witnesses.append(row)
    return {
        "schema": "hive-lifecycle-modelcheck-v1", "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED", "alphabet": list(ALPHABET),
        "quantities": list(QUANTITIES), "max_depth": DEPTH,
        "total": total, "passed": total - failed, "failed": failed,
        "expected_reason_counts": dict(sorted(counts.items())),
        "transcript_sha256": transcript.hexdigest(), "failure_witnesses": witnesses,
        "exhaustive_within_declared_domain": True,
    }


def main() -> None:
    report = run()
    print(json.dumps(report, sort_keys=True))
    if report["failed"] != 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
