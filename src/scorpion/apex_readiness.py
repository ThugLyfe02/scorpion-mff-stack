"""Skeptical, descriptive human-review gate, never a promotion decision."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import integer
from .apex_paper_evidence import PaperQualification
from .apex_sealed_lab import LockedReport
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ReadinessPolicy:
    minimum_matched: int
    minimum_paper_round_trips: int
    maximum_paper_drawdown_cents: int

    def __post_init__(self) -> None:
        integer(self.minimum_matched, 2, 2000)
        integer(self.minimum_paper_round_trips, 2, 2000)
        integer(self.maximum_paper_drawdown_cents, 1, 100_000_000)


@dataclass(frozen=True, slots=True)
class ReviewPacket:
    holdout_sha256: str
    paper_sha256: str
    policy_sha256: str
    disposition: str
    blockers: tuple[str, ...]
    paper_round_trips: int
    paper_net_cents: int | None
    report_sha256: str
    authority: str = "HUMAN_REVIEW_ONLY"
    statistical_inference: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def assess_readiness(holdout: LockedReport, paper: PaperQualification, policy: ReadinessPolicy,
                     holdout_claim: Claim, custodian: TrustKey,
                     paper_claim: Claim, observer: TrustKey) -> ReviewPacket:
    """Even a passing packet is only eligible for independent human review.

    Requires reviewers to sign final report identities, not arbitrary mutable
    status strings. Does not establish raw data authenticity, broker authority,
    statistical significance or actual risk compliance.
    """
    distinct_keys(custodian, observer)
    material = (holdout.seal_sha256, holdout.training_receipt_sha256, holdout.release_sha256,
                holdout.selected, holdout.cells, holdout.holdout_frontier_sha256)
    paper_values = (paper.journal_sha256, paper.seal_sha256, paper.strategy_evidence_sha256,
                    paper.account_rule_sha256, paper.status, paper.rows, paper.blockers,
                    paper.reconciled_cents, paper.maximum_contracts,
                    paper.worst_closed_drawdown_cents)
    if (holdout.report_sha256 != stable_hash(("apex-locked-holdout-v1", material))
            or paper.report_sha256 != stable_hash(("apex-paper-qualification-v1", paper_values))
            or paper.seal_sha256 != holdout.seal_sha256
            or paper.strategy_evidence_sha256 != holdout.report_sha256):
        raise ValueError("review report binding")
    verify(holdout_claim, custodian, "apex-holdout-review", "CUSTODIAN", holdout.report_sha256)
    verify(paper_claim, observer, "apex-paper-review", "PAPER_OBSERVER", paper.report_sha256)
    if paper_claim.signed_ms <= holdout_claim.signed_ms:
        raise ValueError("review chronology")
    blockers: set[str] = set()
    if holdout.selected == "BASE":
        blockers.add("NO_SELECTED_CANDIDATE")
    stresses = tuple(c.stress_ticks for c in holdout.cells)
    if not stresses or stresses[0] != 0 or stresses != tuple(sorted(set(stresses))):
        blockers.add("INVALID_STRESS_ROSTER")
    for c in holdout.cells:
        if c.eligible != c.matched+c.unknown or c.unknown:
            blockers.add("HOLDOUT_MISSINGNESS")
        if c.matched < policy.minimum_matched:
            blockers.add("HOLDOUT_SAMPLE_FLOOR")
        if (c.clipped_lower is None or c.clipped_upper is None
                or c.clipped_lower.denominator != c.eligible
                or c.clipped_upper.denominator != c.eligible
                or c.clipped_lower.numerator2 > c.clipped_upper.numerator2
                or c.clipped_lower.numerator2 <= 0):
            blockers.add("NONPOSITIVE_HOLDOUT_CONTRAST")
        if c.modeled_candidate2 is None or c.modeled_candidate2 <= 0:
            blockers.add("NONPOSITIVE_HOLDOUT_NET")
        if c.candidate_capital_state != "NO_OBSERVED_BREACH":
            blockers.add("HOLDOUT_CAPITAL_UNKNOWN_OR_BREACH")
    completed = sum(r.status == "ROUND_TRIP_RECONCILED" for r in paper.rows)
    if paper.status != "DECLARED_PAPER_ROUND_TRIPS_RECONCILED" or paper.blockers:
        blockers.add("PAPER_RECONCILIATION_FAILED")
    if completed < policy.minimum_paper_round_trips or completed != len(paper.rows):
        blockers.add("PAPER_SAMPLE_FLOOR")
    if (paper.reconciled_cents is None or paper.reconciled_cents <= 0
            or paper.reconciled_cents != sum(r.net_cents or 0 for r in paper.rows)):
        blockers.add("NONPOSITIVE_PAPER_NET")
    if paper.worst_closed_drawdown_cents > policy.maximum_paper_drawdown_cents:
        blockers.add("PAPER_DRAWDOWN_LIMIT")
    result = (holdout.report_sha256, paper.report_sha256, stable_hash(policy),
              "BLOCKED" if blockers else "DESCRIPTIVE_EVIDENCE_READY_FOR_HUMAN_REVIEW",
              tuple(sorted(blockers)), completed, paper.reconciled_cents)
    return ReviewPacket(*result, stable_hash(("apex-readiness-v1", result)))
