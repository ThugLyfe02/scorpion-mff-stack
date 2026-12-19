"""Single-use human-approved shadow journal reservation, never a venue order."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, verify
from .apex_decision_accountability import READY, _validate_verdict
from .apex_entry_verdict import Verdict
from .apex_futures import integer
from .apex_gate_types import Admission
from .apex_paper_lifecycle import Audit, Campaign, Checkpoint, EntryGuard, Event, append
from .apex_review_coordinator import Dossier
from .provenance import stable_hash


def order_identity(dossier: Dossier, verdict: Verdict) -> str:
    return "review-"+stable_hash(("apex-reviewed-shadow-v1", dossier, verdict))


@dataclass(frozen=True, slots=True)
class Receipt:
    dossier_sha256: str
    verdict_sha256: str
    review_claim_sha256: str
    event_sha256: str
    journal_audit: Audit
    report_sha256: str
    authority: str = "SHADOW_RESERVATION_ONLY"
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def reserve(path: Path, campaign: Campaign, approval: Claim, reviewer: TrustKey,
            observer: TrustKey, checkpoint: Checkpoint, checkpoint_claim: Claim,
            dossier: Dossier, verdict: Verdict, review_claim: Claim,
            event: Event, event_claim: Claim, clock_ms: Callable[[], int], *,
            admission: Admission | None = None) -> Receipt:
    """Internal helper: dossier/verdict must be freshly recomputed from signed inputs."""
    _validate_verdict(verdict)
    values = (dossier.campaign_sha256, dossier.intent_sha256, dossier.research_sha256,
              dossier.verdict_sha256, dossier.policy_sha256, dossier.evaluated_ms,
              dossier.expires_ms, dossier.historical_intents, dossier.historical_components,
              dossier.matched_root_side_intents, dossier.root_side_excess_upper,
              dossier.research_blockers, dossier.current_blockers, dossier.disposition)
    if (dossier.report_sha256 != stable_hash(("apex-paper-review-dossier-v1", values))
            or dossier.authority != "HUMAN_SUPERVISED_PAPER_REVIEW_ONLY"
            or any(v is not False for v in (dossier.establishes_expected_profit,
                   dossier.authorizes_orders, dossier.authorizes_live_activation))
            or dossier.disposition != "PAPER_CANDIDATE_FOR_HUMAN_REVIEW"
            or dossier.research_blockers or dossier.current_blockers
            or verdict.disposition != READY or verdict.blockers):
        raise ValueError("valid reviewed candidate required")
    pin = stable_hash(campaign)
    intent = next((i for i in campaign.intents if i.identity == event.intent), None)
    if (intent is None or pin != dossier.campaign_sha256 or pin != verdict.campaign_sha256
            or stable_hash(intent) != dossier.intent_sha256
            or stable_hash(intent) != verdict.intent_sha256
            or verdict.report_sha256 != dossier.verdict_sha256
            or dossier.evaluated_ms != verdict.evaluated_ms
            or dossier.expires_ms > verdict.expires_ms
            or event.campaign_sha256 != pin or event.kind != "RESERVE" or event.leg != "ENTRY"
            or event.quantity != intent.quantity or event.venue_order is not None
            or event.order != order_identity(dossier, verdict)
            or checkpoint.campaign_sha256 != pin
            or checkpoint.sequence+1 != event.sequence
            or checkpoint.head_sha256 != event.parent_sha256):
        raise ValueError("review/event binding")
    verify(review_claim, reviewer, "apex-reviewed-shadow-reservation", "ACCOUNT_REVIEWER",
           stable_hash((dossier, verdict, event)))
    now = integer(clock_ms(), 1, MAX_MS)
    if not (dossier.evaluated_ms <= review_claim.signed_ms <= event.observed_ms
            <= event_claim.signed_ms <= now < dossier.expires_ms):
        raise ValueError("review reservation chronology")
    # The CAS runs after acquiring BEGIN IMMEDIATE; both journal identity and
    # wall clock are checked again. An exact retry intentionally fails closed.
    result = append(path, campaign, approval, reviewer, observer, event, event_claim, now,
                    checkpoint, checkpoint_claim,
                    guard=EntryGuard(verdict.audit_sha256, dossier.expires_ms), clock_ms=clock_ms,
                    admission=admission)
    fields = (dossier.report_sha256, verdict.report_sha256, stable_hash(review_claim),
              stable_hash(event), result)
    return Receipt(*fields, stable_hash(("apex-reviewed-reservation-receipt-v1", fields)))
