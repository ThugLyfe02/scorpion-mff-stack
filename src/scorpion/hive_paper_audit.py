"""Offline, synthetic lifecycle audit. No transport, orders, or activation authority."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum


class Action(StrEnum):
    ACCEPT = "ACCEPT"
    FILL = "FILL"
    CANCEL_REQUEST = "CANCEL_REQUEST"
    CANCEL_CONFIRMED = "CANCEL_CONFIRMED"
    REJECT = "REJECT"


class State(StrEnum):
    PLANNED = "PLANNED"
    OPEN = "OPEN"
    CANCEL_PENDING = "CANCEL_PENDING"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


TERMINAL = frozenset({State.FILLED, State.CANCELLED, State.REJECTED})


def _id(value: str) -> bool:
    return bool(value) and len(value) <= 128 and value.isascii() and value.isprintable()


@dataclass(frozen=True, slots=True)
class Intent:
    order_id: str
    quantity: int

    def __post_init__(self) -> None:
        if not _id(self.order_id) or type(self.quantity) is not int:
            raise ValueError("invalid synthetic intent")
        if not 1 <= self.quantity <= 1_000_000:
            raise ValueError("invalid synthetic quantity")


@dataclass(frozen=True, slots=True)
class Event:
    sequence: int
    event_id: str
    order_id: str
    action: Action
    quantity: int = 0

    def __post_init__(self) -> None:
        if (
            type(self.sequence) is not int or self.sequence < 1
            or not _id(self.event_id) or not _id(self.order_id)
            or not isinstance(self.action, Action) or type(self.quantity) is not int
        ):
            raise ValueError("invalid synthetic event")
        if self.action == Action.FILL:
            if not 1 <= self.quantity <= 1_000_000:
                raise ValueError("invalid fill quantity")
        elif self.quantity != 0:
            raise ValueError("nonfill must not carry quantity")

    @property
    def identity(self) -> tuple[str, Action, int]:
        return self.order_id, self.action, self.quantity


@dataclass(frozen=True, slots=True)
class Observation:
    order_id: str
    state: State
    filled: int

    def __post_init__(self) -> None:
        if (
            not _id(self.order_id) or not isinstance(self.state, State)
            or type(self.filled) is not int or self.filled < 0
        ):
            raise ValueError("invalid synthetic observation")


@dataclass(frozen=True, slots=True)
class Audit:
    disposition: str
    reason: str
    processed: int
    duplicates: int
    observations: tuple[Observation, ...]
    evidence_digest: str
    authority: str = "SYNTHETIC_REVIEW_ONLY"


def audit(
    intents: tuple[Intent, ...], events: tuple[Event, ...],
    independent_snapshot: tuple[Observation, ...],
) -> Audit:
    """Evaluate a complete synthetic roster against a separately supplied snapshot.

    Sequence is local receipt order, not exchange execution order. A new fill
    after terminal cancellation requires reconciliation, not silent resurrection.
    An acknowledgement is never a fill. Exact retries are harmless; conflicting
    identities, missing sequences, unknown orders and nonterminal states block.
    A matched snapshot does not authenticate a source or prove actual fills.
    """
    if not intents or len(intents) > 10_000 or len(events) > 100_000:
        raise ValueError("bounded nonempty synthetic roster required")
    if len(independent_snapshot) > 10_000:
        raise ValueError("snapshot exceeds bound")
    limits = {item.order_id: item.quantity for item in intents}
    if len(limits) != len(intents):
        raise ValueError("duplicate intent")
    states = {key: Observation(key, State.PLANNED, 0) for key in limits}
    seen: dict[str, tuple[str, Action, int]] = {}
    processed = duplicates = 0
    # Order of intents and snapshot is immaterial; order of receipts is not.
    payload = [
        sorted((x.order_id, x.quantity) for x in intents),
        [(x.sequence, x.event_id, *x.identity) for x in events],
        sorted((x.order_id, x.state, x.filled) for x in independent_snapshot),
    ]
    digest = hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()

    def finish(reason: str) -> Audit:
        return Audit(
            "MATCHED_SYNTHETIC" if reason == "MATCHED" else "BLOCKED",
            reason, processed, duplicates,
            tuple(states[key] for key in sorted(states)), digest,
        )

    for sequence, event in enumerate(events, 1):
        if event.sequence != sequence:
            return finish("SEQUENCE_GAP_OR_REORDER")
        if event.order_id not in limits:
            return finish("UNKNOWN_ORDER")
        prior = seen.get(event.event_id)
        if prior is not None:
            if prior != event.identity:
                return finish("CONFLICTING_EVENT_ID")
            processed += 1
            duplicates += 1
            continue
        old = states[event.order_id]
        state, filled = old.state, old.filled
        if state in TERMINAL:
            return finish("NEW_EVENT_AFTER_TERMINAL")
        match event.action:
            case Action.ACCEPT if state == State.PLANNED:
                state = State.OPEN
            case Action.REJECT if state == State.PLANNED:
                state = State.REJECTED
            case Action.CANCEL_REQUEST if state == State.OPEN:
                state = State.CANCEL_PENDING
            case Action.CANCEL_CONFIRMED if state == State.CANCEL_PENDING:
                state = State.CANCELLED
            case Action.FILL if state in (State.OPEN, State.CANCEL_PENDING):
                filled += event.quantity
                if filled > limits[event.order_id]:
                    return finish("OVERFILL")
                if filled == limits[event.order_id]:
                    state = State.FILLED
            case _:
                return finish("INVALID_TRANSITION")
        seen[event.event_id] = event.identity
        states[event.order_id] = Observation(event.order_id, state, filled)
        processed += 1
    if any(x.state not in TERMINAL for x in states.values()):
        return finish("UNRESOLVED_ORDER")
    snapshot = {item.order_id: item for item in independent_snapshot}
    if len(snapshot) != len(independent_snapshot):
        return finish("DUPLICATE_SNAPSHOT_ORDER")
    if snapshot.keys() != states.keys():
        return finish("SNAPSHOT_ROSTER_MISMATCH")
    if snapshot != states:
        return finish("SNAPSHOT_STATE_MISMATCH")
    return finish("MATCHED")
