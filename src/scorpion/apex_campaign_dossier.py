"""Closed paper campaign evidence gate, separate from live execution authority."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, distinct_keys, verify
from .apex_futures import integer
from .apex_paper_bridge import IntegratedPaper
from .apex_paper_lifecycle import Audit, Campaign
from .apex_provider_reconcile import Comparison, Snapshot
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    minimum_completed_intents: int
    minimum_samples: int
    minimum_duration_ms: int
    maximum_snapshot_age_ms: int

    def __post_init__(self) -> None:
        integer(self.minimum_completed_intents, 1, 512)
        integer(self.minimum_samples, 2, 10000)
        integer(self.minimum_duration_ms, 1, 86_400_000)
        integer(self.maximum_snapshot_age_ms, 1, 60_000)


@dataclass(frozen=True, slots=True)
class Dossier:
    campaign_sha256: str
    policy_sha256: str
    paper_sha256: str
    comparison_sha256: str
    evaluated_ms: int
    completed_intents: int
    observation_duration_ms: int
    sampled_drawdown_cents: int | None
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "INDEPENDENT_PAPER_REVIEW_ONLY"
    verifies_provider_authentication: bool = False
    establishes_funded_account_survival: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def assess(campaign: Campaign, audit: Audit, integrated: IntegratedPaper, comparison: Comparison,
           snapshot: Snapshot, policy: Policy, seal: Claim, custodian: TrustKey,
           proof: Claim, reviewer: TrustKey,
           now_ms: int) -> Dossier:
    integer(now_ms, 1, MAX_MS)
    distinct_keys(custodian, reviewer)
    pin = stable_hash(campaign)
    policy_hash = stable_hash(policy)
    verify(seal, custodian, "apex-campaign-dossier-seal", "CUSTODIAN",
           stable_hash((pin, policy_hash)))
    verify(proof, reviewer, "apex-campaign-dossier-review", "ACCOUNT_REVIEWER",
           stable_hash((pin, policy_hash, audit.report_sha256, integrated.report_sha256,
                        comparison.report_sha256)))
    a = (audit.campaign_sha256, audit.sequence, audit.head_sha256, audit.orders, audit.fills,
         audit.frames, audit.open_micro, audit.reserved_entry_micro, audit.peak_reserved_micro,
         audit.frozen, audit.status, audit.checkpoint_verified)
    p = (integrated.campaign_sha256, integrated.audit_sha256, integrated.paper,
         integrated.marks, integrated.status, integrated.blockers)
    c = (comparison.campaign_sha256, comparison.audit_sha256, comparison.snapshot_sha256,
         comparison.evaluated_ms, comparison.unmatched_fill_ids, comparison.mismatched_symbols,
         comparison.mismatched_order_ids, comparison.blockers, comparison.status)
    if (audit.report_sha256 != stable_hash(("apex-paper-audit-v1", a))
            or integrated.report_sha256 != stable_hash(("apex-paper-integrated-v1", p))
            or comparison.report_sha256 != stable_hash(("apex-provider-comparison-v1", c))
            or not audit.campaign_sha256 == integrated.campaign_sha256 == comparison.campaign_sha256
            == integrated.marks.campaign_sha256 == pin
            or not integrated.audit_sha256 == comparison.audit_sha256 == integrated.marks.audit_sha256
            == audit.report_sha256
            or comparison.snapshot_sha256 != stable_hash(snapshot)
            or snapshot.campaign_sha256 != pin or snapshot.audit_sha256 != audit.report_sha256
            or (snapshot.account, snapshot.venue) != (campaign.account, campaign.venue)
            or not seal.signed_ms < campaign.starts_ms <= campaign.expires_ms
            <= snapshot.observed_ms <= comparison.evaluated_ms <= proof.signed_ms <= now_ms):
        raise ValueError("paper dossier chronology or scope")
    blockers = set(integrated.blockers) | set(comparison.blockers)
    samples = integrated.marks.samples
    duration = samples[-1].ms-samples[0].ms if len(samples) >= 2 else 0
    trades = integrated.paper.rows
    if ({t.intent for t in trades} != {i.identity for i in campaign.intents}
            or len(trades) != len(campaign.intents)):
        raise ValueError("campaign intent roster")
    complete = sum(t.net_cents is not None and t.entered == t.exited and t.entered > 0
                   for t in trades)
    if complete < policy.minimum_completed_intents:
        blockers.add("INSUFFICIENT_COMPLETED_INTENTS")
    if (len(samples) < policy.minimum_samples or duration < policy.minimum_duration_ms
            or not samples or samples[0].ms != campaign.starts_ms
            or samples[-1].ms != campaign.expires_ms):
        blockers.add("INSUFFICIENT_CAMPAIGN_MARK_COVERAGE")
    if (not audit.checkpoint_verified or audit.frozen or audit.open_micro
            or audit.reserved_entry_micro or any(o.working for o in audit.orders)):
        blockers.add("JOURNAL_NOT_FLAT_AND_CHECKPOINTED")
    if (comparison.status != "DECLARED_SNAPSHOT_RECONCILED"
            or integrated.status != "PAPER_EVIDENCE_READY_FOR_INDEPENDENT_REVIEW"
            or comparison.unmatched_fill_ids or comparison.mismatched_symbols
            or comparison.mismatched_order_ids or snapshot.positions or snapshot.working
            or not snapshot.complete):
        blockers.add("INDEPENDENT_RECONCILIATION_INCOMPLETE")
    if now_ms-snapshot.observed_ms > policy.maximum_snapshot_age_ms:
        blockers.add("STALE_DOSSIER_COMPARISON")
    if integrated.marks.max_observed_liquidation_drawdown_cents is None:
        blockers.add("LIQUIDATION_DRAWDOWN_UNKNOWN")
    values = (pin, policy_hash, integrated.report_sha256, comparison.report_sha256, now_ms,
              complete, duration, integrated.marks.max_observed_liquidation_drawdown_cents,
              tuple(sorted(blockers)))
    return Dossier(*values, stable_hash(("apex-campaign-dossier-v1", values)))
