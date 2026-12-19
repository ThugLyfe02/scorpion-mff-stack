"""Additional post-loss human approval on the existing shadow CAS path."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, verify
from .apex_economic_reservation import EconomicReceipt, consume
from .apex_economic_witness import Witness
from .apex_entry_verdict import Verdict
from .apex_futures import integer
from .apex_gate_types import Admission
from .apex_loss_recovery import Report
from .apex_paper_lifecycle import Campaign, Checkpoint, Event
from .apex_review_coordinator import Dossier
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Receipt:
    recovery_sha256: str
    recovery_review_sha256: str
    economic_shadow: EconomicReceipt
    report_sha256: str
    authority: str = "POST_LOSS_SHADOW_RESERVATION_ONLY"
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def consume_recovery(path: Path, campaign: Campaign, approval: Claim, reviewer: TrustKey,
                     observer: TrustKey, checkpoint: Checkpoint, checkpoint_claim: Claim,
                     dossier: Dossier, verdict: Verdict, witness: Witness, recovery: Report,
                     recovery_claim: Claim, economic_claim: Claim, review_claim: Claim,
                     event: Event, event_claim: Claim, clock_ms: Callable[[], int], *,
            admission: Admission | None = None) -> Receipt:
    """Internal helper; CLI recomputes recovery, witness and existing entry dossier."""
    values = (recovery.campaign_sha256, recovery.policy_sha256, recovery.audit_sha256,
              recovery.comparison_sha256, recovery.witness_sha256, recovery.evidence_sha256,
              recovery.intent_sha256, recovery.evaluated_ms, recovery.expires_ms,
              recovery.episodes, recovery.loss_set_sha256, recovery.loss_count,
              recovery.gross_loss_cents, recovery.net_closed_cents, recovery.peak_closed_cents,
              recovery.maximum_grouped_closed_drawdown_cents, recovery.current_closed_drawdown_cents,
              recovery.underwater_since_ms, recovery.observed_recovery_durations_ms,
              recovery.maximum_loss_streak, recovery.last_loss_ms, recovery.next_review_not_before_ms,
              recovery.micro_ceiling, recovery.stress_ceiling_cents, recovery.proposed_micro,
              recovery.proposed_worst_stress_cents, recovery.blockers, recovery.disposition)
    if (recovery.report_sha256 != stable_hash(("apex-post-loss-review-v1", values))
            or recovery.authority != "POST_LOSS_SUPERVISED_PAPER_REVIEW_ONLY"
            or recovery.authorizes_orders or recovery.authorizes_live_activation
            or recovery.establishes_intraday_loss_bound
            or recovery.disposition != "POST_LOSS_PAPER_REVIEW_READY" or recovery.blockers
            or not 0 < recovery.proposed_micro <= recovery.micro_ceiling
            or not 0 < recovery.proposed_worst_stress_cents <= recovery.stress_ceiling_cents
            or recovery.campaign_sha256 != stable_hash(campaign)
            or recovery.intent_sha256 != verdict.intent_sha256
            or recovery.audit_sha256 != verdict.audit_sha256
            or recovery.comparison_sha256 != verdict.comparison_sha256
            or recovery.witness_sha256 != witness.report_sha256
            or recovery.evaluated_ms != witness.evaluated_ms
            or recovery.expires_ms > witness.expires_ms):
        raise ValueError("valid post-loss review required")
    if admission is not None and (
        admission.ticket.recovery_sha256 != recovery.report_sha256
        or admission.ticket.audit_sha256 != recovery.audit_sha256
    ):
        raise ValueError("protected gate / recovery report mismatch")
    verify(recovery_claim, reviewer, "apex-post-loss-shadow-review", "ACCOUNT_REVIEWER",
           stable_hash((recovery, witness, dossier, verdict, event)))
    if not recovery.evaluated_ms <= recovery_claim.signed_ms <= event.observed_ms:
        raise ValueError("post-loss approval chronology")

    def bounded_clock() -> int:
        now = integer(clock_ms(), 1, MAX_MS)
        if now >= recovery.expires_ms:
            raise ValueError("post-loss evidence expired before shadow commit")
        return now

    shadow = consume(path, campaign, approval, reviewer, observer, checkpoint, checkpoint_claim,
                     dossier, verdict, witness, economic_claim, review_claim, event, event_claim,
                     bounded_clock, admission=admission)
    fields = (recovery.report_sha256, stable_hash(recovery_claim), shadow)
    return Receipt(*fields, stable_hash(("apex-post-loss-shadow-receipt-v1", fields)))
