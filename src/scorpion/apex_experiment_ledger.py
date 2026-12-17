"""Cross-experiment holdout exposure accounting; not proof of dataset secrecy.

A new holdout must not reuse any previously registered train/holdout signal,
capture digest or observation interval. Prior holdouts may become development
data, but future claims must use genuinely fresh registered holdout windows.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import Plan, integer
from .apex_native import NS
from .apex_native_seal import NativeSeal
from .apex_runner_native import Session
from .provenance import stable_hash

GENESIS = "0"*64


@dataclass(frozen=True, slots=True)
class Experiment:
    seal: NativeSeal
    train: Plan
    holdout: Plan
    train_sessions: tuple[Session, ...]
    holdout_sessions: tuple[Session, ...]
    prior_sha256: str
    ordinal: int

    def __post_init__(self) -> None:
        digest(self.prior_sha256)
        integer(self.ordinal, 1, 128)


@dataclass(frozen=True, slots=True)
class SignedExperiment:
    experiment: Experiment
    seal_claim: Claim
    disclosure: Claim


@dataclass(frozen=True, slots=True)
class Checkpoint:
    count: int
    head_sha256: str

    def __post_init__(self) -> None:
        integer(self.count, 1, 128)
        digest(self.head_sha256)


@dataclass(frozen=True, slots=True)
class Entry:
    campaign: str
    seal_sha256: str
    train_count: int
    holdout_count: int
    first_holdout_ns: int
    last_holdout_ns: int
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Ledger:
    checkpoint_sha256: str
    entries: tuple[Entry, ...]
    exposed_signal_count: int
    status: str
    report_sha256: str
    authority: str = "REGISTERED_EXPOSURE_REVIEW_ONLY"
    verifies_unregistered_experiments_absent: bool = False
    verifies_actual_holdout_secrecy: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def _scope(plan: Plan, sessions: tuple[Session, ...], ids: tuple[str, ...],
           plan_hash: str, session_hash: str) -> None:
    roster = [i for s in sessions for i in s.signals]
    lookup = {i: s for s in sessions for i in s.signals}
    if (not sessions or stable_hash(plan) != plan_hash or stable_hash(sessions) != session_hash
            or len(roster) != len(set(roster)) or set(roster) != set(ids)
            or {s.identity for s in plan.signals} != set(ids)
            or any(a.end_ns > b.start_ns for a, b in zip(sessions, sessions[1:], strict=False))
            or any(s.kind != "DIRECTIONAL" or s.event_ms*NS < lookup[s.identity].start_ns
                   or (s.received_ms+plan.horizon_ms+plan.max_wait_ms)*NS
                   >= lookup[s.identity].end_ns for s in plan.signals)):
        raise ValueError("experiment plan/session commitment")


def review(experiments: tuple[SignedExperiment, ...], checkpoint: Checkpoint,
           checkpoint_claim: Claim, custodian: TrustKey, researcher: TrustKey,
           now_ms: int) -> Ledger:
    distinct_keys(custodian, researcher)
    integer(now_ms, 1, MAX_MS)
    verify(checkpoint_claim, custodian, "apex-experiment-checkpoint", "CUSTODIAN",
           stable_hash(checkpoint))
    if (len(experiments) != checkpoint.count or checkpoint_claim.signed_ms > now_ms
            or sum(len(x.experiment.train.signals)+len(x.experiment.holdout.signals)
                   for x in experiments) > 100_000):
        raise ValueError("experiment roster or clock")
    seen_ids: set[str] = set()
    seen_captures: set[str] = set()
    campaigns: set[str] = set()
    previous_end = previous_ms = 0
    head = GENESIS
    entries: list[Entry] = []
    for index, signed in enumerate(experiments, 1):
        x, seal_claim, disclosure = signed.experiment, signed.seal_claim, signed.disclosure
        seal = x.seal
        pin = stable_hash(seal)
        verify(seal_claim, custodian, "apex-native-seal", "CUSTODIAN", pin)
        verify(disclosure, researcher, "apex-experiment-disclosure", "RESEARCHER",
               stable_hash((x, seal_claim)))
        if (x.ordinal != index or x.prior_sha256 != head or seal.campaign in campaigns
                or not previous_ms <= seal_claim.signed_ms <= disclosure.signed_ms
                <= checkpoint_claim.signed_ms):
            raise ValueError("experiment chain, campaign or chronology")
        _scope(x.train, x.train_sessions, seal.train_ids, seal.train.plan_sha256,
               seal.train.sessions_sha256)
        _scope(x.holdout, x.holdout_sessions, seal.holdout_ids, seal.holdout.plan_sha256,
               seal.holdout.sessions_sha256)
        train_end = x.train_sessions[-1].end_ns
        first, last = x.holdout_sessions[0].start_ns, x.holdout_sessions[-1].end_ns
        if train_end > seal.split_ns-seal.embargo_ns or first <= seal.split_ns+seal.embargo_ns:
            raise ValueError("experiment split/embargo")
        blockers: set[str] = set()
        if set(seal.holdout_ids) & seen_ids:
            blockers.add("REUSED_HOLDOUT_SIGNAL")
        if seal.holdout.capture_sha256 in seen_captures:
            blockers.add("REUSED_HOLDOUT_CAPTURE")
        # A chronological high-water mark is intentionally stronger than
        # disjoint session intervals; relabeling IDs cannot bypass it.
        if first <= previous_end+seal.embargo_ns:
            blockers.add("HOLDOUT_NOT_FRESH_AFTER_PRIOR_EXPOSURE")
        if disclosure.signed_ms*NS >= first:
            blockers.add("NOT_DECLARED_BEFORE_HOLDOUT_WINDOW")
        entries.append(Entry(seal.campaign, pin, len(seal.train_ids), len(seal.holdout_ids),
                             first, last, tuple(sorted(blockers))))
        # Even a blocked experiment consumes its declared data. Never erase
        # a losing or invalid trial from the development history.
        seen_ids.update(seal.train_ids+seal.holdout_ids+seal.purged_ids)
        seen_captures.update((seal.train.capture_sha256, seal.holdout.capture_sha256))
        campaigns.add(seal.campaign)
        previous_end = max(previous_end, train_end, last)
        previous_ms = disclosure.signed_ms
        head = stable_hash(signed)
    if head != checkpoint.head_sha256:
        raise ValueError("experiment checkpoint head mismatch")
    values = (stable_hash(checkpoint), tuple(entries), len(seen_ids),
              "BLOCKED" if any(e.blockers for e in entries) else "REGISTERED_WINDOWS_FRESH")
    return Ledger(*values, stable_hash(("apex-experiment-ledger-v1", values)))


def require_fresh(ledger: Ledger, seal: NativeSeal) -> None:
    """Gate the current (latest) experiment; prior blocked trials remain exposed."""
    raw = (ledger.checkpoint_sha256, ledger.entries, ledger.exposed_signal_count, ledger.status)
    if (ledger.report_sha256 != stable_hash(("apex-experiment-ledger-v1", raw))
            or not ledger.entries or ledger.entries[-1].seal_sha256 != stable_hash(seal)
            or ledger.entries[-1].blockers):
        raise ValueError("latest holdout not registered as fresh")
