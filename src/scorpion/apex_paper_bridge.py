"""One evidence path from durable shadow journal to broker and marks review.

Independent provider journal must contain the same fills, not a newly invented
set of paper fills that happens to have a profitable aggregate.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey
from .apex_intraday_paper import BookMark, BrokerMark, MarkPolicy, MarkReport, reconcile
from .apex_paper_evidence import AccountRule, Journal, PaperFill, PaperQualification, qualify_paper
from .apex_paper_lifecycle import Audit, Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class IntegratedPaper:
    campaign_sha256: str
    audit_sha256: str
    paper: PaperQualification
    marks: MarkReport
    status: str
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "PAPER_HUMAN_REVIEW_ONLY"
    verifies_broker_connection: bool = False
    establishes_continuous_intraday_drawdown: bool = False
    authorizes_orders: bool = False


def join(campaign: Campaign, audit: Audit, journal: Journal, provider_fills: tuple[PaperFill, ...],
         journal_claim: Claim, observer: TrustKey, rule: AccountRule, rule_claim: Claim,
         intent_claim: Claim, account_reviewer: TrustKey, policy: MarkPolicy,
         broker: tuple[BrokerMark, ...], books: tuple[BookMark, ...], mark_claim: Claim,
         quote_claim: Claim, data_reviewer: TrustKey) -> IntegratedPaper:
    if (journal.campaign != campaign.identity or journal.account_id != campaign.account
            or journal.venue != campaign.venue or journal.environment != campaign.environment
            or journal.seal_sha256 != campaign.seal_sha256
            or journal.strategy_evidence_sha256 != campaign.strategy_sha256
            or journal.start_ms != policy.start_ms or journal.end_ms != policy.end_ms
            or tuple(sorted(provider_fills, key=lambda f: f.fill_id)) !=
            tuple(sorted(audit.fills, key=lambda f: f.fill_id))):
        raise ValueError("paper provider/journal binding")
    paper = qualify_paper(journal, campaign.intents, provider_fills, journal_claim, observer,
                          rule, rule_claim, intent_claim, account_reviewer)
    marks = reconcile(campaign, audit, policy, broker, books, mark_claim, observer,
                      quote_claim, data_reviewer)
    blockers = {f"PAPER:{b}" for b in paper.blockers} | {f"MARKS:{b}" for b in marks.blockers}
    if paper.status != "DECLARED_PAPER_ROUND_TRIPS_RECONCILED":
        blockers.add("PAPER_NOT_RECONCILED")
    if marks.status != "OBSERVED_MARKS_RECONCILED":
        blockers.add("MARKS_NOT_RECONCILED")
    if paper.reconciled_cents != broker[-1].relative_equity_cents:
        blockers.add("NET_RECONCILIATION")
    # The stricter independently pinned paper rule bounds the sampled
    # outcome; a more lenient mark policy cannot erase a breach.
    if (policy.trailing != rule.trailing_closed
            or policy.max_relative_drawdown_cents > rule.max_loss_cents):
        blockers.add("RULE_MARK_POLICY_MISMATCH")
    values = (stable_hash(campaign), audit.report_sha256, paper, marks,
              "BLOCKED" if blockers else "PAPER_EVIDENCE_READY_FOR_INDEPENDENT_REVIEW",
              tuple(sorted(blockers)))
    return IntegratedPaper(*values, stable_hash(("apex-paper-integrated-v1", values)))
