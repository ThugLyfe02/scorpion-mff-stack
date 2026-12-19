"""Consume a fresh economic witness in the existing human-approved shadow path."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, verify
from .apex_economic_witness import Witness
from .apex_entry_verdict import Verdict
from .apex_futures import integer
from .apex_gate_types import Admission
from .apex_paper_lifecycle import Campaign, Checkpoint, Event
from .apex_review_coordinator import Dossier
from .apex_reviewed_reservation import Receipt, reserve
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class EconomicReceipt:
    witness_sha256: str
    economic_review_sha256: str
    shadow: Receipt
    report_sha256: str
    authority: str = "SUPERVISED_SHADOW_RESERVATION_ONLY"
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def consume(path: Path, campaign: Campaign, approval: Claim, reviewer: TrustKey,
            observer: TrustKey, checkpoint: Checkpoint, checkpoint_claim: Claim,
            dossier: Dossier, verdict: Verdict, witness: Witness, economic_claim: Claim,
            review_claim: Claim, event: Event, event_claim: Claim,
            clock_ms: Callable[[], int], *,
            admission: Admission | None = None) -> EconomicReceipt:
    """Internal helper; current witness must be recomputed by the caller."""
    values = (witness.dossier_sha256, witness.history_sha256, witness.evidence_sha256,
              witness.cohort, witness.evaluated_ms, witness.expires_ms,
              witness.adjusted_score_cents, witness.blockers, witness.disposition)
    if (witness.report_sha256 != stable_hash(("apex-economic-witness-v1", values))
            or witness.authority != "ADDITIONAL_SUPERVISED_PAPER_REVIEW_ONLY"
            or witness.authorizes_orders or witness.authorizes_live_activation
            or witness.establishes_expected_profit or witness.blockers
            or witness.disposition != "ADDITIONAL_PAPER_EVIDENCE_READY_FOR_HUMAN_REVIEW"
            or witness.adjusted_score_cents is None or witness.adjusted_score_cents <= 0
            or witness.dossier_sha256 != dossier.report_sha256
            or witness.evaluated_ms != dossier.evaluated_ms
            or witness.expires_ms > dossier.expires_ms):
        raise ValueError("valid economic witness required")
    verify(economic_claim, reviewer, "apex-economic-shadow-review", "ACCOUNT_REVIEWER",
           stable_hash((witness, dossier, verdict, event)))
    if not witness.evaluated_ms <= economic_claim.signed_ms <= event.observed_ms:
        raise ValueError("economic review chronology")

    def bounded_clock() -> int:
        now = integer(clock_ms(), 1, MAX_MS)
        if now >= witness.expires_ms:
            raise ValueError("economic witness expired before shadow commit")
        return now

    shadow = reserve(path, campaign, approval, reviewer, observer, checkpoint,
                     checkpoint_claim, dossier, verdict, review_claim, event, event_claim,
                     bounded_clock, admission=admission)
    fields = (witness.report_sha256, stable_hash(economic_claim), shadow)
    return EconomicReceipt(*fields, stable_hash(("apex-economic-shadow-receipt-v1", fields)))
