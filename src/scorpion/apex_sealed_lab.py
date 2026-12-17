"""Two-stage, separately pinned training/holdout replay.

Custodian seals exact evidence commitments; researcher signs a training-only
selection; custodian subsequently signs release. These signed timestamps are
assertions, not a trusted timestamp service, and no mechanism can establish
that the researcher never saw the holdout outside this process.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_evidence_envelope import ExactMean
from .apex_frontier import FrontierPolicy, analyze_frontier
from .apex_futures import ROOTS, Plan, Quote, evaluate, identifier, integer
from .apex_roster import Admission
from .apex_strategy_lab import Candidate, LabPolicy, SessionWindow, analyze_lab
from .apex_titan import TitanPolicy, analyze_titan
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Cohort:
    plan_sha256: str
    tape_sha256: str
    windows_sha256: str

    def __post_init__(self) -> None:
        for value in (self.plan_sha256, self.tape_sha256, self.windows_sha256):
            digest(value)


@dataclass(frozen=True, slots=True)
class Seal:
    campaign: str
    configuration_sha256: str
    admitted_roster_sha256: str
    training: Cohort
    holdout: Cohort
    split_ms: int
    train_ids: tuple[str, ...]
    holdout_ids: tuple[str, ...]
    purged_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.campaign)
        digest(self.configuration_sha256)
        digest(self.admitted_roster_sha256)
        integer(self.split_ms, 1, MAX_MS)
        groups = (self.train_ids, self.holdout_ids, self.purged_ids)
        if (not self.train_ids or not self.holdout_ids
                or any(values != tuple(sorted(set(values))) for values in groups)
                or len(set().union(*map(set, groups))) != sum(map(len, groups))):
            raise ValueError("disjoint canonical partition required")
        if self.training.plan_sha256 == self.holdout.plan_sha256:
            raise ValueError("cohort plan reuse")
        if self.training.tape_sha256 == self.holdout.tape_sha256:
            raise ValueError("cohort tape reuse")


@dataclass(frozen=True, slots=True)
class TrainingReceipt:
    seal_sha256: str
    selection: str
    training_report_sha256: str
    training_sessions: tuple[str, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authorizes_orders: bool = False


@dataclass(frozen=True, slots=True)
class Release:
    seal_sha256: str
    training_receipt_sha256: str
    selection_claim_sha256: str
    holdout: Cohort

    def __post_init__(self) -> None:
        digest(self.seal_sha256)
        digest(self.training_receipt_sha256)
        digest(self.selection_claim_sha256)


@dataclass(frozen=True, slots=True)
class LockedCell:
    stress_ticks: int
    eligible: int
    matched: int
    unknown: int
    modeled_candidate2: int | None
    modeled_base2: int | None
    clipped_lower: ExactMean | None
    clipped_upper: ExactMean | None
    candidate_capital_state: str
    baseline_capital_state: str
    candidate_drawdown2: int | None
    baseline_drawdown2: int | None


@dataclass(frozen=True, slots=True)
class LockedReport:
    seal_sha256: str
    training_receipt_sha256: str
    release_sha256: str
    selected: str
    cells: tuple[LockedCell, ...]
    holdout_frontier_sha256: str
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    proves_secret_holdout: bool = False
    proves_trusted_timestamps: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def configuration(plan: Plan, fp: FrontierPolicy, candidates: tuple[Candidate, ...],
                  policy: LabPolicy) -> str:
    # Only signal identity/roster differs between the two cohorts. Contract
    # registry, replay parameters and candidate family must be identical.
    return stable_hash((plan.contracts,
                        plan.delays_ms, plan.stress_ticks, plan.horizon_ms,
                        plan.max_wait_ms, plan.max_age_ms, plan.max_gap_ms,
                        plan.stop_ticks, plan.target_ticks, plan.trail_ticks,
                        fp, candidates, policy))


def commitment(plan: Plan, tape: tuple[Quote, ...], windows: tuple[SessionWindow, ...]) -> Cohort:
    return Cohort(stable_hash(plan), stable_hash(tape), stable_hash(windows))


def _window_end(plan: Plan, receipt_ms: int) -> int:
    return receipt_ms+max(plan.delays_ms)+2*plan.max_wait_ms+plan.horizon_ms+plan.max_gap_ms


def _verify_boundary(plan: Plan, tape: tuple[Quote, ...], windows: tuple[SessionWindow, ...],
                     policy: LabPolicy, train: bool) -> tuple[str, ...]:
    if not plan.signals or any(s.kind != "DIRECTIONAL" for s in plan.signals):
        raise ValueError("sealed cohorts require directional roster")
    if (not windows or tuple(sorted(windows, key=lambda w: w.start_ms)) != windows
            or any(a.end_ms > b.start_ms for a, b in zip(windows, windows[1:], strict=False))):
        raise ValueError("sealed calendar windows")
    boundary = policy.split_ms-policy.embargo_ms if train else policy.split_ms+policy.embargo_ms
    if train:
        if (any(_window_end(plan, s.received_ms) >= boundary for s in plan.signals)
                or any(q.received_ms >= boundary for q in tape)
                or any(w.end_ms > boundary for w in windows)):
            raise ValueError("training contains post-boundary evidence")
    elif (any(s.event_ms <= boundary for s in plan.signals)
          or any(q.event_ms <= boundary for q in tape)
          or any(w.start_ms <= boundary for w in windows)):
        raise ValueError("holdout contains pre-boundary evidence")
    sessions: set[str] = set()
    for s in plan.signals:
        end = _window_end(plan, s.received_ms)
        w = next((w for w in windows if w.start_ms <= s.event_ms and end < w.end_ms), None)
        if w is None:
            raise ValueError("sealed signal lacks single-window coverage")
        sessions.add(w.session)
    return tuple(sorted(sessions))


def _verify_roster(seal: Seal, admission: Admission, plan: Plan, train: bool) -> None:
    values = (admission.inventory_sha256, admission.review_sha256, admission.reviewer_key,
              admission.signals, admission.included, admission.duplicates, admission.excluded)
    approved = {s.identity: s for s in admission.signals}
    all_ids = set(seal.train_ids) | set(seal.holdout_ids) | set(seal.purged_ids)
    desired = set(seal.train_ids if train else seal.holdout_ids)
    if (admission.report_sha256 != seal.admitted_roster_sha256
            or admission.report_sha256 != stable_hash(("apex-roster-admission-v1", values))
            or len(approved) != len(admission.signals) or admission.included != len(approved)
            or set(approved) != all_ids or {s.identity for s in plan.signals} != desired
            or any(approved.get(s.identity) != s for s in plan.signals)):
        raise ValueError("sealed partition does not cover admitted roster")


def train_locked(seal: Seal, claim: Claim, custodian: TrustKey, admission: Admission, plan: Plan,
                 tape: tuple[Quote, ...], windows: tuple[SessionWindow, ...],
                 fp: FrontierPolicy, candidates: tuple[Candidate, ...],
                 policy: LabPolicy) -> TrainingReceipt:
    seal_hash = stable_hash(seal)
    verify(claim, custodian, "apex-cohort-seal", "CUSTODIAN", seal_hash)
    if (seal.split_ms != policy.split_ms or seal.training != commitment(plan, tape, windows)
            or seal.configuration_sha256 != configuration(plan, fp, candidates, policy)):
        raise ValueError("sealed training mismatch")
    _verify_roster(seal, admission, plan, True)
    sessions = _verify_boundary(plan, tape, windows, policy, True)
    frontier = analyze_frontier(plan, tape, fp)
    report = analyze_lab(plan, tape, frontier, fp, evaluate(plan, tape), windows, candidates, policy)
    if any(m.partition != "TRAIN" for m in report.memberships):
        raise ValueError("nontraining membership")
    material = (seal_hash, report.selection.selected or "BASE", report.report_sha256, sessions)
    return TrainingReceipt(*material, stable_hash(("apex-locked-training-v1", material)))


def evaluate_released(seal: Seal, seal_claim: Claim, custodian: TrustKey,
                      training: TrainingReceipt, selection_claim: Claim, researcher: TrustKey,
                      release: Release, release_claim: Claim,
                      admission: Admission, plan: Plan, tape: tuple[Quote, ...],
                      windows: tuple[SessionWindow, ...],
                      fp: FrontierPolicy, candidates: tuple[Candidate, ...],
                      policy: LabPolicy) -> LockedReport:
    distinct_keys(custodian, researcher)
    seal_hash = stable_hash(seal)
    verify(seal_claim, custodian, "apex-cohort-seal", "CUSTODIAN", seal_hash)
    training_values = (training.seal_sha256, training.selection, training.training_report_sha256,
                       training.training_sessions)
    if (training.seal_sha256 != seal_hash
            or training.report_sha256 != stable_hash(("apex-locked-training-v1", training_values))):
        raise ValueError("training receipt identity")
    verify(selection_claim, researcher, "apex-training-selection", "RESEARCHER",
           training.report_sha256)
    release_hash = stable_hash(release)
    verify(release_claim, custodian, "apex-holdout-release", "CUSTODIAN", release_hash)
    if (not seal_claim.signed_ms < selection_claim.signed_ms < release_claim.signed_ms
            or release.seal_sha256 != seal_hash
            or release.training_receipt_sha256 != training.report_sha256
            or release.selection_claim_sha256 != stable_hash(selection_claim)
            or release.holdout != seal.holdout
            or release.holdout != commitment(plan, tape, windows)
            or seal.split_ms != policy.split_ms
            or seal.configuration_sha256 != configuration(plan, fp, candidates, policy)):
        raise ValueError("release binding or chronology")
    _verify_roster(seal, admission, plan, False)
    sessions = _verify_boundary(plan, tape, windows, policy, False)
    if set(sessions) & set(training.training_sessions):
        raise ValueError("session reuse across sealed cohorts")
    selected = next((c for c in candidates if c.name == training.selection), None)
    if selected is None and training.selection != "BASE":
        raise ValueError("unknown frozen selection")
    # Only this chosen arm and baseline are summarized. No other holdout arm
    # scores or hindsight best-arm choices leave this interface.
    size, arm, delay = ((selected.size, selected.arm, selected.delay_ms)
                        if selected is not None else ("MINI", "IMMEDIATE", 0))
    frontier = analyze_frontier(plan, tape, fp)
    lookup = {(r.signal, r.root, r.arm, r.delay_ms, r.stress_ticks): r for r in frontier.rows}
    cells: list[LockedCell] = []
    cap = 2*policy.clip_cents
    for stress in plan.stress_ticks:
        match = left = right = clipped = 0
        for s in plan.signals:
            mini, micro = ROOTS[s.underlying]
            a = lookup[(s.identity, mini if size == "MINI" else micro, arm, delay, stress)].net2
            b = lookup[(s.identity, mini, "IMMEDIATE", 0, stress)].net2
            if a is not None and b is not None:
                match += 1
                left += a
                right += b
                clipped += max(-cap, min(cap, a-b))
        missing = len(plan.signals)-match
        t1 = analyze_titan(plan, tape, frontier, TitanPolicy(
            size, arm, delay, stress, policy.loss_cents, policy.trailing_marked,
            policy.max_concurrent))
        t2 = analyze_titan(plan, tape, frontier, TitanPolicy(
            "MINI", "IMMEDIATE", 0, stress, policy.loss_cents, policy.trailing_marked,
            policy.max_concurrent))
        cells.append(LockedCell(stress, len(plan.signals), match, missing,
                                left if match else None, right if match else None,
                                ExactMean(clipped-missing*cap, len(plan.signals)),
                                ExactMean(clipped+missing*cap, len(plan.signals)),
                                t1.status, t2.status, t1.worst_drawdown2, t2.worst_drawdown2))
    material = (seal_hash, training.report_sha256, release_hash, training.selection,
                tuple(cells), frontier.report_sha256)
    return LockedReport(*material, stable_hash(("apex-locked-holdout-v1", material)))
