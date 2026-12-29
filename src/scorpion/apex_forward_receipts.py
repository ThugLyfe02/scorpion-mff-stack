"""Review signed forward receipt batches; no Discord connection or raw content.

Local capture clocks are declarations. A separate checkpoint detects a truncated
export relative to the checkpoint, not an observer omitting a gateway event.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_receipt_bridge import Receipt, snowflake_ms
from .provenance import stable_hash

GENESIS = "0"*64


@dataclass(frozen=True, slots=True)
class Scope:
    campaign: str
    observer: str
    channels: tuple[str, ...]
    starts_ms: int
    ends_ms: int
    max_clock_error_ms: int

    def __post_init__(self) -> None:
        identifier(self.campaign)
        identifier(self.observer)
        integer(self.starts_ms, 1, MAX_MS-1)
        integer(self.ends_ms, self.starts_ms+1, MAX_MS)
        integer(self.max_clock_error_ms, 0, 60_000)
        if not 1 <= len(self.channels) <= 128 or self.channels != tuple(sorted(set(self.channels))):
            raise ValueError("canonical channel roster required")
        for channel in self.channels:
            snowflake_ms(channel)


@dataclass(frozen=True, slots=True)
class Observation:
    sequence: int
    kind: str
    channel: str
    message: str
    received_ms: int
    clock_error_ms: int
    content_sha256: str
    record_sha256: str

    def __post_init__(self) -> None:
        integer(self.sequence, 1, 2**63-1)
        if self.kind not in ("CREATE", "EDIT", "DELETE"):
            raise ValueError("message event kind")
        snowflake_ms(self.channel)
        snowflake_ms(self.message)
        integer(self.received_ms, 1, MAX_MS)
        integer(self.clock_error_ms, 0, 60_000)
        digest(self.content_sha256)
        digest(self.record_sha256)


@dataclass(frozen=True, slots=True)
class Batch:
    scope_sha256: str
    previous_sha256: str
    ordinal: int
    opened_ms: int
    closed_ms: int
    discontinuity: bool
    events: tuple[Observation, ...]

    def __post_init__(self) -> None:
        digest(self.scope_sha256)
        digest(self.previous_sha256)
        integer(self.ordinal, 1, 4096)
        integer(self.opened_ms, 1, MAX_MS-1)
        integer(self.closed_ms, self.opened_ms+1, MAX_MS)
        if type(self.discontinuity) is not bool or len(self.events) > 4096:
            raise ValueError("batch bound")


@dataclass(frozen=True, slots=True)
class SignedBatch:
    batch: Batch
    claim: Claim


@dataclass(frozen=True, slots=True)
class Checkpoint:
    scope_sha256: str
    batch_count: int
    head_sha256: str
    last_sequence: int

    def __post_init__(self) -> None:
        digest(self.scope_sha256)
        digest(self.head_sha256)
        integer(self.batch_count, 1, 4096)
        integer(self.last_sequence, 0, 2**63-1)


@dataclass(frozen=True, slots=True)
class CaptureReview:
    scope_sha256: str
    checkpoint_sha256: str
    event_count: int
    counts: tuple[tuple[str, int], ...]
    receipts: tuple[Receipt, ...]
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "FORWARD_SOURCE_REVIEW_ONLY"
    verifies_gateway_completeness: bool = False
    verifies_clock_accuracy: bool = False
    authorizes_orders: bool = False


def review(scope: Scope, batches: tuple[SignedBatch, ...], checkpoint: Checkpoint,
           checkpoint_claim: Claim, custodian: TrustKey, observer: TrustKey) -> CaptureReview:
    distinct_keys(custodian, observer)
    pin = stable_hash(scope)
    verify(checkpoint_claim, custodian, "apex-forward-checkpoint", "CUSTODIAN",
           stable_hash(checkpoint))
    if (checkpoint.scope_sha256 != pin or len(batches) != checkpoint.batch_count
            or not batches or sum(len(b.batch.events) for b in batches) > 150_000):
        raise ValueError("checkpoint roster or scope")
    head = GENESIS
    sequence = 0
    previous_close = scope.starts_ms
    previous_claim = 0
    clock = scope.starts_ms
    counts: Counter[str] = Counter()
    creates: dict[str, Observation] = {}
    ambiguous: set[str] = set()
    blockers: set[str] = set()
    for ordinal, signed in enumerate(batches, 1):
        b, claim = signed.batch, signed.claim
        verify(claim, observer, "apex-forward-batch", "SOURCE_OBSERVER", stable_hash(b))
        if (b.scope_sha256 != pin or b.ordinal != ordinal or b.previous_sha256 != head
                or not previous_close <= b.opened_ms < b.closed_ms <= scope.ends_ms
                or not max(b.closed_ms, previous_claim) <= claim.signed_ms
                <= checkpoint_claim.signed_ms):
            raise ValueError("batch chain, window or chronology")
        if b.discontinuity or b.opened_ms != previous_close:
            blockers.add("DECLARED_CAPTURE_DISCONTINUITY")
        for e in b.events:
            if e.channel not in scope.channels or not b.opened_ms <= e.received_ms < b.closed_ms:
                raise ValueError("event outside capture scope")
            if e.sequence <= sequence or e.received_ms < clock:
                raise ValueError("nonmonotone capture")
            if e.sequence != sequence+1:
                blockers.add("CAPTURE_SEQUENCE_GAP")
            sequence, clock = e.sequence, e.received_ms
            counts[e.kind] += 1
            if e.kind == "CREATE":
                if e.message in creates:
                    ambiguous.add(e.message)
                creates[e.message] = e
                if (e.clock_error_ms > scope.max_clock_error_ms
                        or e.received_ms-e.clock_error_ms < snowflake_ms(e.message)):
                    ambiguous.add(e.message)
            else:
                # The original content must still be checked against the
                # independent source export. Revisions never replace CREATE.
                ambiguous.add(e.message)
        head = stable_hash(signed)
        previous_close, previous_claim = b.closed_ms, claim.signed_ms
    if (head != checkpoint.head_sha256 or sequence != checkpoint.last_sequence
            or previous_close != scope.ends_ms):
        raise ValueError("checkpoint head or final window mismatch")
    if ambiguous:
        blockers.add("AMBIGUOUS_OR_REVISED_MESSAGE")
    if not creates:
        blockers.add("NO_CREATE_OBSERVATIONS")
    receipts = tuple(Receipt(e.message, scope.observer, e.received_ms, e.sequence,
                             e.clock_error_ms, e.content_sha256, e.record_sha256)
                     for e in sorted(creates.values(), key=lambda x: x.sequence)
                     if e.message not in ambiguous)
    # A missing interval invalidates the export as a receipt roster. Preserve
    # diagnostic counts without producing a selectively complete cohort.
    if blockers & {"DECLARED_CAPTURE_DISCONTINUITY", "CAPTURE_SEQUENCE_GAP"}:
        receipts = ()
    values = (pin, stable_hash(checkpoint), sum(counts.values()),
              tuple(sorted(counts.items())), receipts, tuple(sorted(blockers)))
    return CaptureReview(*values, stable_hash(("apex-forward-review-v1", values)))
