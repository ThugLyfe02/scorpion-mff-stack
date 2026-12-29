"""Join native holdout, reconciled paper, and current portfolio risk review.

This is a signed dossier, never live activation or order permission. Reviewers
must independently reconstruct the reports from their underlying evidence.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, distinct_keys, verify
from .apex_futures import integer
from .apex_native_seal import Holdout
from .apex_paper_evidence import PaperQualification
from .apex_portfolio_guard import GuardReport
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ReadinessPolicy:
    minimum_holdout_pairs: int
    minimum_holdout_sessions: int
    minimum_paper_round_trips: int
    maximum_paper_closed_drawdown_cents: int
    max_paper_review_age_ms: int
    max_risk_review_age_ms: int

    def __post_init__(self) -> None:
        integer(self.minimum_holdout_pairs, 2, 50000)
        integer(self.minimum_holdout_sessions, 2, 1000)
        integer(self.minimum_paper_round_trips, 2, 2000)
        integer(self.maximum_paper_closed_drawdown_cents, 1, 100_000_000)
        integer(self.max_paper_review_age_ms, 1, 604_800_000)
        integer(self.max_risk_review_age_ms, 1, 60_000)


@dataclass(frozen=True, slots=True)
class Dossier:
    holdout_sha256: str
    paper_sha256: str
    risk_sha256: str
    evidence_sha256: str
    policy_sha256: str
    evaluated_ms: int
    disposition: str
    blockers: tuple[str, ...]
    paper_round_trips: int
    paper_net_cents: int | None
    report_sha256: str
    authority: str = "HUMAN_REVIEW_ONLY"
    verifies_real_broker_connection: bool = False
    verifies_intraday_paper_drawdown: bool = False
    authorizes_live_activation: bool = False
    authorizes_orders: bool = False


def review(holdout: Holdout, paper: PaperQualification, risk: GuardReport, policy: ReadinessPolicy,
           holdout_claim: Claim, custodian: TrustKey, paper_claim: Claim, observer: TrustKey,
           risk_claim: Claim, account_reviewer: TrustKey, now_ms: int) -> Dossier:
    distinct_keys(custodian, observer, account_reviewer)
    integer(now_ms, 1, MAX_MS)
    h = (holdout.seal_sha256, holdout.training_sha256, holdout.release_sha256,
         holdout.selected, holdout.cells, holdout.status)
    p = (paper.journal_sha256, paper.seal_sha256, paper.strategy_evidence_sha256,
         paper.account_rule_sha256, paper.status, paper.rows, paper.blockers,
         paper.reconciled_cents, paper.maximum_contracts, paper.worst_closed_drawdown_cents)
    r = (risk.evidence_sha256, risk.evaluated_ms, risk.accounts, risk.global_worst_stress_cents,
         risk.global_gross_micro_equivalent, risk.blockers, risk.status)
    if (holdout.report_sha256 != stable_hash(("apex-native-holdout-v1", h))
            or paper.report_sha256 != stable_hash(("apex-paper-qualification-v1", p))
            or risk.report_sha256 != stable_hash(("apex-portfolio-guard-v1", r))
            or paper.seal_sha256 != holdout.seal_sha256
            or paper.strategy_evidence_sha256 != holdout.report_sha256):
        raise ValueError("dossier artifact binding")
    verify(holdout_claim, custodian, "apex-native-holdout-review", "CUSTODIAN",
           holdout.report_sha256)
    verify(paper_claim, observer, "apex-native-paper-review", "PAPER_OBSERVER", paper.report_sha256)
    verify(risk_claim, account_reviewer, "apex-native-risk-review", "ACCOUNT_REVIEWER",
           stable_hash((holdout.report_sha256, paper.report_sha256, risk.report_sha256,
                        stable_hash(policy))))
    if not (holdout_claim.signed_ms < paper_claim.signed_ms <= risk.evaluated_ms
            <= risk_claim.signed_ms <= now_ms):
        raise ValueError("dossier chronology")
    blockers: set[str] = set()
    if holdout.status != "RESEARCH_QUALIFIED_FOR_PAPER_REVIEW":
        blockers.add("HOLDOUT_NOT_QUALIFIED")
    stresses = tuple(c.stress_ticks for c in holdout.cells)
    if not stresses or stresses[0] != 0 or stresses != tuple(sorted(set(stresses))):
        blockers.add("INVALID_STRESS_ROSTER")
    if any(c.matched != c.eligible or c.matched < policy.minimum_holdout_pairs
           or c.matched_sessions < policy.minimum_holdout_sessions or c.lower.numerator <= 0
           or c.lower.denominator <= 0 or c.candidate_net_cents <= 0
           or c.candidate_account_state not in ("MODELED_TARGET", "TARGET_NOT_REACHED")
           for c in holdout.cells):
        blockers.add("INSUFFICIENT_HOLDOUT_EVIDENCE")
    completed = sum(x.status == "ROUND_TRIP_RECONCILED" for x in paper.rows)
    if (paper.blockers or paper.status != "DECLARED_PAPER_ROUND_TRIPS_RECONCILED"
            or completed != len(paper.rows) or completed < policy.minimum_paper_round_trips
            or len({x.intent for x in paper.rows}) != completed):
        blockers.add("PAPER_RECONCILIATION_OR_SAMPLE")
    if (paper.reconciled_cents is None or paper.reconciled_cents <= 0
            or any(x.net_cents is None for x in paper.rows)
            or paper.reconciled_cents != sum(x.net_cents or 0 for x in paper.rows)):
        blockers.add("PAPER_NET_UNKNOWN_OR_NONPOSITIVE")
    if paper.worst_closed_drawdown_cents > policy.maximum_paper_closed_drawdown_cents:
        blockers.add("PAPER_DRAWDOWN")
    if (risk.blockers or risk.status != "PAPER_RISK_DOSSIER_READY_FOR_HUMAN_REVIEW"
            or not risk.accounts):
        blockers.add("CURRENT_RISK_BLOCK")
    if (now_ms-paper_claim.signed_ms > policy.max_paper_review_age_ms
            or now_ms-risk.evaluated_ms > policy.max_risk_review_age_ms):
        blockers.add("STALE_REVIEW")
    # Never claim readiness to trade. Paper report does not contain independently
    # marked intraday risk or proof of a broker transport connection.
    disposition = "BLOCKED" if blockers else "EVIDENCE_READY_FOR_INDEPENDENT_HUMAN_REVIEW"
    values = (holdout.report_sha256, paper.report_sha256, risk.report_sha256,
              stable_hash((holdout_claim, paper_claim, risk_claim)), stable_hash(policy),
              now_ms, disposition, tuple(sorted(blockers)), completed, paper.reconciled_cents)
    return Dossier(*values, stable_hash(("apex-native-readiness-v1", values)))
