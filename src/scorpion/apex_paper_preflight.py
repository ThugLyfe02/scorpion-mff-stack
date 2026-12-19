"""Signed opening-state evidence for a human-supervised PAPER campaign.

An observer may declare provider provenance; local signatures cannot establish
provider authentication. This gate doesn't submit or authorize an order.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, distinct_keys, verify
from .apex_futures import integer
from .apex_paper_evidence import AccountRule
from .apex_paper_lifecycle import Audit, Campaign
from .apex_provider_reconcile import Snapshot
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    maximum_snapshot_age_ms: int
    minimum_history_ms: int
    maximum_review_age_ms: int

    def __post_init__(self) -> None:
        integer(self.maximum_snapshot_age_ms, 1, 60_000)
        integer(self.minimum_history_ms, 1, 86_400_000)
        integer(self.maximum_review_age_ms, 1, 60_000)


@dataclass(frozen=True, slots=True)
class Preflight:
    campaign_sha256: str
    audit_sha256: str
    snapshot_sha256: str
    rule_sha256: str
    evaluated_ms: int
    potential_peak_contracts: int
    potential_peak_micro: int
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "PRE_CAMPAIGN_HUMAN_REVIEW_ONLY"
    verifies_provider_authentication: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def review(campaign: Campaign, audit: Audit, snapshot: Snapshot, rule: AccountRule,
           policy: Policy, observation: Claim, observer: TrustKey, rule_claim: Claim,
           reviewer: TrustKey, approval: Claim, custodian: TrustKey, now_ms: int) -> Preflight:
    distinct_keys(observer, reviewer, custodian)
    integer(now_ms, 1, MAX_MS)
    pin, rule_hash = stable_hash(campaign), stable_hash(rule)
    raw = (audit.campaign_sha256, audit.sequence, audit.head_sha256, audit.orders, audit.fills,
           audit.frames, audit.open_micro, audit.reserved_entry_micro, audit.peak_reserved_micro,
           audit.frozen, audit.status, audit.checkpoint_verified)
    verify(observation, observer, "apex-opening-provider-observation", "PAPER_OBSERVER",
           stable_hash(snapshot))
    verify(rule_claim, reviewer, "apex-paper-account-rules", "ACCOUNT_REVIEWER", rule_hash)
    verify(approval, custodian, "apex-paper-opening-review", "CUSTODIAN",
           stable_hash((pin, audit.report_sha256, stable_hash(snapshot), rule_hash,
                        stable_hash(policy), stable_hash(observation), stable_hash(rule_claim))))
    if (audit.report_sha256 != stable_hash(("apex-paper-audit-v1", raw))
            or audit.campaign_sha256 != pin or snapshot.campaign_sha256 != pin
            or snapshot.audit_sha256 != audit.report_sha256
            or (snapshot.account, snapshot.venue, snapshot.environment)
            != (campaign.account, campaign.venue, campaign.environment)
            or (rule.account_id, rule.venue, rule.environment)
            != (campaign.account, campaign.venue, campaign.environment)
            or not snapshot.observed_ms <= observation.signed_ms <= approval.signed_ms <= now_ms
            or not rule.as_of_ms <= rule_claim.signed_ms <= approval.signed_ms
            or now_ms >= campaign.starts_ms):
        raise ValueError("opening scope or chronology")
    blockers: set[str] = set()
    if (audit.sequence or audit.orders or audit.fills or audit.frames
            or audit.open_micro or audit.reserved_entry_micro or audit.peak_reserved_micro
            or audit.frozen or not audit.checkpoint_verified):
        blockers.add("JOURNAL_NOT_PRISTINE")
    if (not snapshot.complete or snapshot.positions or snapshot.working or snapshot.fills):
        blockers.add("PROVIDER_NOT_FLAT_OR_HISTORY_INCOMPLETE")
    if snapshot.observed_ms-snapshot.history_start_ms < policy.minimum_history_ms:
        blockers.add("INSUFFICIENT_OPENING_HISTORY")
    if (now_ms-snapshot.observed_ms > policy.maximum_snapshot_age_ms
            or now_ms-approval.signed_ms > policy.maximum_review_age_ms
            or campaign.starts_ms-snapshot.observed_ms > policy.maximum_snapshot_age_ms):
        blockers.add("STALE_OPENING_EVIDENCE")
    if not rule.as_of_ms <= now_ms < campaign.starts_ms < campaign.expires_ms <= rule.expires_ms:
        blockers.add("RULE_WINDOW_INCOMPLETE")
    # Intent expiry is not proof of liquidation. Assume every planned entry
    # could remain open until the end of the campaign; do not net directions.
    total_contracts = sum(i.quantity for i in campaign.intents)
    total_micro = sum(i.quantity*(1 if i.root.startswith("M") else 10)
                      for i in campaign.intents)
    if total_contracts > rule.max_contracts:
        blockers.add("POTENTIAL_CONTRACT_CAP_EXCEEDED")
    if total_micro > campaign.max_gross_micro:
        blockers.add("POTENTIAL_CAMPAIGN_GROSS_CAP_EXCEEDED")
    values = (pin, audit.report_sha256, stable_hash(snapshot), rule_hash, now_ms,
              total_contracts, total_micro, tuple(sorted(blockers)),
              "BLOCKED" if blockers else "OPENING_EVIDENCE_READY_FOR_HUMAN_REVIEW")
    return Preflight(*values, stable_hash(("apex-paper-preflight-v1", values)))
