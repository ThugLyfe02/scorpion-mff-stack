"""Sealed chronological native-runner qualification with complete-cohort bounds.

Custodian/researcher claims bind the experiment, not trusted timestamps or
out-of-band secrecy. No promotion, brokerage or trading authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_native import MAX_NS, NS, NativeAdmission, NativePolicy
from .apex_roster import Admission
from .apex_runner_native import (
    AccountPolicy,
    RunnerPolicy,
    RunnerReport,
    Session,
    account_survival,
    run_paths,
)
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Config:
    native: NativePolicy
    policies: tuple[RunnerPolicy, ...]
    size: str
    baseline: str
    delay_ms: int
    clip_cents: int
    minimum_matched: int
    minimum_sessions: int
    account: AccountPolicy

    def __post_init__(self) -> None:
        if (not 2 <= len(self.policies) <= 32
                or len({p.name for p in self.policies}) != len(self.policies)
                or self.baseline not in {p.name for p in self.policies}):
            raise ValueError("candidate family")
        integer(self.delay_ms, 0, 120_000)
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.minimum_matched, 1, 50_000)
        integer(self.minimum_sessions, 1, 1000)


@dataclass(frozen=True, slots=True)
class Cohort:
    plan_sha256: str
    capture_sha256: str
    sessions_sha256: str

    def __post_init__(self) -> None:
        for value in (self.plan_sha256, self.capture_sha256, self.sessions_sha256):
            digest(value)


@dataclass(frozen=True, slots=True)
class NativeSeal:
    campaign: str
    config_sha256: str
    roster_sha256: str
    split_ns: int
    embargo_ns: int
    train: Cohort
    holdout: Cohort
    train_ids: tuple[str, ...]
    holdout_ids: tuple[str, ...]
    purged_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.campaign)
        digest(self.config_sha256)
        digest(self.roster_sha256)
        integer(self.split_ns, 2, MAX_NS-1)
        integer(self.embargo_ns, 0, min(self.split_ns-1, MAX_NS-self.split_ns-1))
        groups = (self.train_ids, self.holdout_ids, self.purged_ids)
        if (not self.train_ids or not self.holdout_ids
                or any(g != tuple(sorted(set(g))) for g in groups)
                or len(set().union(*map(set, groups))) != sum(map(len, groups))
                or self.train.plan_sha256 == self.holdout.plan_sha256
                or self.train.capture_sha256 == self.holdout.capture_sha256):
            raise ValueError("cohort partition")


@dataclass(frozen=True, slots=True)
class Cell:
    stress_ticks: int
    eligible: int
    matched: int
    lower: Rational
    upper: Rational
    candidate_net_cents: int
    baseline_net_cents: int
    candidate_account_state: str
    baseline_account_state: str
    matched_sessions: int


@dataclass(frozen=True, slots=True)
class CandidateEvidence:
    name: str
    cells: tuple[Cell, ...]
    eligible_for_selection: bool


@dataclass(frozen=True, slots=True)
class Training:
    seal_sha256: str
    selected: str
    candidates: tuple[CandidateEvidence, ...]
    report_sha256: str
    authorizes_orders: bool = False


@dataclass(frozen=True, slots=True)
class NativeRelease:
    seal_sha256: str
    training_sha256: str
    selection_claim_sha256: str
    holdout: Cohort


@dataclass(frozen=True, slots=True)
class Holdout:
    seal_sha256: str
    training_sha256: str
    release_sha256: str
    selected: str
    cells: tuple[Cell, ...]
    status: str
    report_sha256: str
    verifies_statistical_significance: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def configuration(plan: Plan, config: Config) -> str:
    return stable_hash((plan.contracts, plan.delays_ms, plan.stress_ticks, plan.horizon_ms,
                        plan.max_wait_ms, plan.max_age_ms, plan.max_gap_ms, plan.stop_ticks,
                        plan.target_ticks, plan.trail_ticks, config))


def commitment(plan: Plan, capture: NativeAdmission, sessions: tuple[Session, ...]) -> Cohort:
    return Cohort(stable_hash(plan), capture.report_sha256, stable_hash(sessions))


def _validate(seal: NativeSeal, roster: Admission, plan: Plan, capture: NativeAdmission,
              sessions: tuple[Session, ...], config: Config, train: bool) -> None:
    a = (roster.inventory_sha256, roster.review_sha256, roster.reviewer_key, roster.signals,
         roster.included, roster.duplicates, roster.excluded)
    approved = {s.identity: s for s in roster.signals}
    expected = set(seal.train_ids if train else seal.holdout_ids)
    if (roster.report_sha256 != stable_hash(("apex-roster-admission-v1", a))
            or roster.report_sha256 != seal.roster_sha256 or len(approved) != roster.included
            or set(approved) != set(seal.train_ids+seal.holdout_ids+seal.purged_ids)
            or {s.identity for s in plan.signals} != expected
            or any(approved.get(s.identity) != s or s.kind != "DIRECTIONAL" for s in plan.signals)
            or configuration(plan, config) != seal.config_sha256
            or commitment(plan, capture, sessions) != (seal.train if train else seal.holdout)
            or config.delay_ms not in plan.delays_ms):
        raise ValueError("sealed cohort mismatch")
    ids = [identity for session in sessions for identity in session.signals]
    if (len(ids) != len(set(ids)) or set(ids) != expected
            or not sessions or len({s.identity for s in sessions}) != len(sessions)
            or any(a.end_ns > b.start_ns for a, b in zip(sessions, sessions[1:], strict=False))):
        raise ValueError("calendar roster mismatch")
    windows = {i: session for session in sessions for i in session.signals}
    for s in plan.signals:
        w = windows[s.identity]
        if (w.start_ns > s.event_ms*NS
                or s.received_ms*NS+plan.horizon_ms*NS+config.native.max_decision_wait_ns
                >= w.end_ns):
            raise ValueError("whole signal path must fit its session")
    boundary = seal.split_ns-seal.embargo_ns if train else seal.split_ns+seal.embargo_ns
    if train:
        if (any(s.end_ns > boundary for s in sessions)
                or any(a.segment.end_ns+config.native.modeled_capture_lag_ns > boundary
                       for a in capture.audits)):
            raise ValueError("train boundary")
    elif (any(s.start_ns <= boundary for s in sessions)
          or any(a.segment.start_ns <= boundary for a in capture.audits)):
        raise ValueError("holdout boundary")


def _cells(plan: Plan, report: RunnerReport, sessions: tuple[Session, ...], config: Config,
           name: str) -> tuple[Cell, ...]:
    table = {(r.signal, r.policy, r.delay_ms, r.stress_ticks): r for r in report.paths}
    n = len(plan.signals)
    output: list[Cell] = []
    for stress in plan.stress_ticks:
        matched = total = candidate_net = baseline_net = 0
        by_session: set[str] = set()
        windows = {i: s.identity for s in sessions for i in s.signals}
        for s in plan.signals:
            c = table[(s.identity, name, config.delay_ms, stress)]
            b = table[(s.identity, config.baseline, config.delay_ms, stress)]
            if c.net_cents is None or b.net_cents is None:
                continue
            matched += 1
            candidate_net += c.net_cents
            baseline_net += b.net_cents
            total += max(-config.clip_cents, min(config.clip_cents, c.net_cents-b.net_cents))
            by_session.add(windows[s.identity])
        missing = n-matched
        low = Fraction(total-missing*config.clip_cents, n)
        high = Fraction(total+missing*config.clip_cents, n)
        candidate_state = account_survival(report, sessions, config.account, name,
                                           config.delay_ms, stress, stop_on_target=False).status
        baseline_state = account_survival(report, sessions, config.account, config.baseline,
                                          config.delay_ms, stress, stop_on_target=False).status
        output.append(Cell(stress, n, matched, Rational.of(low), Rational.of(high),
                           candidate_net, baseline_net, candidate_state, baseline_state,
                           len(by_session)))
    return tuple(output)


def _eligible(cells: tuple[Cell, ...], config: Config) -> bool:
    # Do not grant research selection to incomplete account paths; full
    # matched coverage, sufficient sessions, positive worst stress and no breach.
    return all(c.matched >= config.minimum_matched and c.matched == c.eligible
               and c.matched_sessions >= config.minimum_sessions
               and c.lower.numerator > 0 and c.candidate_net_cents > 0
               and c.candidate_account_state in ("MODELED_TARGET", "TARGET_NOT_REACHED")
               for c in cells)


def train(seal: NativeSeal, seal_claim: Claim, custodian: TrustKey, roster: Admission,
          plan: Plan, capture: NativeAdmission, sessions: tuple[Session, ...],
          config: Config) -> Training:
    pin = stable_hash(seal)
    verify(seal_claim, custodian, "apex-native-seal", "CUSTODIAN", pin)
    _validate(seal, roster, plan, capture, sessions, config, True)
    report = run_paths(plan, capture, config.native, config.policies, config.size)
    evidence: list[CandidateEvidence] = []
    for candidate in config.policies:
        if candidate.name == config.baseline:
            continue
        cells = _cells(plan, report, sessions, config, candidate.name)
        evidence.append(CandidateEvidence(candidate.name, cells, _eligible(cells, config)))
    viable = [e for e in evidence if e.eligible_for_selection]
    # Maximin net contrast across predeclared friction cells; deterministic ties.
    viable.sort(key=lambda e: (-min(Fraction(c.lower.numerator, c.lower.denominator)
                                   for c in e.cells), e.name))
    selected = viable[0].name if viable else config.baseline
    material = (pin, selected, tuple(evidence))
    return Training(*material, stable_hash(("apex-native-training-v1", material)))


def release(seal: NativeSeal, seal_claim: Claim, custodian: TrustKey, training: Training,
            selection_claim: Claim, researcher: TrustKey, release: NativeRelease,
            release_claim: Claim, roster: Admission, plan: Plan, capture: NativeAdmission,
            sessions: tuple[Session, ...], config: Config) -> Holdout:
    distinct_keys(custodian, researcher)
    pin = stable_hash(seal)
    verify(seal_claim, custodian, "apex-native-seal", "CUSTODIAN", pin)
    material = (training.seal_sha256, training.selected, training.candidates)
    if (training.seal_sha256 != pin
            or training.report_sha256 != stable_hash(("apex-native-training-v1", material))
            or release != NativeRelease(pin, training.report_sha256,
                                        stable_hash(selection_claim), seal.holdout)
            or not seal_claim.signed_ms < selection_claim.signed_ms < release_claim.signed_ms
            or training.selected not in {p.name for p in config.policies}):
        raise ValueError("native release binding")
    verify(selection_claim, researcher, "apex-native-selection", "RESEARCHER",
           training.report_sha256)
    verify(release_claim, custodian, "apex-native-release", "CUSTODIAN", stable_hash(release))
    _validate(seal, roster, plan, capture, sessions, config, False)
    locked = tuple(p for p in config.policies if p.name in (training.selected, config.baseline))
    report = run_paths(plan, capture, config.native, locked, config.size)
    cells = _cells(plan, report, sessions, config, training.selected)
    status = ("RESEARCH_QUALIFIED_FOR_PAPER_REVIEW" if training.selected != config.baseline
              and _eligible(cells, config) else "HOLDOUT_NOT_QUALIFIED")
    values = (pin, training.report_sha256, stable_hash(release), training.selected, cells, status)
    return Holdout(*values, stable_hash(("apex-native-holdout-v1", values)))
